#!/usr/bin/env python3
"""Run programs under a real Hyprland that cannot reach the user's desktop.

Three processes cooperate:

* The caller (a test, or the command line) holds a ``NestedSession``.
* A keeper on the host owns bubblewrap. It exists so that a session can outlive
  the ``start`` command, yet die with the test that owns it.
* A supervisor inside the sandbox starts KWin and Hyprland and executes commands
  on request. Input and capture tools are therefore never started on the host.

The sandbox sees the filesystem read-only. Only the session directory, the
private /tmp and /dev/shm are writable. Files that programs under test need must
lie outside the host's /tmp and /run, or in the repository or session directory.
"""

import argparse
import glob
import json
import os
import secrets
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
HYPRLAND_CONFIG = Path(__file__).resolve().with_name("hyprland.lua")
REQUIRED_TOOLS = (
    "bwrap", "dbus-run-session", "kwin_wayland", "Hyprland", "hyprctl", "grim", "wtype", "qs",
)
OUTPUT_SIZE = (1920, 1080)

COMPOSITOR_TIMEOUT = 20
START_TIMEOUT = 60
STOP_TIMEOUT = 25
KILL_TIMEOUT = 5
COMMAND_TIMEOUT = 30
MAX_LIFETIME = 4 * 60 * 60

KWIN_SOCKET = "wl-kwin"
CONTROL_SOCKET = "nested-control.sock"
TOKEN_FILE = "nested-token"
SYSTEM_BUS_SOCKETS = ("/run/dbus/system_bus_socket", "/var/run/dbus/system_bus_socket")
DESKTOP_VARIABLES = ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE")
XDG_HOMES = {
    "XDG_CONFIG_HOME": ".config",
    "XDG_CACHE_HOME": ".cache",
    "XDG_STATE_HOME": ".local/state",
    "XDG_DATA_HOME": ".local/share",
}
PROTECTED_VARIABLES = {
    *DESKTOP_VARIABLES, *XDG_HOMES, "HOME", "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS", "DBUS_SYSTEM_BUS_ADDRESS",
}
# Everything else is dropped: the caller's environment names real sockets and may hold secrets.
INHERITED_VARIABLES = ("PATH", "LANG", "LANGUAGE", "TZ", "USER", "LOGNAME", "SHELL", "XDG_DATA_DIRS")


class SessionError(RuntimeError):
    """A step of the session failed. The message names the step."""


def missing_tools():
    return [tool for tool in REQUIRED_TOOLS if shutil.which(tool) is None]


def _tail(path, lines=25):
    try:
        text = Path(path).read_text(errors="replace")
    except OSError as error:
        return f"--- {path}: {error.strerror} ---"
    return f"--- {path} ---\n" + "\n".join(text.splitlines()[-lines:])


def _write_json(path, value):
    # Readers poll these files, so they must never see a partial one.
    temporary = path.with_name(path.name + ".new")
    temporary.write_text(json.dumps(value))
    temporary.replace(path)


def _read_json(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None


def _wait(condition, timeout, interval=0.05):
    """Return the first truthy result of condition, or its last result at the deadline."""
    deadline = time.monotonic() + timeout
    while True:
        result = condition()
        if result or time.monotonic() >= deadline:
            return result
        time.sleep(interval)


def _socket_address(directory_fd, name):
    # Unix socket paths are limited to 108 bytes; session directories can be deeper.
    return f"/proc/self/fd/{directory_fd}/{name}"


def _start_time(pid):
    """Start time of a live process, which tells it apart from a later one with the same PID."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
    except (FileNotFoundError, ProcessLookupError):
        return None
    return None if fields[0] in "ZX" else fields[19]


def _namespace_processes(inode):
    """Host view of every process in the PID namespace, as "PID command line"."""
    found = []
    for entry in glob.glob("/proc/[0-9]*"):
        try:
            if os.readlink(f"{entry}/ns/pid") == f"pid:[{inode}]":
                command = Path(entry, "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
                found.append(f"{entry[6:]} {command.strip()}")
        except OSError:
            continue
    return found


# Host side: sandbox and keeper


def _sandbox_command(root):
    runtime = f"/run/user/{os.getuid()}"
    render_nodes = sorted(glob.glob("/dev/dri/renderD*"))
    if not render_nodes:
        raise SessionError("sandbox setup failed: no render node under /dev/dri")
    command = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for node in render_nodes:
        command += ["--dev-bind", node, node]
    # Sockets stay connectable through a read-only mount. Hiding /run and /tmp removes
    # the system bus, systemd, Docker, X11, tmux and agent sockets in one go.
    command += [
        "--tmpfs", "/run", "--ro-bind-try", "/run/udev", "/run/udev",
        "--tmpfs", "/tmp",
        "--ro-bind", str(REPOSITORY), str(REPOSITORY),
        "--bind", str(root), str(root),
        "--bind", str(root / "rt"), runtime,
        "--unshare-user", "--unshare-pid", "--unshare-net", "--unshare-ipc",
        "--die-with-parent", "--new-session", "--clearenv",
    ]
    environment = {name: os.environ[name] for name in INHERITED_VARIABLES if name in os.environ}
    environment.update({name: value for name, value in os.environ.items() if name.startswith("LC_")})
    environment.update({"HOME": str(root / "home"), "XDG_RUNTIME_DIR": runtime})
    environment.update({name: str(root / "home" / path) for name, path in XDG_HOMES.items()})
    for name, value in environment.items():
        command += ["--setenv", name, value]
    return command + [
        "--chdir", str(root / "home"), "--",
        "dbus-run-session", "--", sys.executable, "-B", str(Path(__file__).resolve()), "_supervise", str(root),
    ]


def _keep(root, owned, max_lifetime):
    """Own bubblewrap until it ends, the owner goes away, or the session is too old."""
    wake_read, wake_write = os.pipe()
    os.set_blocking(wake_write, False)
    signal.set_wakeup_fd(wake_write)
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGCHLD):
        signal.signal(number, lambda *_: None)

    info_read, info_write = os.pipe()
    command = _sandbox_command(root)
    command[1:1] = ["--info-fd", str(info_write)]
    with open(root / "logs/sandbox.log", "wb") as log:
        sandbox = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, pass_fds=[info_write])
    os.close(info_write)
    try:
        with open(info_read) as stream:
            info = json.loads(stream.read() or "{}")
        _write_json(root / "session.json", {
            "keeper": os.getpid(),
            "keeper_start": _start_time(os.getpid()),
            "pid_namespace": info.get("pid-namespace"),
        })
        deadline = time.monotonic() + max_lifetime
        # The owner holds the other end of standard input and never writes to it.
        sources = [wake_read] + ([sys.stdin.fileno()] if owned else [])
        while sandbox.poll() is None:
            ready = select.select(sources, [], [], max(0, deadline - time.monotonic()))[0]
            if wake_read in ready and set(os.read(wake_read, 64)) == {signal.SIGCHLD}:
                continue
            break
    finally:
        # Killing bubblewrap ends its PID namespace, and with it every process inside.
        if sandbox.poll() is None:
            sandbox.kill()
        sandbox.wait()


# Sandbox side: supervisor


def _can_connect(path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        try:
            probe.connect(path)
        except OSError:
            return False
        return True


def isolation_problems(root, token):
    """List every way in which the current process is not isolated from the desktop."""
    problems = []
    environment = os.environ
    runtime = Path(f"/run/user/{os.getuid()}")
    if environment.get("XDG_RUNTIME_DIR") != str(runtime):
        problems.append(f"XDG_RUNTIME_DIR is not {runtime}")
    try:
        if (runtime / TOKEN_FILE).read_text() != token:
            problems.append(f"{runtime} belongs to another session")
    except OSError:
        problems.append(f"{runtime} is not the session's private runtime directory")
    try:
        sockets = [entry.name for entry in runtime.iterdir() if stat.S_ISSOCK(entry.lstat().st_mode)]
        if sockets:
            problems.append(f"{runtime} already holds sockets: {', '.join(sorted(sockets))}")
    except OSError as error:
        problems.append(f"{runtime} cannot be listed: {error.strerror}")
    for device in ("/dev/input", "/dev/uinput"):
        if os.path.lexists(device):
            problems.append(f"{device} exists")
    for path in {*SYSTEM_BUS_SOCKETS}:
        if _can_connect(path):
            problems.append(f"the system bus is reachable at {path}")
    if glob.glob("/tmp/.X11-unix/*"):
        problems.append("X11 sockets are visible in /tmp/.X11-unix")
    problems += [f"{name} is set" for name in DESKTOP_VARIABLES if name in environment]
    if environment.get("HOME") != str(root / "home"):
        problems.append("HOME is not the session's private home")
    for name, path in XDG_HOMES.items():
        if environment.get(name) != str(root / "home" / path):
            problems.append(f"{name} is not inside the session's private home")
    return problems


class _Supervisor:
    def __init__(self, root):
        self.root = root
        self.config = json.loads((root / "config.json").read_text())
        self.runtime = Path(f"/run/user/{os.getuid()}")
        self.environment = dict(os.environ)
        self.commands = {}
        self.lock = threading.Lock()
        self.shutdown = threading.Event()
        self.kwin = self.hyprland = None

    def supervise(self):
        step = "isolation check"
        try:
            problems = isolation_problems(self.root, self.config["token"])
            if problems:
                raise SessionError("refusing to start: " + "; ".join(problems))
            step = "KWin start"
            self.start_kwin()
            step = "Hyprland start"
            self.start_hyprland()
            step = "control socket"
            listener = self.listen()
        except Exception as error:
            _write_json(self.root / "state.json", {"failed": step, "error": str(error) or repr(error)})
            self.stop_compositors()
            return 1
        _write_json(self.root / "state.json", {"ready": True})
        threading.Thread(target=self.serve, args=(listener,), daemon=True).start()
        self.shutdown.wait()
        self.stop_commands()
        self.stop_compositors()
        return 0

    def spawn_compositor(self, name, command, environment):
        with open(self.root / f"logs/{name}.log", "wb") as log:
            return subprocess.Popen(
                command, env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)

    def await_compositor(self, process, condition, expectation):
        def ready():
            if process.poll() is not None:
                raise SessionError(f"exited with status {process.returncode} before {expectation}")
            return condition()

        result = _wait(ready, COMPOSITOR_TIMEOUT)
        if not result:
            raise SessionError(f"timed out after {COMPOSITOR_TIMEOUT} s waiting until {expectation}")
        return result

    def start_kwin(self):
        width, height = OUTPUT_SIZE
        self.kwin = self.spawn_compositor("kwin", [
            "kwin_wayland", "--virtual", "--no-lockscreen", "--no-global-shortcuts",
            "--socket", KWIN_SOCKET, "--width", str(width), "--height", str(height),
        ], self.environment)
        path = str(self.runtime / KWIN_SOCKET)
        self.await_compositor(self.kwin, lambda: _can_connect(path), f"{path} accepted a connection")

    def start_hyprland(self):
        self.hyprland = self.spawn_compositor("hyprland", ["Hyprland", "-c", str(HYPRLAND_CONFIG)], {
            **self.environment, "WAYLAND_DISPLAY": KWIN_SOCKET,
            "HYPRLAND_NO_SD_VARS": "1", "HYPRLAND_NO_SD_NOTIFY": "1",
        })

        def instance():
            for entry in self.query("instances") or []:
                if entry.get("instance") and entry.get("wl_socket"):
                    return entry
            return None

        entry = self.await_compositor(self.hyprland, instance, "it listed its instance")
        self.environment.update({
            "HYPRLAND_INSTANCE_SIGNATURE": entry["instance"],
            "WAYLAND_DISPLAY": entry["wl_socket"],
            "XDG_CURRENT_DESKTOP": "Hyprland",
            "XDG_SESSION_TYPE": "wayland",
        })

        def output():
            return any((monitor["width"], monitor["height"]) == OUTPUT_SIZE for monitor in self.query("monitors") or [])

        self.await_compositor(self.hyprland, output, "an output of {}x{} appeared".format(*OUTPUT_SIZE))
        errors = [error for error in self.query("configerrors") or [] if error]
        if errors:
            raise SessionError("configuration errors: " + "; ".join(errors))

    def query(self, subject):
        try:
            result = subprocess.run(
                ["hyprctl", "-j", subject], env=self.environment, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=5)
            return json.loads(result.stdout)
        except (ValueError, subprocess.TimeoutExpired):
            return None

    def listen(self):
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(self.runtime / CONTROL_SOCKET))
        listener.listen()
        return listener

    def serve(self, listener):
        while True:
            connection, _ = listener.accept()
            threading.Thread(target=self.answer, args=(connection,), daemon=True).start()

    def answer(self, connection):
        with connection, connection.makefile("rw") as stream:
            try:
                request = json.loads(stream.readline())
                handler = {
                    "status": self.status, "run": self.run, "poll": self.poll, "kill": self.kill, "stop": self.stop,
                }[request.pop("request")]
                response = handler(**request)
            except Exception as error:
                response = {"error": f"{type(error).__name__}: {error}"}
            try:
                stream.write(json.dumps(response) + "\n")
                stream.flush()
            except OSError:
                pass

    def status(self):
        for name, process in (("KWin", self.kwin), ("Hyprland", self.hyprland)):
            if process.poll() is not None:
                return {"up": False, "reason": f"{name} exited with status {process.returncode}"}
        return {"up": True}

    def run(self, command, environment, cwd, timeout):
        with self.lock:
            number = len(self.commands) + 1
            output = self.root / "out"
            with open(output / f"{number}.stdout", "wb") as stdout, open(output / f"{number}.stderr", "wb") as stderr:
                process = subprocess.Popen(
                    command, cwd=cwd or self.environment["HOME"], stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                    env={**self.environment, **self.config["environment"], **environment}, start_new_session=True)
            self.commands[number] = process
        if timeout is None:
            return {"number": number}
        try:
            return {"number": number, "status": process.wait(timeout)}
        except subprocess.TimeoutExpired:
            self.end(process, 0)
            return {"number": number, "timed_out": True}

    def poll(self, number):
        return {"status": self.commands[number].poll()}

    def kill(self, number):
        return {"status": self.end(self.commands[number], KILL_TIMEOUT)}

    def stop(self):
        self.shutdown.set()
        return {}

    @staticmethod
    def end(process, grace):
        """End a command with its process group; without grace, kill at once."""
        if process.poll() is None:
            if grace:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    return process.wait(grace)
                except subprocess.TimeoutExpired:
                    pass
            os.killpg(process.pid, signal.SIGKILL)
        return process.wait()

    def stop_commands(self):
        running = [process for process in self.commands.values() if process.poll() is None]
        for process in running:
            os.killpg(process.pid, signal.SIGTERM)
        _wait(lambda: all(process.poll() is not None for process in running), KILL_TIMEOUT)

    def stop_compositors(self):
        # Hyprland first: it would treat the loss of its parent compositor as a crash.
        if self.hyprland and self.hyprland.poll() is None:
            try:
                subprocess.run(
                    ["hyprctl", "dispatch", "hl.dsp.exit()"], env=self.environment, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=KILL_TIMEOUT)
                self.hyprland.wait(KILL_TIMEOUT)
            except subprocess.TimeoutExpired:
                self.end(self.hyprland, 0)
        if self.kwin:
            self.end(self.kwin, KILL_TIMEOUT)


# Host side: public interface


class BackgroundCommand:
    """A command that keeps running inside the session."""

    def __init__(self, session, number, command):
        self._session = session
        self._number = number
        self.command = command

    def poll(self):
        """Return the exit status, or None while the command runs."""
        return self._session._request("poll", number=self._number)["status"]

    def stop(self):
        """End the command with its process group and return its exit status."""
        return self._session._request("kill", number=self._number)["status"]

    @property
    def stdout(self):
        return self._session._output(self._number, "stdout")

    @property
    def stderr(self):
        return self._session._output(self._number, "stderr")


class NestedSession:
    """Handle of a session, identified by its directory.

    As a context manager it stops the session and removes its directory on success.
    After an exception the directory stays for inspection.
    """

    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.home = self.directory / "home"
        self._owner = None

    def __enter__(self):
        return self

    def __exit__(self, kind, _value, _traceback):
        self.stop()
        if kind is None:
            self.remove()

    @classmethod
    def start(cls, parent=None, *, environment=None, files=None, detached=False, max_lifetime=MAX_LIFETIME):
        """Start a session and wait until its compositor is ready.

        ``environment`` is added to every command. ``files`` maps paths relative to the
        private home to text, bytes, or a ``Path`` of a file or folder to copy.
        The session ends with the calling process unless it is ``detached``, and in
        any case after ``max_lifetime`` seconds.
        """
        if missing := missing_tools():
            raise SessionError("session setup failed: missing tools: " + ", ".join(missing))
        environment = dict(environment or {})
        if protected := PROTECTED_VARIABLES & environment.keys():
            raise ValueError("the session controls these variables: " + ", ".join(sorted(protected)))
        session = cls(tempfile.mkdtemp(prefix="nested-", dir=parent))
        session._prepare(environment, files or {})
        session._launch(detached, max_lifetime)
        return session

    def _prepare(self, environment, files):
        token = secrets.token_hex(16)
        for name in ("rt", "home", "out", "logs"):
            (self.directory / name).mkdir(mode=0o700)
        for path in XDG_HOMES.values():
            (self.home / path).mkdir(parents=True)
        (self.directory / "rt" / TOKEN_FILE).write_text(token)
        _write_json(self.directory / "config.json", {"token": token, "environment": environment})
        for name, content in files.items():
            target = self._home_path(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, Path):
                if content.is_dir():
                    shutil.copytree(content, target, symlinks=True, dirs_exist_ok=True)
                else:
                    shutil.copy2(content, target)
            elif isinstance(content, bytes):
                target.write_bytes(content)
            else:
                target.write_text(content)

    def _launch(self, detached, max_lifetime):
        command = [sys.executable, "-B", str(Path(__file__).resolve()), "_keep", str(self.directory), str(max_lifetime)]
        with open(self.directory / "logs/keeper.log", "wb") as log:
            keeper = subprocess.Popen(
                command + ([] if detached else ["--owned"]), start_new_session=True,
                stdin=subprocess.DEVNULL if detached else subprocess.PIPE, stdout=log, stderr=log)
        self._owner = keeper

        def state():
            return _read_json(self.directory / "state.json") or keeper.poll() is not None

        result = _wait(state, START_TIMEOUT)
        if isinstance(result, dict) and result.get("ready"):
            return
        if isinstance(result, dict):
            problem = f"{result['failed']} failed: {result['error']}"
        elif result:
            problem = "sandbox start failed: bubblewrap ended before the supervisor reported"
        else:
            problem = f"session start failed: not ready after {START_TIMEOUT} s"
        logs = self._logs()
        try:
            self.stop()
        except SessionError as error:
            problem += f"\n{error}"
        raise SessionError(f"{problem}\nSession directory: {self.directory}\n{logs}")

    def _logs(self):
        paths = sorted((self.directory / "logs").glob("*.log"))
        return "\n".join(_tail(path) for path in paths if path.stat().st_size)

    def _request(self, request, answer_within=10, **arguments):
        try:
            directory_fd = os.open(self.directory / "rt", os.O_PATH | os.O_DIRECTORY)
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    connection.settimeout(answer_within)
                    connection.connect(_socket_address(directory_fd, CONTROL_SOCKET))
                    with connection.makefile("rw") as stream:
                        stream.write(json.dumps({"request": request, **arguments}) + "\n")
                        stream.flush()
                        response = json.loads(stream.readline() or "null")
            finally:
                os.close(directory_fd)
        except OSError as error:
            raise SessionError(f"{request} failed: the session in {self.directory} does not answer: {error}\n"
                               f"{self._logs()}") from error
        if response is None:
            raise SessionError(f"{request} failed: the session ended during the request\n{self._logs()}")
        if "error" in response:
            raise SessionError(f"{request} failed: {response['error']}")
        return response

    def _output(self, number, stream):
        return (self.directory / "out" / f"{number}.{stream}").read_text(errors="replace")

    def _home_path(self, name):
        path = (self.home / name).resolve()
        if not path.is_relative_to(self.home):
            raise ValueError(f"{name} is outside the session's private home")
        return path

    def status(self):
        """Return (up, reason)."""
        try:
            response = self._request("status")
        except SessionError as error:
            return False, str(error).splitlines()[0]
        return response["up"], response.get("reason", "")

    def run(self, command, *, environment=None, cwd=None, timeout=COMMAND_TIMEOUT, check=False):
        """Run a command to its end inside the session and return a CompletedProcess."""
        command = [str(part) for part in command]
        response = self._request("run", timeout + 10, command=command, timeout=timeout,
                                 environment=self._extra(environment), cwd=cwd and str(cwd))
        number = response["number"]
        result = subprocess.CompletedProcess(
            command, response.get("status"), self._output(number, "stdout"), self._output(number, "stderr"))
        if response.get("timed_out"):
            raise SessionError(f"{command[0]} failed: killed after {timeout} s\n{result.stdout}{result.stderr}")
        if check and result.returncode:
            raise SessionError(f"{command[0]} failed with status {result.returncode}\n{result.stdout}{result.stderr}")
        return result

    def run_background(self, command, *, environment=None, cwd=None):
        """Start a command that keeps running and return a BackgroundCommand."""
        command = [str(part) for part in command]
        response = self._request("run", command=command, timeout=None,
                                 environment=self._extra(environment), cwd=cwd and str(cwd))
        return BackgroundCommand(self, response["number"], command)

    @staticmethod
    def _extra(environment):
        # A command may not be pointed at another compositor or home either.
        environment = dict(environment or {})
        if protected := PROTECTED_VARIABLES & environment.keys():
            raise ValueError("the session controls these variables: " + ", ".join(sorted(protected)))
        return environment

    def stop(self):
        """End the session. Raise SessionError if any of its processes survives."""
        record = _read_json(self.directory / "session.json") or {}
        if self._owner:
            pid, started = self._owner.pid, _start_time(self._owner.pid)
        else:
            pid, started = record.get("keeper"), record.get("keeper_start")

        def ended():
            if self._owner:
                self._owner.poll()
            return started is None or _start_time(pid) != started

        if not ended():
            try:
                self._request("stop")
                _wait(ended, STOP_TIMEOUT)
            except SessionError:
                pass
            for number in (signal.SIGTERM, signal.SIGKILL):
                if not ended():
                    os.kill(pid, number)
                    _wait(ended, KILL_TIMEOUT)
        if self._owner and self._owner.stdin:
            self._owner.stdin.close()

        namespace = record.get("pid_namespace")
        _wait(lambda: not self._survivors(namespace), KILL_TIMEOUT)
        survivors = self._survivors(namespace)
        if not ended():
            survivors.append(f"{pid} keeper")
        if survivors:
            raise SessionError("session stop failed: processes left: " + "; ".join(survivors))

    @staticmethod
    def _survivors(namespace):
        return _namespace_processes(namespace) if namespace else []

    def processes(self):
        """List the session's processes as the host sees them."""
        return self._survivors((_read_json(self.directory / "session.json") or {}).get("pid_namespace"))

    def remove(self):
        """Delete the directory of a stopped session."""
        if self.processes():
            raise SessionError("session removal failed: the session still runs")
        shutil.rmtree(self.directory)

    def read_file(self, name):
        """Return the text of a file in the private home, or None if it does not exist."""
        try:
            return self._home_path(name).read_text()
        except FileNotFoundError:
            return None

    def type_text(self, text):
        self.run(["wtype", "--", text], check=True)

    def press(self, *keys):
        """Press keys in order, such as "Down", "Return" or "ctrl+a" (XKB key names).

        wtype's keymap has no shifted level: "shift+a" arrives as "a" with Shift held.
        Use ``type_text`` for capital letters.
        """
        command = ["wtype"]
        for key in keys:
            *modifiers, name = key.split("+")
            for modifier in modifiers:
                command += ["-M", modifier]
            command += ["-k", name]
            for modifier in reversed(modifiers):
                command += ["-m", modifier]
        self.run(command, check=True)

    def screenshot(self, target, output=None):
        """Write a PNG (or PPM, by file extension) of all outputs or one, and return its path."""
        target = Path(target)
        kind = "ppm" if target.suffix == ".ppm" else "png"
        # Only the session directory is writable inside, so the host moves the result.
        capture = self.directory / "out" / f"capture-{secrets.token_hex(4)}.{kind}"
        self.run(["grim", "-t", kind, *(["-o", output] if output else []), capture], check=True)
        shutil.move(capture, target)
        return target

    def hyprctl_json(self, *subject):
        result = self.run(["hyprctl", "-j", *subject], check=True)
        try:
            return json.loads(result.stdout)
        except ValueError as error:
            raise SessionError(f"hyprctl {' '.join(subject)} failed: {result.stdout.strip()}") from error

    def layers(self):
        """Return `hyprctl -j layers`: output name to its layer levels."""
        return self.hyprctl_json("layers")

    def monitors(self):
        return self.hyprctl_json("monitors")

    def find_layers(self, namespace):
        """Return the layers with this namespace, each with its output name as "monitor"."""
        return [
            {**layer, "monitor": monitor}
            for monitor, content in self.layers().items()
            for level in content["levels"].values()
            for layer in level
            if layer["namespace"] == namespace
        ]

    def _hyprctl_ok(self, *command):
        # hyprctl reports most errors as text with exit status 0.
        result = self.run(["hyprctl", *command], check=True)
        if result.stdout.strip() != "ok":
            raise SessionError(f"hyprctl {' '.join(command)} failed: {result.stdout.strip()}")

    def add_output(self, name="HEADLESS-TEST", timeout=10):
        """Add a headless output to the right of the others and return its monitor entry."""
        self._hyprctl_ok("output", "create", "headless", name)
        monitor = _wait(lambda: next((m for m in self.monitors() if m["name"] == name), None), timeout)
        if not monitor:
            raise SessionError(f"output creation failed: {name} did not appear within {timeout} s")
        return monitor

    def move_cursor_to(self, name):
        """Move the cursor to the centre of an output."""
        monitor = next((m for m in self.monitors() if m["name"] == name), None)
        if not monitor:
            raise SessionError(f"cursor move failed: no output named {name}")
        x = monitor["x"] + int(monitor["width"] / monitor["scale"]) // 2
        y = monitor["y"] + int(monitor["height"] / monitor["scale"]) // 2
        self._hyprctl_ok("dispatch", f"hl.dsp.cursor.move({{ x = {x}, y = {y} }})")

    def start_quickshell(self, path, namespace=None, *, environment=None, timeout=20):
        """Start `qs -p path` and, if a namespace is given, wait until its layer appears."""
        command = self.run_background(["qs", "-p", Path(path).resolve()], environment=environment)
        if namespace is None:
            return command

        def appeared():
            if command.poll() is not None:
                raise SessionError(f"Quickshell start failed: exited with status {command.poll()}\n"
                                   f"{command.stdout}{command.stderr}")
            return self.find_layers(namespace)

        if not _wait(appeared, timeout, 0.1):
            command.stop()
            raise SessionError(f"Quickshell start failed: no layer {namespace} within {timeout} s\n"
                               f"{command.stdout}{command.stderr}")
        return command


# Command line


def _pair(text):
    name, separator, value = text.partition("=")
    if not name or not separator:
        raise argparse.ArgumentTypeError(f"expected NAME=VALUE, got {text!r}")
    return name, value


def _parser():
    parser = argparse.ArgumentParser(prog="nested", description="Control an isolated Hyprland session.")
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("start", help="start a session and print its directory")
    start.add_argument("--dir", help="parent of the session directory (default: the temporary directory)")
    start.add_argument("--env", type=_pair, action="append", default=[], metavar="NAME=VALUE",
                       help="add a variable to every command of the session")
    start.add_argument("--file", type=_pair, action="append", default=[], metavar="HOME_PATH=SOURCE",
                       help="copy a file or folder into the private home")
    start.add_argument("--max-lifetime", type=float, default=MAX_LIFETIME, metavar="SECONDS")
    run = commands.add_parser("run", help="run a command inside a session: run SESSION [options] -- COMMAND…")
    run.add_argument("session")
    run.add_argument("--background", action="store_true", help="leave it running and print where its output goes")
    run.add_argument("--timeout", type=float, default=COMMAND_TIMEOUT, metavar="SECONDS")
    for name in ("status", "stop"):
        command = commands.add_parser(name)
        command.add_argument("session")
    command.add_argument("--remove", action="store_true", help="delete the session directory afterwards")
    return parser


def main(arguments):
    # Internal entry points; they are not part of the command line's help.
    if arguments[:1] == ["_keep"]:
        _keep(Path(arguments[1]), "--owned" in arguments, float(arguments[2]))
        return 0
    if arguments[:1] == ["_supervise"]:
        return _Supervisor(Path(arguments[1])).supervise()

    # Split here because argparse would read the command's own options as ours.
    command = []
    if "--" in arguments:
        split = arguments.index("--")
        arguments, command = arguments[:split], arguments[split + 1:]
    parser = _parser()
    options = parser.parse_args(arguments)
    if (options.action == "run") != bool(command):
        parser.error("use: run SESSION [options] -- COMMAND…")
    try:
        if options.action == "start":
            session = NestedSession.start(
                options.dir, environment=dict(options.env), detached=True, max_lifetime=options.max_lifetime,
                files={name: Path(source) for name, source in options.file})
            print(session.directory)
            return 0
        session = NestedSession(options.session)
        if options.action == "status":
            up, reason = session.status()
            print("up" if up else f"down: {reason}")
            return 0 if up else 1
        if options.action == "stop":
            session.stop()
            if options.remove:
                session.remove()
            return 0
        if options.background:
            number = session.run_background(command, cwd=os.getcwd())._number
            print(session.directory / "out" / f"{number}.stdout")
            print(session.directory / "out" / f"{number}.stderr")
            return 0
        result = session.run(command, cwd=os.getcwd(), timeout=options.timeout)
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        # A signal is a negative status here; shells expect 128 plus its number.
        return result.returncode if result.returncode >= 0 else 128 - result.returncode
    except (SessionError, ValueError, OSError) as error:
        print(f"nested: {error}", file=sys.stderr)
        return 125


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

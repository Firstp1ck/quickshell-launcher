"""Use the packaged launcher under a real compositor without a display, as a person would.

Usage: smoke.py IMAGE [--fuse]

Started by verify-clean-runtime.sh in a container that has sway and wtype but none of the bundled programs. The
applications that the launcher starts are fakes that write their environment down, because nothing of the AppImage
may reach them. With --fuse the AppImage is mounted as on a desktop, which needs /dev/fuse.
"""

import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from backend.version import __version__  # noqa: E402

COMMAND_SECONDS = 60  # One call can unpack the whole AppImage.
WAIT_SECONDS = 15
# The order of the main menu in a home without a history; the one used last moves to the front.
MENUS = ["files", "web", "conversions", "calculator", "clipboard", "repos", "quick-actions"]
FAKE = """#!/bin/sh
env -0 > "{folder}/$$.tmp"
printf '%s\\0' "$0" "$@" > "{folder}/$$.arguments"
mv "{folder}/$$.tmp" "{folder}/$$.environment"
"""
# What starting a program adds by itself: the shell, Gio, and the Flatpak applications the command looks for.
ADDED = {"PWD", "OLDPWD", "SHLVL", "_", "GIO_LAUNCHED_DESKTOP_FILE", "GIO_LAUNCHED_DESKTOP_FILE_PID",
         "DESKTOP_STARTUP_ID", "XDG_ACTIVATION_TOKEN", "XDG_DATA_DIRS"}

# All that the helper may load from the computer.
SYSTEM_LIBRARIES = ("ld-linux", "libc.so", "libm.so", "libdl.so", "libpthread.so", "librt.so", "libresolv.so", "libz.so",
                    "libgcc_s.so", "libexpat.so")


def wait(probe, what, seconds=WAIT_SECONDS):
    deadline = time.monotonic() + seconds
    while not (result := probe()):
        if time.monotonic() > deadline:
            raise RuntimeError(f"Not within {seconds} s: {what}")
        time.sleep(0.05)
    return result


def processes(text):
    """Return the processes with this text in their command line, except those of this test."""
    found = []
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            command = path.read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if text in command and "smoke.py" not in command and int(path.parent.name) != os.getpid():
            found.append(int(path.parent.name))
    return found


class Smoke:
    def __init__(self, image, root):
        self.image, self.root, self.home = image, root, root / "home"
        self.runtime, self.started = root / "run", root / "started"
        for path in (self.home, self.runtime, self.started, root / "applications", root / "bin"):
            path.mkdir(mode=0o700)
        self.menus = list(MENUS)
        self.config = self.runtime / "quickshell-launcher-app/quickshell/launcher/shell.qml"
        self.command = self.home / ".local/bin/quickshell-launcher"
        self.app = self.home / ".local/share/quickshell-launcher/app"
        for name in ("smoke-application", "smoke-terminal", "xdg-open", "wpctl"):
            (root / "bin" / name).write_text(FAKE.format(folder=self.started))
            (root / "bin" / name).chmod(0o755)
        for name, title, extra in (("window", "Qxwindow", ""), ("text", "Qxtext", "Terminal=true\n")):
            (root / "applications" / f"{name}.desktop").write_text(
                f"[Desktop Entry]\nType=Application\nName={title}\nExec=smoke-application {name}\n{extra}")
        (self.home / "documents").mkdir()
        self.document = self.home / "documents/qxreport.txt"
        self.document.write_text("text\n")
        # Values that the AppImage replaces for itself, to see that programs get these back and not its own.
        self.env = {"PATH": f"{root / 'bin'}:/usr/bin:/bin", "HOME": str(self.home), "LANG": "C.UTF-8",
                    "XDG_RUNTIME_DIR": str(self.runtime), "XDG_DATA_DIRS": str(root), "TERMINAL": "smoke-terminal",
                    "LAUNCHER_TRACE": str(root / "trace.jsonl"), "LAUNCHER_OFFLINE": "1",
                    "PYTHONPATH": "/desktop/python", "QT_PLUGIN_PATH": "/desktop/qt plugins",
                    "GI_TYPELIB_PATH": "/desktop/typelibs", "FONTCONFIG_FILE": "/etc/fonts/fonts.conf"}
        self.compositor = self.keyboard = None

    # Around the launcher

    def start_compositor(self):
        config = self.root / "sway.conf"
        config.write_text("output HEADLESS-1 resolution 1280x800\n")
        with (self.root / "sway.log").open("w") as log:
            self.compositor = subprocess.Popen(
                ["sway", "-c", str(config)], stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                env={"PATH": "/usr/bin:/bin", "HOME": str(self.home), "XDG_RUNTIME_DIR": str(self.runtime),
                     "WLR_BACKENDS": "headless", "WLR_RENDERER": "pixman", "WLR_LIBINPUT_NO_DEVICES": "1"})
        sockets = wait(lambda: [path.name for path in self.runtime.glob("wayland-*") if path.suffix != ".lock"],
                       "sway opened its socket")
        self.env["WAYLAND_DISPLAY"] = sockets[0]
        # Without a keyboard no window gets the focus, and wtype takes its own away after every call. This one only waits.
        self.keyboard = subprocess.Popen(["wtype", "-s", "3600000", "x"], env=self.env, stdin=subprocess.DEVNULL)

    def end(self):
        if self.keyboard:
            self.keyboard.kill()
            self.keyboard.wait()
        if self.compositor:
            os.killpg(self.compositor.pid, signal.SIGTERM)
            try:
                self.compositor.wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(self.compositor.pid, signal.SIGKILL)

    def run(self, *command, status=0, **variables):
        """Run a command to its end and return its output, after checking the exit status."""
        # Files, because the instance that a command starts could keep a pipe open.
        with tempfile.TemporaryFile("w+") as output:
            done = subprocess.run([str(each) for each in command], env={**self.env, **variables}, cwd=self.root,
                                  stdin=subprocess.DEVNULL, stdout=output, stderr=output, timeout=COMMAND_SECONDS)
            output.seek(0)
            text = output.read()
        assert done.returncode == status, f"{command}: status {done.returncode}, not {status}\n{text}"
        return text

    def appimage(self, *arguments, **options):
        """Call the image itself, which unpacks itself for the one call."""
        return self.run(self.image, *arguments, APPIMAGE_EXTRACT_AND_RUN="1", **options)

    # Inside the launcher

    def snapshot(self):
        done = subprocess.run([str(self.qs), "ipc", "-p", str(self.config), "call", "launcher", "snapshot"], env=self.env,
                              capture_output=True, text=True, timeout=COMMAND_SECONDS)
        try:
            return json.loads(done.stdout)
        except ValueError:
            return {}

    def shows(self, mode, text="", rows=None):
        """Wait until the window has the keyboard and shows the answer to this mode and text."""
        digest = hashlib.md5(text.encode()).hexdigest()

        def shown():
            now = self.snapshot()
            return (now and (now["mode"], now["text"]) == (mode, digest) and now["focused"] and not now["waiting"]
                    and (now["rows"] if rows is None else now["rows"] == rows))
        try:
            wait(shown, f"{mode} with {text!r}")
        except RuntimeError as error:
            raise RuntimeError(f"{error}: {self.snapshot()}\n{self.log()}") from None

    def log(self):
        return self.run(self.qs, "log", "-p", self.config)

    def keys(self, *arguments):
        self.run("wtype", *arguments)

    def closed(self):
        wait(lambda: self.run(self.command if self.command.exists() else self.image, "status") == "running\n"
             and self.snapshot().get("focused") is False, "the window closed")

    def open_menu(self, name):
        index = self.menus.index(name)
        for _ in range(index):
            self.keys("-k", "Down")
        wait(lambda: self.snapshot()["selected"] == index, f"row {index} selected")
        self.keys("-k", "Return")
        self.menus.insert(0, self.menus.pop(index))
        self.shows(name)

    def check_started(self, *expected):
        """Check the arguments of the fake that ran and that its environment is the one of the desktop."""
        path = wait(lambda: next(self.started.glob("*.environment"), None), f"{expected} was started")
        arguments = path.with_suffix(".arguments").read_text().split("\0")[:-1]
        assert (Path(arguments[0]).name, *arguments[1:]) == expected, arguments
        environment = dict(line.split("=", 1) for line in path.read_text().split("\0") if line)
        wrong = {name: environment.get(name) for name, value in self.env.items()
                 if name not in ADDED and environment.get(name) != value}
        added = {name: value for name, value in environment.items() if name not in self.env and name not in ADDED}
        assert not wrong and not added, f"{expected} got changed variables {wrong} and new ones {added}"
        assert environment["XDG_DATA_DIRS"].split(":")[-1] == str(self.root), environment["XDG_DATA_DIRS"]
        for file in self.started.iterdir():
            file.unlink()

    # The steps

    def one_call(self):
        assert self.appimage("--version").strip() == __version__
        assert self.appimage("status", status=1) == "stopped\n"
        # An instance could not go on running from files that are deleted after the call.
        assert "--install" in self.appimage("toggle", status=1)
        assert not processes("shell.qml")

    def installation(self):
        self.appimage("--install")
        assert self.run(self.command, "--version").strip() == __version__
        self.qs = self.app / "usr/bin/qs"

    def applications(self):
        self.run(self.command, "toggle")
        self.shows("main")
        self.keys("qxwin")
        self.shows("main", "qxwin", 1)
        self.keys("-k", "Return")
        self.check_started("smoke-application", "window")
        self.closed()
        self.run(self.command, "toggle")
        self.shows("main")
        self.keys("qxtext")
        self.shows("main", "qxtext", 1)
        self.keys("-k", "Return")
        self.check_started("smoke-terminal", "-e", "smoke-application", "text")
        self.closed()

    def second_appimage(self):
        """The AppImage has another path for every call and has to reach the installed instance all the same."""
        before = processes("backend.helper")
        assert self.appimage("status") == "running\n"
        self.appimage("toggle")
        self.shows("main")
        self.appimage("toggle")
        self.closed()
        assert len(before) == 1 and processes("backend.helper") == before, (before, processes("backend.helper"))

    def calculator_and_clipboard(self):
        self.run(self.command, "open")
        self.shows("main")
        self.open_menu("calculator")
        self.keys("6*7")
        self.shows("calculator", "6*7")
        self.keys("-k", "Return")
        self.closed()
        self.run(self.command, "open")
        self.shows("main")
        self.keys("-M", "ctrl", "v", "-m", "ctrl")
        wait(lambda: self.snapshot()["text"] == hashlib.md5(b"42").hexdigest(), "the copied result was pasted")
        self.run(self.command, "close")
        self.closed()

    def files_and_quick_actions(self):
        assert "File index refreshed" in self.run(self.command, "refresh-data", status=1)  # 1: offline, no rates.
        index = (self.home / ".cache/quickshell-launcher/files.index").read_bytes().split(b"\0")
        assert os.fsencode(self.document) in index and not [path for path in index if b"/quickshell-launcher/app-" in path]
        self.run(self.command, "open")
        self.shows("main")
        self.open_menu("files")
        self.keys("qxreport")
        self.shows("files", "qxreport", 1)
        self.keys("-k", "Return")
        self.check_started("xdg-open", str(self.document))
        self.closed()
        self.run(self.command, "open")
        self.shows("main")
        self.open_menu("quick-actions")
        self.keys("microphone")
        self.shows("quick-actions", "microphone", 1)
        self.keys("-k", "Return")
        self.check_started("wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "toggle")
        self.closed()

    def surroundings(self):
        """Check what no action shows: certificates for the currency rates, and that nothing was reported."""
        helper, = processes("backend.helper")
        variables = Path(f"/proc/{helper}/environ").read_bytes().decode().split("\0")
        done = subprocess.run([str(self.app / "usr/bin/python3"), "-c",
                               "import ssl; print(ssl.create_default_context().cert_store_stats()['x509_ca'])"],
                              env=dict(line.split("=", 1) for line in variables if line), capture_output=True, text=True,
                              timeout=COMMAND_SECONDS)
        assert int(done.stdout or 0) > 50, done.stdout + done.stderr
        # A library that was forgotten would come from this computer, where it exists, and fit by chance.
        app = self.app.resolve()
        bundled = {path.name for path in (app / "usr/lib").iterdir()}
        for pid in (helper, *processes("shell.qml")):
            paths = {line.split(None, 5)[5] for line in Path(f"/proc/{pid}/maps").read_text().splitlines() if ".so" in line}
            foreign = {path for path in paths if not path.startswith(str(app))}
            allowed = SYSTEM_LIBRARIES if pid == helper else None
            wrong = {path for path in foreign if Path(path).name in bundled
                     or allowed is not None and not Path(path).name.startswith(allowed)}
            assert paths - foreign and not wrong, f"libraries of the computer: {wrong}"
        problems = [line for line in self.log().splitlines() if " WARN" in line or " ERROR" in line]
        assert not problems, "\n".join(problems)

    def removal(self):
        # A running launcher is started again from the new copy.
        before = processes("backend.helper")
        self.appimage("--install")
        assert self.run(self.command, "status") == "running\n" and processes("backend.helper") != before
        assert len(list(self.app.parent.iterdir())) == 2, "the old copy is still there"
        self.appimage("--uninstall")
        assert not self.command.exists() and not self.app.exists()
        wait(lambda: not processes("shell.qml") and not processes("backend.helper"), "the launcher ended")
        assert (self.home / ".local/state/quickshell-launcher").is_dir(), "the histories are gone"

    def mounted(self):
        """The AppImage without an installation: the mount has to outlive the call that made it."""
        self.qs = self.root / "squashfs-root/usr/bin/qs"
        self.run(self.image, "--appimage-extract")
        self.menus = list(MENUS)
        self.run(self.image, "toggle")
        self.shows("main")
        before = processes("backend.helper")
        self.keys("qxwin")
        self.shows("main", "qxwin", 1)
        self.keys("-k", "Return")
        self.check_started("smoke-application", "window")
        self.closed()
        self.run(self.image, "toggle")
        self.shows("main")
        self.run(self.image, "toggle")
        self.closed()
        assert len(before) == 1 and processes("backend.helper") == before, (before, processes("backend.helper"))
        self.run(self.image, "stop")
        wait(lambda: not processes("shell.qml") and not processes("backend.helper"), "the launcher ended")
        wait(lambda: "/tmp/.mount_" not in Path("/proc/mounts").read_text(), "the mounts are gone")


def main():
    image, *options = sys.argv[1:]
    with tempfile.TemporaryDirectory(prefix="smoke-") as folder:
        smoke = Smoke(str(Path(image).resolve()), Path(folder))
        steps = [smoke.one_call, smoke.installation, smoke.applications, smoke.second_appimage,
                 smoke.calculator_and_clipboard, smoke.files_and_quick_actions, smoke.surroundings, smoke.removal]
        if options == ["--fuse"]:
            steps.append(smoke.mounted)
        smoke.start_compositor()
        try:
            for step in steps:
                begin = time.monotonic()
                step()
                print(f"AppImage smoke: {step.__name__.replace('_', ' ')} passed ({time.monotonic() - begin:.1f} s)", flush=True)
        finally:
            for pid in processes("shell.qml"):
                os.kill(pid, signal.SIGTERM)
            smoke.end()
    print("AppImage smoke: everything passed")


if __name__ == "__main__":
    main()

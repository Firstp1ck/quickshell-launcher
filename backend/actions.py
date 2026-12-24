"""Everything that changes the world outside the launcher, behind one replaceable adapter."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlencode

from backend.engine import QUICK_ACTIONS, stop_process
from backend.paths import resolve_paths


PROJECT = Path(__file__).resolve().parents[1]
QUICK_ACTION_DELAY = 0.2
COPY_LIMIT = 3


def web_search_command(query):
    return ["xdg-open", "https://duckduckgo.com/?" + urlencode({"q": query})]


def open_path_command(path):
    return ["dolphin" if os.path.isdir(path) else "xdg-open", path]


def open_repository_command(path):
    return ["kitty", "--working-directory", path, "-e", "nvim", "."]


def quick_action_command(action):
    if action not in QUICK_ACTIONS:
        raise ValueError(f"Unknown quick action: {action}")
    paths = resolve_paths()
    if action.startswith("screenshot-"):
        return [str(paths.screenshot_script), action.removeprefix("screenshot-")]
    commands = {
        "color-picker": ["hyprpicker", "--autocopy", "--format", "hex"],
        "notifications": ["swaync-client", "-t", "-sw"],
        "waybar": [str(paths.waybar_script)],
        "mute-output": ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"],
        "mute-microphone": ["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "toggle"],
    }
    return commands.get(action, [str(paths.power_script), action])


def start_detached(command, *, cwd=None, env=None):
    """Start a program that outlives the caller and shares no session or descriptor with it."""
    # Programs start in the home directory, as from the Hyprland binding, not in this checkout.
    process = subprocess.Popen(command, cwd=cwd or resolve_paths().home, env=env, start_new_session=True,
                               close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    # The helper lives long; without a waiter every finished program would stay a zombie.
    threading.Thread(target=process.wait, name=f"wait-{process.pid}", daemon=True).start()


def start_quick_action_step(action, *, env=None):
    start_detached([sys.executable, "-m", "backend.cli", "quick-action", action], cwd=PROJECT, env=env)


def leave_caller_session():
    """Give a long-lived process its own session and the home directory as working directory.

    Call once at the start of the helper: Gio starts applications in the session and
    directory of the calling process and offers no option for either.
    """
    try:
        os.setsid()
    except PermissionError:
        pass  # Already the leader of its process group, for example when run from a shell.
    os.chdir(resolve_paths().home)


class LiveActions:
    """Runs the real commands."""

    STARTING = object()  # Stands for a wl-copy whose process is not known yet.

    def __init__(self):
        # Guards the two below; never held while a copy starts or runs, or the exit would wait without a limit.
        self.copy_changed = threading.Condition()
        self.copy = None  # The wl-copy that has not returned yet, or STARTING.
        self.copies_ended = False

    def copy_text(self, text):
        with self.copy_changed:
            if self.copies_ended:
                raise ValueError("The launcher is ending")
            self.copy = self.STARTING
        process = None
        try:
            # wl-copy leaves a process behind that serves the clipboard, so it must not hold a pipe.
            process = subprocess.Popen(["wl-copy", "--type", "text/plain"], stdin=subprocess.PIPE,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            with self.copy_changed:
                late = self.copies_ended
                if not late:
                    self.copy = process
            if late:
                # Not politely: the helper can exit any moment, and closing the pipe first would copy an empty text.
                process.kill()
                raise ValueError("The launcher is ending")
            process.communicate(text.encode(), timeout=COPY_LIMIT)
        finally:
            if process:
                stop_process(process)
            with self.copy_changed:
                self.copy = None  # The process object holds the text.
                self.copy_changed.notify_all()
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, process.args)

    def end_copy(self, limit):
        """End a wl-copy that has not returned, within twice the limit, and start no other one.

        One that is just being started is ended by copy_text as soon as its process is known; this waits for that,
        up to the limit. A start that stalls for longer cannot be ended from here: if the caller exits then, a
        wl-copy that exists already stays behind and may copy an empty text.
        The process that a finished wl-copy left behind to serve the clipboard is not touched.
        """
        with self.copy_changed:
            self.copies_ended = True
            self.copy_changed.wait_for(lambda: self.copy is not self.STARTING, limit)
            process = self.copy
        if process is None or process is self.STARTING:
            return
        for end in (process.terminate, process.kill):
            end()
            try:
                process.wait(limit)
                return
            except subprocess.TimeoutExpired:
                continue

    def start_application(self, app_id):
        # Imported here so that the delayed quick-action step does not load Gio.
        from backend import apps
        if not apps.launch_application(apps.find_application(app_id), None):
            raise ValueError("The application could not be started")

    def open_path(self, path):
        start_detached(open_path_command(path))

    def web_search(self, query):
        start_detached(web_search_command(query))

    def open_repository(self, path):
        start_detached(open_repository_command(path))

    def quick_action(self, action):
        """First step: start the detached child that calls run_quick_action."""
        if action not in QUICK_ACTIONS:
            raise ValueError(f"Unknown quick action: {action}")
        start_quick_action_step(action)

    def run_quick_action(self, action):
        """Second step: wait until the launcher has released focus, then run the command."""
        command = quick_action_command(action)
        time.sleep(QUICK_ACTION_DELAY)
        start_detached(command)

    def notify(self, message):
        if shutil.which("notify-send"):
            start_detached(["notify-send", "Launcher", message])


class RecordingActions:
    """Appends each intent to a file as one JSON line and runs nothing."""

    def __init__(self, path):
        self.path = os.path.abspath(path)
        self._append(b"")  # Fail at start, not at the first action.

    def _append(self, line):
        descriptor = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            os.write(descriptor, line)
        finally:
            os.close(descriptor)

    def _record(self, action, **fields):
        intent = {"ts": time.monotonic_ns(), "action": action, **fields}
        self._append(json.dumps(intent).encode() + b"\n")

    def copy_text(self, text):
        data = text.encode()
        self._record("copy", argv=["wl-copy", "--type", "text/plain"], length=len(data),
                     sha256=hashlib.sha256(data).hexdigest())

    def end_copy(self, limit):
        """Nothing was started, so nothing has to end."""

    def start_application(self, app_id):
        self._record("start-application", id=app_id)

    def open_path(self, path):
        self._record("open-path", argv=open_path_command(path))

    def web_search(self, query):
        self._record("web-search", argv=web_search_command(query))

    def open_repository(self, path):
        self._record("open-repository", argv=open_repository_command(path))

    def quick_action(self, action):
        # The delayed step is the launcher's own process and only records as well, so a
        # recorded session shows the real distance between closing and the command.
        if action not in QUICK_ACTIONS:
            raise ValueError(f"Unknown quick action: {action}")
        self._record("quick-action", name=action)
        start_quick_action_step(action, env={**os.environ, "LAUNCHER_ACTIONS": f"record:{self.path}"})

    def run_quick_action(self, action):
        command = quick_action_command(action)
        time.sleep(QUICK_ACTION_DELAY)
        self._record("quick-action-command", name=action, argv=command)

    def notify(self, message):
        self._record("notify", argv=["notify-send", "Launcher", message])


def actions_from_environment():
    """Return the adapter LAUNCHER_ACTIONS selects; the only place that chooses the live one."""
    value = os.environ.get("LAUNCHER_ACTIONS")
    if value is None:
        return LiveActions()
    kind, separator, path = value.partition(":")
    if kind != "record" or not separator or not path:
        raise ValueError(f"LAUNCHER_ACTIONS must be record:<file>, not {value!r}")
    try:
        return RecordingActions(path)
    except OSError as error:
        raise ValueError(f"LAUNCHER_ACTIONS cannot be recorded: {error}") from error

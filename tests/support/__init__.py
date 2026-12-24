"""Isolation and data builders shared by the backend tests."""

import json
import os
from pathlib import Path
import select
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from xml.sax.saxutils import quoteattr


PROJECT = Path(__file__).resolve().parents[2]
QUICK_ACTION_PROGRAMS = ("hyprpicker", "swaync-client", "wpctl")
QUICK_ACTION_SCRIPTS = ("hypr/scripts/screenshot.py", "hypr/scripts/toggle_waybar.sh", "waybar/scripts/power_action.sh")
# At run time only the calculator and the unit conversions need it.
needs_qalc = unittest.skipUnless(shutil.which("qalc"), "qalc is not installed")
FAKE_PROGRAM = f"""#!{sys.executable} -B
import json, os, sys, time
stdin = sys.stdin.buffer.read()
capture = os.environ['FAKE_CAPTURE']
name = f"{{time.monotonic_ns()}}-{{os.getpid()}}"
data = {{'program': os.path.basename(sys.argv[0]), 'path': sys.argv[0], 'args': sys.argv[1:], 'cwd': os.getcwd(),
        'stdin': stdin.decode('latin-1'), 'time': time.monotonic_ns(), 'own_session': os.getsid(0) == os.getpid(),
        'fds': {{fd: os.readlink(f'/proc/self/fd/{{fd}}') for fd in ('0', '1', '2')}}}}
with open(os.path.join(capture, '.' + name), 'w') as output:
    json.dump(data, output)
os.rename(os.path.join(capture, '.' + name), os.path.join(capture, name))
"""
STUBBORN_PROGRAM = f"""#!{sys.executable} -B
import os, signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
with open(os.environ['FAKE_CAPTURE'] + '/.pid', 'w') as output:
    output.write(str(os.getpid()))
os.rename(os.environ['FAKE_CAPTURE'] + '/.pid', os.environ['FAKE_CAPTURE'] + '/pid')
time.sleep(30)
"""


def fake_fzf(script, version="0.68.0"):
    """Return a Python program that answers the question for its version and is the given one otherwise."""
    shebang, code = script.split("\n", 1)
    return f"{shebang}\nimport sys\nif sys.argv[1:] == ['--version']:\n    sys.exit(print('{version} (fake)'))\n{code}"


def wait_until(probe, timeout=5, message="condition was not met in time"):
    """Return the first true result of probe, or fail at the deadline."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := probe():
            return result
        time.sleep(0.01)
    raise AssertionError(message)


def read_line(stream, timeout=5):
    """Read one line of an unbuffered binary pipe, or fail at the deadline; no other line may follow it yet."""
    data = b""
    deadline = time.monotonic() + timeout
    while not data.endswith(b"\n"):
        if not select.select([stream], [], [], max(0, deadline - time.monotonic()))[0]:
            raise AssertionError(f"no complete line in time, only {data!r}")
        chunk = os.read(stream.fileno(), 65536)
        if not chunk:
            raise AssertionError(f"the pipe was closed after {data!r}")
        data += chunk
    return data


class LauncherTestCase(unittest.TestCase):
    """Runs every test in a private home with recorded actions and no way to the desktop."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="launcher-test-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home = self.root / "home"
        self.config = self.root / "config"
        self.cache = self.root / "cache/quickshell-launcher"
        self.state = self.root / "state/quickshell-launcher"
        self.data = self.root / "data"
        self.wofi_cache = self.root / "cache/wofi"
        self.wofi_state = self.root / "state/wofi"
        self.intents_file = self.root / "intents.jsonl"
        self.capture = self.root / "capture"
        for path in (self.home, self.config, self.data, self.capture, self.root / "repos"):
            path.mkdir()
        # Built from nothing: the session bus, Wayland, X11 and Hyprland variables stay out.
        environment = {
            "PATH": os.environ.get("PATH", "/usr/bin"),
            "LC_ALL": "C.UTF-8",
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.config),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_DATA_HOME": str(self.data),
            "XDG_RUNTIME_DIR": str(self.root),
            "PYTHONDONTWRITEBYTECODE": "1",
            "FAKE_CAPTURE": str(self.capture),
            "TERMINAL": "kitty",
            "EDITOR": "nvim",
            "LAUNCHER_ACTIONS": f"record:{self.intents_file}",
            "LAUNCHER_OFFLINE": "1",
            # Replaced as well, so that a test without the offline switch still cannot reach a real address.
            "LAUNCHER_RATE_URLS": (self.root / "absent-rates.json").as_uri(),
            "LAUNCHER_ECB_URL": (self.root / "absent-ecb.xml").as_uri(),
            "LAUNCHER_REPO_ROOT": str(self.root / "repos"),
        }
        patcher = mock.patch.dict(os.environ, environment, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def intents(self):
        if not self.intents_file.exists():
            return []
        return [json.loads(line) for line in self.intents_file.read_text().splitlines()]

    def fake_programs(self, *names, script=FAKE_PROGRAM):
        """Put fakes first on PATH; they write what they were started with to self.capture."""
        directory = self.root / "fake bin"
        directory.mkdir(exist_ok=True)
        for name in names:
            write_executable(directory / name, script)
        os.environ["PATH"] = f"{directory}:{os.environ['PATH']}"
        return directory

    def provide_quick_actions(self):
        """Make all quick actions available, whatever this computer has."""
        quick_action_scripts(self.config)
        return self.fake_programs(*QUICK_ACTION_PROGRAMS)

    def provide_qalc(self):
        """Let 6*10 be calculated for tests that are about something else, also without the real qalc."""
        if not shutil.which("qalc"):
            self.fake_programs("qalc", script="#!/bin/sh\necho '6 × 10 = 60'\n")

    def use_live_actions(self, *names):
        """Allow the live adapter, with nothing but the named fakes on PATH."""
        os.environ["PATH"] = str(self.fake_programs(*names))
        del os.environ["LAUNCHER_ACTIONS"]

    def captured(self, count=1):
        def programs():
            files = sorted(path for path in self.capture.iterdir() if path.name[0].isdigit())
            return files if len(files) >= count else None
        return [json.loads(path.read_text()) for path in
                wait_until(programs, message=f"{count} fake program(s) did not run")]

    def run_backend(self, *arguments, **options):
        """Run python3 -m backend.cli in a process of its own."""
        return subprocess.run([sys.executable, "-B", "-m", "backend.cli", *arguments], cwd=PROJECT,
                              capture_output=True, text=True, timeout=30, **options)


def write_executable(path, script=FAKE_PROGRAM):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(script)
    path.chmod(0o755)
    return path


def quick_action_scripts(config):
    """Write the scripts that quick actions call below a configuration directory; they do nothing."""
    return [write_executable(config / name, "#!/bin/sh\n") for name in QUICK_ACTION_SCRIPTS]


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def directory_contents(*directories):
    """Describe every file and directory below the given ones, to prove that nothing changed."""
    return {str(path): (path.read_bytes() if path.is_file() else None, path.stat().st_mtime_ns, path.stat().st_mode)
            for directory in directories for path in (directory, *sorted(directory.rglob("*")))}


def desktop_entry(directory, name, *, title=None, extra="Exec=true\n"):
    return write_text(Path(directory) / "applications" / f"{name}.desktop",
                      f"[Desktop Entry]\nType=Application\nName={title or name}\n{extra}")


def clipboard_database(path, contents, *, wal=False):
    """Create the tracker's database; ids count from 1 in the given order."""
    database = sqlite3.connect(path)
    if wal:
        database.execute("PRAGMA journal_mode=WAL")
    database.execute("CREATE TABLE c (id INTEGER PRIMARY KEY AUTOINCREMENT, contents TEXT)")
    database.executemany("INSERT INTO c (contents) VALUES (?)", [(item,) for item in contents])
    database.commit()
    database.close()
    return path


def rate_values(codes):
    """One euro buys 0.95 CHF, 1.10 USD, 0.80 GBP and 2 of every other currency."""
    known = {"EUR": "1", "CHF": "0.95", "USD": "1.10", "GBP": "0.80"}
    return {code: known.get(code, "2") for code in codes}


def rate_cache(codes, **changes):
    return {"date": "2026-01-02", "fetched_at": time.time(), "source": "Currency API",
            "rates": rate_values(codes), **changes}


def rate_source(path, codes):
    """Write a Currency API answer and return its file: URL."""
    return write_text(path, json.dumps({"date": "2026-01-02", "eur": {
        code.lower(): float(value) for code, value in rate_values(codes).items()}})).as_uri()


def ecb_source(path):
    return write_text(path, """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
 xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref"><Cube><Cube time="2026-01-05">
<Cube currency="USD" rate="1.2"/><Cube currency="CHF" rate="0.9"/></Cube></Cube></gesmes:Envelope>
""").as_uri()


def file_index(directory, paths, roots):
    """Write an index and the roots it was built for."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "files.index").write_bytes(b"".join(os.fsencode(str(path)) + b"\0" for path in paths))
    (directory / "files-roots.json").write_text(json.dumps([str(root) for root in roots]))


def recent_files(path, entries):
    """Write a recently-used.xbel from (uri, ISO time) pairs."""
    bookmarks = "".join(f"<bookmark href={quoteattr(uri)} added={quoteattr(stamp)} modified={quoteattr(stamp)} "
                        f"visited={quoteattr(stamp)}/>" for uri, stamp in entries)
    return write_text(path, f'<?xml version="1.0" encoding="UTF-8"?><xbel version="1.0">{bookmarks}</xbel>')

"""Runs the real helper process and checks every line it writes against the protocol."""

import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time

from backend import engine, protocol
from tests.support import PROJECT, LauncherTestCase, wait_until


# Logs each start as "<kind> <pid>", waits while the file hold-<kind> exists, then becomes
# the real program. The kind is the query for fzf and the job for fd.
HELD_PROGRAM = f"""#!{sys.executable} -B
import os, sys, time
name, arguments = os.path.basename(sys.argv[0]), sys.argv[1:]
kind = (arguments[arguments.index('--filter') + 1] if '--filter' in arguments else 'version' if name == 'fzf' else
        'scan' if '--prune' in arguments else 'index')
capture = os.environ['FAKE_CAPTURE']
with open(f'{{capture}}/{{name}}.log', 'a') as log:
    log.write(f'{{kind}} {{os.getpid()}}\\n')
deadline = time.monotonic() + 30
while os.path.exists(f'{{capture}}/hold-{{kind}}') and time.monotonic() < deadline:
    time.sleep(0.01)
real = {json.dumps({"fzf": shutil.which("fzf"), "fd": engine.find_fd()})}[name]
os.execv(real, [real, *arguments])
"""


def is_running(pid):
    try:
        # A zombie has ended; the field after the name in parentheses is the state.
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class HelperProcess:
    """The helper with its pipes, a log of its events and the bookkeeping QML would do."""

    def __init__(self, stderr):
        self.stderr = stderr
        with stderr.open("ab") as errors:
            self.process = subprocess.Popen([sys.executable, "-B", "-u", "-m", "backend.helper"], cwd=PROJECT,
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors)
        self.events = []
        self.problems = []
        self.ended = False
        self.changed = threading.Condition()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.session = 0
        self.gen = 0

    def _read(self):
        for line in self.process.stdout:
            with self.changed:
                try:
                    event = json.loads(line)
                    protocol.validate_event(event)
                    self.events.append(event)
                except ValueError as error:
                    self.problems.append((error, line))
                self.changed.notify_all()
        with self.changed:
            self.ended = True
            self.changed.notify_all()

    def wait(self, since=0, timeout=5, **fields):
        """Return the first event after position `since` that has these fields."""
        def found():
            return next((event for event in self.events[since:]
                         if all(event.get(name) == value for name, value in fields.items())), None)
        with self.changed:
            self.changed.wait_for(lambda: found() or self.ended or self.problems, timeout)
            if event := found():
                return event
            raise AssertionError(f"no event {fields}; got {self.events[since:]}, invalid {self.problems}, "
                                 f"ended {self.ended}, standard error: {self.stderr.read_text()}")

    def write(self, data):
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def send(self, op, **fields):
        self.write(json.dumps({"op": op, **fields}).encode() + b"\n")

    def open(self):
        self.session += 1
        self.gen = 0
        self.send("open", session=self.session)
        return self.wait(event="rows", session=self.session, gen=0)["rows"]

    def close(self):
        self.send("close", session=self.session)

    def send_query(self, mode, text=""):
        self.gen += 1
        self.send("query", session=self.session, gen=self.gen, mode=mode, text=text)

    def query(self, mode, text="", timeout=5):
        self.send_query(mode, text)
        return self.wait(event="rows", session=self.session, gen=self.gen, timeout=timeout)["rows"]

    def activate(self, row, key="enter", **changes):
        since = len(self.events)
        request = {"session": self.session, "gen": self.gen, "row": row, "key": key, **changes}
        self.send("activate", **request)
        event = self.wait(since, event="effect", session=request["session"], gen=request["gen"])
        return {name: value for name, value in event.items() if name not in ("event", "session", "gen")}

    def fence(self):
        """Return once every request sent so far has been dispatched."""
        since = len(self.events)
        self.send("fence")
        self.wait(since, event="error", message="Unknown request: fence")

    def finish(self, timeout=5):
        """Wait for the exit after it was asked for; return (status, seconds)."""
        begin = time.monotonic()
        status = self.process.wait(timeout)
        return status, time.monotonic() - begin


class HelperTestCase(LauncherTestCase):
    def setUp(self):
        super().setUp()
        self.system = self.root / "system"
        os.environ["XDG_DATA_DIRS"] = str(self.system)
        self.stderr = self.root / "helper.stderr"
        self.helpers = []
        self.addCleanup(self.end_everything)

    def start(self):
        helper = HelperProcess(self.stderr)
        self.helpers.append(helper)
        helper.wait(event="ready", protocol=1)
        return helper

    def own_processes(self):
        """Return the pids of all processes started, however indirectly, by this test."""
        mark = b"FAKE_CAPTURE=" + os.fsencode(self.capture)
        found = []
        for entry in Path("/proc").iterdir():
            try:
                if entry.name.isdigit() and mark in (entry / "environ").read_bytes().split(b"\0"):
                    found.append(int(entry.name))
            except OSError:
                continue
        return found

    def end_everything(self):
        for helper in self.helpers:
            helper.process.kill()
            helper.process.wait(5)
        for pid in self.own_processes():
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        wait_until(lambda: not self.own_processes(), message="a process of the test cannot be ended")
        for helper in self.helpers:
            helper.reader.join(5)
            helper.process.stdout.close()
            try:
                helper.process.stdin.close()
            except BrokenPipeError:
                pass
        self.assertEqual([problem for helper in self.helpers for problem in helper.problems], [],
                         "the helper wrote lines that do not follow the protocol")

    def hold(self, *kinds):
        """Make the fake fzf and fd wait for these queries or jobs."""
        self.fake_programs("fzf", "fd", script=HELD_PROGRAM)
        for kind in kinds:
            (self.capture / f"hold-{kind}").touch()

    def release(self, kind):
        (self.capture / f"hold-{kind}").unlink()

    def held(self, program, kind):
        """Return the pids of the starts of a held program so far."""
        log = self.capture / f"{program}.log"
        lines = log.read_text().splitlines() if log.exists() else []
        return [int(line.rsplit(" ", 1)[1]) for line in lines if line.rsplit(" ", 1)[0] == kind]

    def wait_held(self, program, kind, count=1):
        return wait_until(lambda: pids if len(pids := self.held(program, kind)) >= count else None,
                          message=f"{program} was not started for {kind}")[count - 1]

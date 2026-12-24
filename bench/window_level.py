"""Times the real launcher in an isolated nested session, from outside and through its trace."""

from collections import defaultdict
from pathlib import Path
import time

from bench.data import MENUS
from bench.trace import TraceReader, milliseconds
from tests.nested import session as nested
from tests.support import PROJECT, wait_until

LAUNCHER = PROJECT / "bin/quickshell-launcher"
# (mode, what is typed before, the measured key)
KEYS = (
    ("main", "edi", "t"),
    ("files", "repor", "t"),
    ("web", "weathe", "r"),
    ("conversions", "fran", "c"),
    ("convert:weight", "10 k", "g"),
    ("calculator", "6*1", "0"),
    ("clipboard", "meetin", "g"),
    ("repos", "serve", "r"),
    ("quick-actions", "screensho", "t"),
)
OPENINGS_BEFORE_MEMORY = 10
# Longer than the pause for more keys, the longest query and a frame together.
REST = 0.4
# Ends a session whose harness hangs.
LIFETIME = 15 * 60


class WindowLevel:
    def __init__(self, session, home):
        self.session = session
        self.home = home
        self.trace = TraceReader(home.trace)
        self.values = defaultdict(list)

    def add(self, name, what, value):
        self.values[name, what].append(value)

    # The launcher

    def launcher(self, command):
        self.session.run([LAUNCHER, command], environment=self.home.environment, check=True)

    def processes(self, part):
        return [int(line.split()[0]) for line in self.session.processes()
                if part in line and " ipc " not in line and "quickshell-launcher " not in line]

    def helpers(self):
        return self.processes("-m backend.helper")

    def stop(self):
        self.launcher("stop")
        wait_until(lambda: not self.helpers(), message="the helper did not end")

    def open(self):
        """Toggle a closed launcher; return the time of the call and the position in the trace before it."""
        self.home.refresh()
        since, begin = self.trace.mark(), time.monotonic_ns()
        self.launcher("toggle")
        return begin, since

    def painted(self, since, **fields):
        return self.trace.wait(since, point="painted", **fields)

    def close(self):
        since = self.trace.mark()
        self.launcher("close")
        self.trace.wait(since, op="close")
        self.trace.wait_quiet(REST)

    def measure_cold(self, count):
        for number in range(count + 1):
            self.stop()
            begin, since = self.open()
            painted = self.painted(since, gen=0)
            # The first start of a home also imports and fills the caches of Quickshell.
            if number:
                self.add("window.cold", "toggle without an instance to the first rows on screen",
                         milliseconds(begin, painted))
            self.trace.wait_quiet(REST)
        self.close()

    def measure_warm(self, count):
        for _ in range(count):
            begin, since = self.open()
            painted = self.painted(since, gen=0)
            shown = self.trace.wait(since, point="shown")
            visible = self.trace.wait(since, point="visible")
            self.add("window.warm.toggle-visible", "toggle of a running instance to the first frame",
                     milliseconds(begin, visible))
            self.add("window.warm.toggle-painted", "toggle of a running instance to its new rows on screen",
                     milliseconds(begin, painted))
            self.add("window.warm.shown-visible", "the same without the command, to the first frame",
                     milliseconds(shown, visible))
            self.add("window.warm.shown-painted", "the same without the command, to the new rows on screen",
                     milliseconds(shown, painted))
            self.close()

    # Keys

    def enter(self, mode):
        """Open the launcher in a mode, the way a user does."""
        _, since = self.open()
        self.painted(since, gen=0)
        if mode == "main":
            return
        menu = "conversions" if mode.startswith("convert:") else mode
        self.step(menu, lambda: self.session.press(*["Down"] * MENUS.index(menu), "Return"))
        if mode != menu:
            self.step(mode, lambda: self.session.press("Return"))

    def step(self, mode, act):
        """Do something that asks one question; return the question and when its rows were on screen."""
        since = self.trace.mark()
        act()
        question = self.trace.wait(since, op="query", mode=mode)
        return question, self.painted(since, session=question["session"], gen=question["gen"])

    def measure_keys(self, rounds, repeats):
        for _ in range(rounds):
            for mode, before, key in KEYS:
                self.enter(mode)
                self.trace.wait_quiet(REST)
                self.session.type_text(before)
                self.trace.wait_quiet(REST)
                for _ in range(repeats):
                    begin = time.monotonic_ns()
                    question, painted = self.step(mode, lambda: self.session.type_text(key))
                    self.add(f"window.query.{mode}", "query received to its rows on screen",
                             milliseconds(question, painted))
                    self.add(f"window.key.{mode}", "key sent to its rows on screen", milliseconds(begin, painted))
                    self.step(mode, lambda: self.session.press("BackSpace"))
                self.close()

    # Memory

    def measure_memory(self, count):
        for _ in range(count):
            self.stop()
            self.launcher("start")
            for _ in range(OPENINGS_BEFORE_MEMORY):
                _, since = self.open()
                self.painted(since, gen=0)
                self.close()
            for name, part in (("quickshell", "quickshell/launcher/shell.qml"), ("helper", "-m backend.helper")):
                [pid] = self.processes(part)
                self.add(f"memory.{name}", f"resident after {OPENINGS_BEFORE_MEMORY} openings", resident(pid))


def resident(pid):
    """Return the resident memory of a process in MiB."""
    line = next(line for line in Path(f"/proc/{pid}/status").read_text().splitlines() if line.startswith("VmRSS:"))
    return int(line.split()[1]) / 1024


def run(data, directory, *, cold, warm, rounds, repeats, memory):
    session = nested.NestedSession.start(directory, environment={"LC_ALL": "C.UTF-8", "LANGUAGE": "en"},
                                         max_lifetime=LIFETIME)
    try:
        home = data.home(session.home)
        level = WindowLevel(session, home)
        level.measure_cold(cold)
        level.measure_warm(warm)
        level.measure_keys(rounds, repeats)
        level.measure_memory(memory)
        data.verify_index(home)
        return dict(level.values)
    finally:
        session.stop()

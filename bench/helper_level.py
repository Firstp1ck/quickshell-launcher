"""Times the helper alone, without a window. All times are differences of stamps in its trace."""

from collections import defaultdict
import os
import shutil
import time
from unittest import mock

from backend.engine import find_fd
from bench.idle import wait_idle
from bench.trace import TraceReader, milliseconds
from tests.support.helper import HelperProcess

# (mode, text): one empty and one typical question per mode where both do different work.
QUERIES = (
    ("main", "edit"),
    ("files", ""),
    ("files", "report"),
    ("files", "budget meeting pdf"),
    ("web", "weather tomorrow"),
    ("conversions", ""),
    ("conversions", "franc"),
    ("conversions", "10 CHF"),
    ("convert:weight", "10 kg"),
    ("calculator", "sqrt(81)*2"),
    ("clipboard", ""),
    ("clipboard", "meeting"),
    ("repos", ""),
    ("repos", "server"),
    ("quick-actions", "screenshot"),
)
SCAN_LIMIT = 15


def missing_tools():
    missing = [tool for tool in ("fzf", "qalc") if shutil.which(tool) is None]
    return missing if find_fd() else ["fd", *missing]


def isolated(home):
    """Replace the whole environment, so no path or socket of the real session is known."""
    return mock.patch.dict(os.environ, {
        "PATH": os.environ["PATH"],
        "LC_ALL": "C.UTF-8",
        "HOME": str(home.path),
        "XDG_CONFIG_HOME": str(home.path / ".config"),
        "XDG_CACHE_HOME": str(home.path / ".cache"),
        "XDG_STATE_HOME": str(home.path / ".local/state"),
        "XDG_DATA_HOME": str(home.path / ".local/share"),
        "XDG_RUNTIME_DIR": str(home.path),
        **home.environment,
    }, clear=True)


class HelperLevel:
    def __init__(self, home):
        self.home = home
        self.trace = TraceReader(home.trace)
        self.values = defaultdict(list)
        self.applications = None

    def start(self):
        """Start a helper and return it with the milliseconds until it was ready."""
        since, begin = self.trace.mark(), time.monotonic_ns()
        helper = HelperProcess(self.home.path / "helper.stderr")
        try:
            helper.wait(event="ready", timeout=20)
        except BaseException:
            self.end(helper)
            raise
        return helper, milliseconds(begin, self.trace.wait(since, event="ready"))

    @staticmethod
    def end(helper):
        helper.process.stdin.close()
        try:
            helper.process.wait(5)
        finally:
            helper.process.kill()
            helper.process.wait()
            helper.reader.join(5)
            helper.process.stdout.close()

    def open(self, helper):
        self.home.refresh()
        since = self.trace.mark()
        rows = helper.open()
        self.applications = sum(row["kind"] == "app" for row in rows)
        return self.answer_time(since, "open")

    def query(self, helper, mode, text):
        since = self.trace.mark()
        rows = helper.query(mode, text, timeout=15)
        if all(row["kind"] == "message" for row in rows):
            raise RuntimeError(f"nothing was found for {text!r} in {mode}: {rows[0]['title']}")
        return self.answer_time(since, "query")

    @staticmethod
    def rest(helper, scan_since=None):
        """Wait for the jobs of an opening, or the next measure would share the computer with them.

        `scan_since` is the position in the events before the query that started the repository scan.
        """
        if scan_since is not None:
            helper.wait(scan_since, timeout=SCAN_LIMIT, event="changed", modes=["repos"])
        wait_idle(helper.process.pid)

    def answer_time(self, since, operation):
        request = self.trace.wait(since, op=operation)
        generation = request.get("gen", 0)
        return milliseconds(request, self.trace.wait(since, event="rows", session=request["session"], gen=generation))

    def measure(self, starts, cold, rounds, repeats):
        """Return {(name, description): milliseconds}. Every round visits all queries, so slow drift hits all alike."""
        with isolated(self.home):
            # The first start also imports, which happens once per home.
            self.end(self.start()[0])
            for _ in range(starts):
                helper, elapsed = self.start()
                self.end(helper)
                self.values["helper.start", "process start to ready"].append(elapsed)
            helper, _ = self.start()
            try:
                self.rest(helper)
                for _ in range(cold):
                    for mode, text in QUERIES:
                        opened = self.open(helper)
                        since = len(helper.events)
                        self.values["helper.open", "open to the rows of the main menu"].append(opened)
                        self.values[f"helper.cold.{mode}:{text}", "query to rows, first query after an opening"].append(
                            self.query(helper, mode, text))
                        # Before the close, which would cancel the scan without an event.
                        self.rest(helper, since if mode == "repos" else None)
                        helper.close()
                for _ in range(rounds):
                    self.open(helper)
                    since = len(helper.events)
                    for mode, text in QUERIES:  # Starts the repository scan, so that it ends before the measuring.
                        self.query(helper, mode, text)
                    self.rest(helper, since)
                    for mode, text in QUERIES:
                        for _ in range(repeats):
                            self.values[f"helper.warm.{mode}:{text}", "query to rows, repeated in one opening"].append(
                                self.query(helper, mode, text))
                    helper.close()
            finally:
                self.end(helper)
        return dict(self.values)

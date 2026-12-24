import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from unittest import mock

from backend.engine import find_fd
from bench import __main__ as command, helper_level, stats, window_level
from bench.data import MENUS, Data, Sizes, generated_paths
from bench.idle import wait_idle
from bench.trace import TraceReader
from tests.support import PROJECT, LauncherTestCase, needs_qalc, write_executable

# Longer than all the queries of an iteration that does not wait for the scan.
SLOW_SCAN = f"""#!/bin/sh
sleep 0.5
exec {find_fd()} "$@"
"""


def measured(*values):
    return stats.summary("a wait", "ms", list(values))


class StatisticsTests(LauncherTestCase):
    def test_summary(self):
        self.assertEqual(measured(*range(11, 0, -1)), {
            "what": "a wait", "unit": "ms", "n": 11, "median": 6, "p10": 2, "p90": 10, "min": 1, "max": 11})
        self.assertEqual(measured(1, 2)["median"], 1.5)
        single = measured(3)
        self.assertEqual({single[name] for name in ("median", "p10", "p90", "min", "max")}, {3})

    def test_a_change_beyond_the_spread_is_marked_in_its_direction(self):
        slow, fast = measured(98, 99, 100, 101, 102), measured(48, 49, 50, 51, 52)
        self.assertEqual(stats.verdict(slow, fast), "lower")
        self.assertEqual(stats.verdict(fast, slow), "HIGHER")

    def test_noise_is_not_marked(self):
        steady = measured(98, 99, 100, 101, 102)
        for reason, other in (("equal", steady),
                              ("small, although the ranges are apart", measured(93, 93, 93, 93, 93)),
                              ("its own range reaches the other median", measured(60, 65, 70, 100, 140)),
                              ("nothing changed at zero", None)):
            with self.subTest(reason):
                pair = (steady, other) if other else (measured(*[0] * 5),) * 2
                self.assertEqual(stats.verdict(*pair), "")
                self.assertEqual(stats.verdict(*reversed(pair)), "")
        self.assertEqual(stats.verdict(steady, measured(50, 50, 50, 50)), "too few values")

    def test_comparison_shows_both_medians_and_what_differs(self):
        def report(**changes):
            return {"mode": "full", "versions": {"fzf": "1"}, "data": {"paths": 5},
                    "measures": {"a": measured(*[100] * 5), "b": measured(*[10] * 5)}, **changes}
        before = report()
        after = report(mode="quick", measures={"a": measured(*[50] * 5), "c": measured(1)})
        lines = stats.comparison_table(before, after).splitlines()
        self.assertEqual([line.split() for line in lines[1:]], [["a", "ms", "100.00", "50.00", "-50.0", "%", "lower"]])
        self.assertEqual(stats.differences(before, before), [])
        self.assertEqual(stats.differences(before, after),
                         ["mode: full / quick", "only in the first: b", "only in the second: c"])


class DataTests(LauncherTestCase):
    def test_the_same_seed_gives_the_same_paths(self):
        first, second = (generated_paths(3000, random.Random(1)) for _ in range(2))
        self.assertEqual(first, second)
        self.assertEqual(len(first), 3000)

    def test_a_trace_line_is_read_once_it_is_complete(self):
        path = self.root / "trace.jsonl"
        reader = TraceReader(path)
        self.assertEqual(reader.read(), [])
        path.write_text('{"op": "open"}\n{"op": "clo')
        self.assertEqual(reader.read(), [{"op": "open"}])
        with path.open("a") as stream:
            stream.write('se"}\n')
        self.assertEqual(reader.read(), [{"op": "open"}, {"op": "close"}])


class IdleTests(LauncherTestCase):
    def start(self, code):
        process = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        for cleanup in (process.stdout.close, process.stdin.close, process.wait, process.kill):
            self.addCleanup(cleanup)
        self.assertEqual(process.stdout.readline(), b"ready\n")
        return process

    def test_waits_for_the_end_of_work_in_any_thread(self):
        process = self.start("""
import sys, threading, time
def work():
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        pass
    print(time.monotonic_ns(), flush=True)
threading.Thread(target=work).start()
print("ready", flush=True)
sys.stdin.read()
""")
        wait_idle(process.pid, timeout=5)
        idle = time.monotonic_ns()
        self.assertLess(int(process.stdout.readline()), idle)

    def test_a_running_child_is_work_and_the_deadline_is_an_error(self):
        process = self.start("""
import subprocess, sys
child = subprocess.Popen(["sleep", "30"])
print("ready", flush=True)
sys.stdin.readline()
child.kill()
child.wait()
sys.stdin.read()
""")
        with self.assertRaisesRegex(TimeoutError, "did not end within 0.2 s"):
            wait_idle(process.pid, timeout=0.2)
        process.stdin.write(b"\n")
        process.stdin.flush()
        wait_idle(process.pid, timeout=5)

    def test_a_helper_that_ended_is_an_error(self):
        process = self.start("print('ready', flush=True)")
        process.wait(5)
        with self.assertRaisesRegex(RuntimeError, "ended"):
            wait_idle(process.pid, timeout=1)


class CommandTests(LauncherTestCase):
    def test_the_data_lies_in_the_temporary_directory_of_the_environment(self):
        class Generated(Exception):
            """Ends the run before anything is measured."""
        temporary = self.root / "chosen"
        temporary.mkdir()
        os.environ["TMPDIR"] = str(temporary)
        # tempfile looks at the environment only once in a process.
        with (mock.patch.object(tempfile, "tempdir", None),
              mock.patch.object(command, "Data", side_effect=Generated) as data,
              self.assertRaises(Generated)):
            command.measure("quick")
        self.assertEqual(data.call_args.args[0].parent, temporary)


class HelperLevelTests(LauncherTestCase):
    @needs_qalc
    def test_measures_every_query_on_small_data(self):
        repositories = tempfile.TemporaryDirectory(prefix=".bench-repositories-", dir=PROJECT)
        self.addCleanup(repositories.cleanup)
        data = Data(self.root, Path(repositories.name), Sizes(paths=20_000, applications=60, clipboard=60,
                                                               repositories=40, recent=6))
        home = data.home(self.root / "bench")
        write_executable(self.root / "slow/fd", SLOW_SCAN)
        os.environ["PATH"] = f"{self.root / 'slow'}:{os.environ['PATH']}"
        values = helper_level.HelperLevel(home).measure(starts=1, cold=1, rounds=1, repeats=2)
        data.verify_index(home)
        counts = {name: len(numbers) for (name, _), numbers in values.items()}
        self.assertEqual(counts, {
            "helper.start": 1, "helper.open": len(helper_level.QUERIES),
            **{f"helper.cold.{mode}:{text}": 1 for mode, text in helper_level.QUERIES},
            **{f"helper.warm.{mode}:{text}": 2 for mode, text in helper_level.QUERIES}})
        self.assertTrue(all(0 < number < 10_000 for numbers in values.values() for number in numbers))
        self.assertFalse((home.path / "intents.jsonl").read_text())
        self.check_scans_ended(TraceReader(home.trace).read())

    def check_scans_ended(self, lines):
        """No opening may be closed, or its queries measured again, before the scan it started has ended."""
        scans = 0
        for number, line in enumerate(lines):
            if line.get("op") == "query" and line["mode"] == "repos":
                opening = lines[:number][::-1]
                opening = opening[:next(i for i, each in enumerate(opening) if each.get("op") == "open")]
                if any(each.get("op") == "query" and each["mode"] == "repos" for each in opening):
                    continue
                scans += 1
                following = lines[number:]
                closing = next(i for i, each in enumerate(following) if each.get("op") == "close")
                self.assertIn("changed", [each.get("event") for each in following[:closing]])
        self.assertEqual(scans, 1 + sum(mode == "repos" for mode, _ in helper_level.QUERIES))


class FakeInterface:
    """A session and a home in one: writes the trace the launcher would write for the keys it gets."""

    environment = {}
    KEY_TIME, REPEAT_TIME = 5, 100  # Milliseconds from a query to its rows on screen.

    def __init__(self, trace, helper, *, pause, scan_time):
        self.trace = trace
        self.helper = helper  # A process that does nothing.
        self.pause = pause  # Whether it waits for more keys before it asks.
        self.scan_time = scan_time
        self.lock = threading.Lock()
        self.number = self.gen = 0
        self.mode = "main"
        self.scan = None
        self.typed_during_scan = False

    def write(self, ts=None, **fields):
        with self.trace.open("a") as stream:
            stream.write(json.dumps({"ts": ts or time.monotonic_ns(), **fields}) + "\n")

    def ask(self, duration, painted=True):
        place = {"session": self.number, "gen": self.gen}
        begin = time.monotonic_ns()
        self.write(begin, side="helper", op="query", mode=self.mode, **place)
        if painted:
            self.write(begin + duration * 1_000_000, side="qml", point="painted", **place)

    def change(self, count=1):
        for left in reversed(range(count)):
            self.gen += 1
            if not left or not self.pause:
                self.ask(self.KEY_TIME, painted=not left)

    def data_changed(self):
        with self.lock:
            self.scan = None
            self.write(side="helper", event="changed")
            self.gen += 1
            self.ask(self.REPEAT_TIME)

    def refresh(self):
        pass

    def processes(self):
        return [f"{self.helper} python3 -u -B -m backend.helper"]

    def run(self, command, **_options):
        with self.lock:
            if command[-1] == "toggle":
                self.number, self.gen, self.mode = self.number + 1, 0, "main"
                self.write(side="helper", op="open", session=self.number)
                self.write(side="qml", point="painted", session=self.number, gen=0)
            else:
                self.write(side="helper", op="close", session=self.number)

    def press(self, *keys):
        with self.lock:
            if keys[-1] == "Return":
                self.mode = MENUS[len(keys) - 1] if self.mode == "main" else "convert:weight"
                if self.mode == "repos":
                    self.scan = threading.Timer(self.scan_time, self.data_changed)
                    self.scan.start()
            self.change()

    def type_text(self, text):
        with self.lock:
            self.typed_during_scan |= self.scan is not None
            self.change(len(text))


class WindowLevelTests(LauncherTestCase):
    def level(self, **options):
        process = subprocess.Popen(["sleep", "60"])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        interface = FakeInterface(self.root / "trace.jsonl", process.pid, **options)
        home = mock.Mock(trace=interface.trace, environment={}, refresh=interface.refresh)
        return window_level.WindowLevel(interface, home), interface

    def test_a_key_is_paired_with_its_own_query_with_and_without_a_pause(self):
        keys = tuple(key for key in window_level.KEYS if key[0] in ("main", "convert:weight", "repos"))
        for pause in (True, False):
            with self.subTest(pause=pause), mock.patch.multiple(window_level, REST=0.05, KEYS=keys):
                level, interface = self.level(pause=pause, scan_time=0.4)
                level.measure_keys(rounds=2, repeats=3)
                self.assertFalse(interface.typed_during_scan)
                values = {name: numbers for (name, _), numbers in level.values.items()}
                self.assertEqual(set(values), {f"window.{what}.{mode}" for what in ("query", "key") for mode, *_ in keys})
                for mode, *_ in keys:
                    self.assertEqual(values[f"window.query.{mode}"], [FakeInterface.KEY_TIME] * 6)
                    self.assertGreaterEqual(min(values[f"window.key.{mode}"]), FakeInterface.KEY_TIME)

    def test_a_scan_that_ends_before_the_first_rows_are_painted(self):
        with mock.patch.object(window_level, "REST", 0.05):
            level, interface = self.level(pause=False, scan_time=0)
            interface.KEY_TIME = 0
            ask = interface.ask
            # The rows of the first question were replaced before a frame showed them.
            interface.ask = lambda duration: ask(duration, painted=duration == interface.REPEAT_TIME)
            interface.change = lambda count=1: (setattr(interface, "gen", interface.gen + count), interface.ask(0))
            level.enter("repos")
        self.assertEqual(level.generation, 2)

    def test_data_that_changes_under_a_key_is_an_error(self):
        with mock.patch.object(window_level, "REST", 0.05):
            level, interface = self.level(pause=False, scan_time=0)
            level.enter("web")

            def act():
                interface.data_changed()
                interface.type_text("r")
            with self.assertRaisesRegex(RuntimeError, "background data changed .* in web"):
                level.step("web", act)

    def test_a_missing_line_is_named_at_the_deadline(self):
        level, _ = self.level(pause=False, scan_time=0)
        with self.assertRaisesRegex(TimeoutError, "the scan did not end: no trace line .*changed"):
            level.trace.wait(0, "the scan did not end", timeout=0.05, event="changed")

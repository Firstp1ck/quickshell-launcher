from pathlib import Path
import random
import tempfile

from bench import helper_level, stats
from bench.data import Data, Sizes, generated_paths
from bench.trace import TraceReader
from tests.support import PROJECT, LauncherTestCase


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


class HelperLevelTests(LauncherTestCase):
    def test_measures_every_query_on_small_data(self):
        repositories = tempfile.TemporaryDirectory(prefix=".bench-repositories-", dir=PROJECT)
        self.addCleanup(repositories.cleanup)
        data = Data(self.root, Path(repositories.name), Sizes(paths=20_000, applications=60, clipboard=60,
                                                               repositories=40, recent=6))
        home = data.home(self.root / "bench")
        values = helper_level.HelperLevel(home).measure(starts=1, cold=1, rounds=1, repeats=2)
        data.verify_index(home)
        counts = {name: len(numbers) for (name, _), numbers in values.items()}
        self.assertEqual(counts, {
            "helper.start": 1, "helper.open": len(helper_level.QUERIES),
            **{f"helper.cold.{mode}:{text}": 1 for mode, text in helper_level.QUERIES},
            **{f"helper.warm.{mode}:{text}": 2 for mode, text in helper_level.QUERIES}})
        self.assertTrue(all(0 < number < 10_000 for numbers in values.values() for number in numbers))
        self.assertFalse((home.path / "intents.jsonl").read_text())

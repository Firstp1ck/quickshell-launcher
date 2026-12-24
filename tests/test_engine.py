from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from backend import engine
from backend.actions import RecordingActions, actions_from_environment
from backend.engine import SearchEngine, Suggestion, carry_out, decide
from tests.support import (PROJECT, STUBBORN_PROGRAM, LauncherTestCase, clipboard_database, directory_contents,
                           ecb_source, fake_fzf, file_index, needs_qalc, rate_cache, rate_source, recent_files,
                           wait_until, write_executable, write_text)


MENUS = {"files", "web", "conversions", "calculator", "clipboard", "repos", "quick-actions"}
POPULAR = ["CHF", "EUR", "USD", "GBP", "JPY", "CAD", "AUD", "CNY", "INR",
           "AED", "SAR", "TWD", "KRW", "VND", "RUB", "SGD"]


# Never reads its input, which is far larger than a pipe holds.
SLOW_PROGRAM = STUBBORN_PROGRAM.replace("signal.signal(signal.SIGTERM, signal.SIG_IGN)\n", "")
FZF = shutil.which("fzf") or "fzf"
LARGE_VALUES = [f"{number} " + "a" * 1000 for number in range(4000)]


class EngineTestCase(LauncherTestCase):
    def store_rates(self, codes=engine.CURRENCIES, **changes):
        write_text(self.cache / "exchange-rates.json", json.dumps(rate_cache(codes, **changes)))

    def rows(self, mode, text="", search=None):
        return (search or SearchEngine()).suggestions(text, mode=mode)

    def values(self, mode, text=""):
        return [row.value for row in self.rows(mode, text)]

    def only(self, mode, text):
        row, = self.rows(mode, text)
        return row


class MainMenuTests(EngineTestCase):
    applications = [("fc.desktop", "Firewall Configuration", "Ports", ""), ("z.desktop", "zebra", "", ""),
                    ("camp.desktop", "Campfire", "Chat about fire", "camp"), ("ff.desktop", "Firefox", "Browser", "firefox"),
                    ("a.desktop", "Älpler", "fire in the description only", ""), ("b.desktop", "beta", "", "")]

    def setUp(self):
        super().setUp()
        self.provide_quick_actions()
        self.search = SearchEngine(self.applications)

    def test_seven_menus_come_before_the_sorted_applications(self):
        rows = self.rows("main", "", self.search)
        self.assertEqual({row.value for row in rows[:7]}, MENUS)
        self.assertEqual([row.kind for row in rows], ["submenu"] * 7 + ["app"] * 6)
        self.assertEqual([row.title for row in rows[7:]],
                         ["beta", "Campfire", "Firefox", "Firewall Configuration", "zebra", "Älpler"])
        self.assertEqual(rows[9], Suggestion("app", "Firefox", "Browser", "ff.desktop", "Firefox", "firefox"))

    def test_typing_filters_applications_by_name_in_fzf_order(self):
        # Equal matches at a word start rank by length, a match inside a word ranks below both.
        self.assertEqual([row.title for row in self.rows("main", "fire", self.search)],
                         ["Firefox", "Firewall Configuration", "Campfire"])
        self.assertEqual(self.rows("main", "calc", self.search), [])

    def test_only_spaces_show_all_applications_without_menus(self):
        rows = self.rows("main", "  ", self.search)
        self.assertEqual([row.kind for row in rows], ["app"] * 6)

    def test_replacing_the_applications(self):
        self.search.set_applications([("new.desktop", "New", "", "")])
        self.assertEqual([row.title for row in self.rows("main", " ", self.search)], ["New"])


class MenuOrderTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.provide_quick_actions()

    def test_last_used_menu_comes_first_also_for_a_new_engine(self):
        for mode in ("web", "clipboard", "files"):
            engine.record_submenu_use(mode)
        self.assertEqual([row.value for row in self.rows("main")[:3]], ["files", "clipboard", "web"])

    def test_category_use_counts_for_its_parent(self):
        engine.record_submenu_use("web")
        engine.record_submenu_use("convert:time")
        self.assertEqual(self.rows("main")[0].value, "conversions")
        self.assertEqual(self.rows("conversions")[0].value, "convert:time")
        engine.record_submenu_use("quick:audio")
        self.assertEqual([row.value for row in self.rows("main")[:3]], ["quick-actions", "conversions", "web"])
        self.assertEqual(self.rows("quick-actions")[0].value, "quick:audio")

    def test_history_files_are_private(self):
        engine.record_submenu_use("web")
        engine.record_path_use("/etc/hosts")
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
        for name in ("submenu-usage.json", "path-history.json", "history.lock"):
            self.assertEqual((self.state / name).stat().st_mode & 0o777, 0o600, name)

    def test_damaged_history_counts_as_empty(self):
        write_text(self.state / "submenu-usage.json", "{broken")
        self.assertEqual({row.value for row in self.rows("main")}, MENUS)
        engine.record_submenu_use("web")
        self.assertEqual(self.rows("main")[0].value, "web")

    def test_history_in_the_directory_of_the_wofi_launcher_is_never_changed(self):
        write_text(self.wofi_state / "submenu-usage.json", '{"web": 5}')
        write_text(self.wofi_state / "path-history.json", '{"/etc/hosts": 7}')
        self.state.symlink_to(self.wofi_state)
        before = directory_contents(self.wofi_state)
        for record, value in ((engine.record_submenu_use, "files"), (engine.record_path_use, "/etc/passwd")):
            with self.subTest(record=record.__name__):
                with self.assertRaisesRegex(OSError, re.escape(str(self.state))):
                    record(value)
                self.assertEqual(directory_contents(self.wofi_state), before)

    def test_caches_in_the_directory_of_the_wofi_launcher_are_never_changed(self):
        file_index(self.wofi_cache, ["/old"], [self.home])
        self.cache.symlink_to(self.wofi_cache)
        before = directory_contents(self.wofi_cache)
        del os.environ["LAUNCHER_OFFLINE"]
        os.environ["LAUNCHER_RATE_URLS"] = rate_source(self.root / "rates.json", engine.CURRENCIES)
        for write in (engine.exchange_rates, engine.refresh_file_index,
                      lambda: engine.discover_repositories(threading.Event())):
            with self.assertRaisesRegex(OSError, re.escape(str(self.cache))):
                write()
            self.assertEqual(directory_contents(self.wofi_cache), before)

    def test_processes_updating_the_path_history_lose_no_entry(self):
        code = """
import sys
from backend.engine import record_path_use
sys.stdin.readline()
for number in range(40):
    record_path_use(f"/{sys.argv[1]}/{number}")
"""
        processes = [subprocess.Popen([sys.executable, "-B", "-c", code, name], cwd=PROJECT, text=True,
                                      stdin=subprocess.PIPE, stderr=subprocess.PIPE) for name in "ab"]
        for process in processes:
            process.stdin.write("go\n")
            process.stdin.flush()
        for process in processes:
            _, errors = process.communicate(timeout=20)
            self.assertEqual((process.returncode, errors), (0, ""))
        self.assertEqual(set(json.loads((self.state / "path-history.json").read_text())),
                         {f"/{name}/{number}" for name in "ab" for number in range(40)})

    def test_history_lock_has_a_deadline(self):
        lock = self.state / "history.lock"
        with engine.exclusive_lock(lock, 1), self.assertRaisesRegex(TimeoutError, "history.lock"):
            with engine.exclusive_lock(lock, 0.05):
                self.fail("two holders of one lock")


    def test_lock_that_is_a_link_is_refused_and_leads_to_nothing(self):
        existing = write_text(self.wofi_cache / "existing.lock", "theirs")
        before = directory_contents(self.wofi_cache)
        for name, take in (("history.lock", lambda: engine.record_submenu_use("files")),
                           ("files.lock", engine.refresh_file_index)):
            lock = (self.state if name == "history.lock" else self.cache) / name
            lock.parent.mkdir(parents=True)
            for target in (self.wofi_cache / "absent.lock", existing):
                with self.subTest(lock=name, target=target.name):
                    lock.symlink_to(target)
                    with self.assertRaisesRegex(OSError, re.escape(str(lock))):
                        take()
                    self.assertEqual(directory_contents(self.wofi_cache), before)
                    self.assertEqual(list(lock.parent.iterdir()), [lock])
                lock.unlink()

    def test_lock_that_is_no_regular_file_is_refused(self):
        lock = self.state / "history.lock"
        lock.parent.mkdir(parents=True)
        os.mkfifo(lock)
        descriptors = len(os.listdir("/proc/self/fd"))
        with self.assertRaisesRegex(OSError, re.escape(str(lock))):
            engine.record_submenu_use("files")
        self.assertEqual(len(os.listdir("/proc/self/fd")), descriptors)


class FileTests(EngineTestCase):
    def touch(self, name):
        return write_text(self.home / name, "")

    def test_index_covers_hidden_paths_and_leaves_out_the_excluded_ones(self):
        kept = [self.touch(name) for name in ("Documents/report.txt", ".config/tool/.hidden", "quickshell-launcher/app-frontend/x")]
        for name in (".git/HEAD", ".cache/x", "app/node_modules/x", "app/.venv/x", ".local/share/Trash/x",
                     ".local/share/quickshell-launcher/unpacked-appimage-a_x3efgh/usr/x", ".local/share/quickshell-launcher/removed-appimage-abcdefgh/x"):
            self.touch(name)
        self.assertTrue(engine.refresh_file_index())
        paths = {os.fsdecode(path).rstrip("/") for path in (self.cache / "files.index").read_bytes().split(b"\0") if path}
        self.assertEqual(paths, {str(path) for path in (
            self.home / "Documents", kept[0], self.home / ".config", self.home / ".config/tool", kept[1],
            self.home / "app", self.home / ".local", self.home / ".local/share", self.home / ".local/share/quickshell-launcher",
            self.home / "quickshell-launcher", kept[2].parent, kept[2])})

    def test_search_returns_at_most_twenty_matches(self):
        file_index(self.cache, [self.home / f"report-{number}" for number in range(30)] + ["/zebra"], [self.home])
        rows = self.rows("files", "report")
        self.assertEqual(len(rows), 20)
        self.assertEqual(len(set(rows)), 20)
        self.assertEqual({row.kind for row in rows}, {"path"})
        self.assertEqual([row.value for row in self.rows("files", "zbra")], ["/zebra"])

    def test_paths_are_checked_once_one_was_found_gone(self):
        kept = [self.touch(f"report-{number}/report") for number in range(25)]
        # Shorter, so fzf ranks all of them before the ones that are still there.
        gone = [self.home / f"report{number}" for number in range(100)]
        file_index(self.cache, [*gone, *kept], [self.home])
        self.assertFalse({row.value for row in self.rows("files", "report")} & {str(path) for path in kept})
        search = SearchEngine()
        search.check_paths = True
        found = [row.value for row in self.rows("files", "report", search)]
        self.assertEqual(len(set(found)), 20)
        self.assertLessEqual(set(found), {str(path) for path in kept})
        ranked = engine.fuzzy_matches("report", path=self.cache / "files.index", limit=1000)
        self.assertEqual(found, [path for path in ranked if Path(path).exists()][:20])
        # A path that is back is offered again.
        write_text(gone[0], "")
        self.assertIn(str(gone[0]), [row.value for row in self.rows("files", "report", search)])

    def test_an_exact_path_comes_first(self):
        folder = f"{self.home}/documents"
        # Equal for fzf, which reads spaces as separators, and as short or shorter: they would all rank before it.
        neighbours = [f"{folder}/Rare budget double-space", *(f"{folder}/Rare budget double-space{letter}"
                                                               for letter in "abcdefghijklmnopqrstuvwxyz")]
        exact = f"{folder}/Rare budget  double-space"
        file_index(self.cache, [*neighbours, exact], [self.home])
        ranked = engine.fuzzy_matches(exact, path=self.cache / "files.index")
        self.assertNotIn(exact, ranked)
        found = [row.value for row in self.rows("files", exact)]
        self.assertEqual(found, [exact, *ranked[:19]])
        # Listed once, also when the search has found it itself.
        file_index(self.cache, [neighbours[0], exact], [self.home])
        self.assertEqual([row.value for row in self.rows("files", exact)], [exact, neighbours[0]])

    def test_an_exact_path_comes_first_whatever_its_name_means_to_fzf(self):
        for name in ("a !report", "a | b", "'quoted", "end$", "back\\ slash", "line\nbreak", "space at the end ", "Ünïcode É"):
            exact = str(self.home / name)
            # The first, a middle and the last entry of the index.
            for paths in ([exact, "/zebra"], ["/zebra", exact, "/lion"], ["/zebra", exact]):
                with self.subTest(name=name, place=paths.index(exact)):
                    file_index(self.cache, paths, [self.home])
                    self.assertEqual([row.value for row in self.rows("files", exact)][:1], [exact])

    def test_an_exact_path_across_the_blocks_of_a_large_index(self):
        filler = [f"/zebra/{number:06}" + "x" * 100 for number in range(30_000)]
        exact = str(self.home / "a !report")
        for place in (0, 9_000, 9_100, 18_300, 30_000):
            with self.subTest(place=place):
                file_index(self.cache, [*filler[:place], exact, *filler[place:]], [self.home])
                self.assertEqual([row.value for row in self.rows("files", exact)], [exact])

    def test_a_typed_path_that_the_search_would_not_offer_is_not_added(self):
        listed, missing = self.touch("a !report/file"), self.touch("b !report")
        file_index(self.cache, [listed], [self.home])
        # On the disk but not in the index, a part of an entry, and more than one entry.
        for text in (str(missing), str(listed.parent), str(listed)[:-1], f"{listed} "):
            with self.subTest(text=text):
                self.assertNotIn(text, [row.value for row in self.rows("files", text)])
        search = SearchEngine()
        self.assertEqual([row.value for row in self.rows("files", str(listed), search)], [str(listed)])
        listed.unlink()
        self.assertEqual([row.value for row in self.rows("files", str(listed), search)], [str(listed)])
        search.check_paths = True
        self.assertEqual(self.rows("files", str(listed), search), [])

    def test_only_an_absolute_path_reads_the_index_a_second_time(self):
        file_index(self.cache, [self.home / "report"], [self.home])
        for text, reads in (("report", 1), ("no match", 1), ("~/report", 1), (str(self.home / "report"), 1), ("/absent", 2)):
            with self.subTest(text=text), mock.patch.object(Path, "open", autospec=True, side_effect=Path.open) as opened:
                self.rows("files", text)
                self.assertEqual([call.args[0].name for call in opened.call_args_list].count("files.index"), reads)

    def test_titles_name_files_and_directories(self):
        report = self.touch("Documents/report.pdf")
        file_index(self.cache, [report, f"{report.parent}/"], [self.home])
        rows = {row.title: row for row in self.rows("files", "Documents")}
        self.assertEqual(set(rows), {"File: report.pdf", "Directory: Documents"})
        row = rows["File: report.pdf"]
        self.assertEqual((row.detail, row.value, row.completion), (str(report),) * 3)

    def test_roots_come_from_the_own_file_then_wofi_then_home(self):
        first, second = self.root / "first", self.root / "second dir"
        first.mkdir()
        second.mkdir()
        self.assertEqual(engine.search_roots(), [str(self.home)])
        write_text(self.config / "wofi/search-roots", f"# comment\n\n{first}\n~\n")
        self.assertEqual(engine.search_roots(), [str(first), str(self.home)])
        os.environ["SECOND"] = str(second)
        write_text(self.config / "quickshell-launcher/search-roots", "$SECOND\n")
        self.assertEqual(engine.search_roots(), [str(second)])

    def test_unusable_roots_name_the_problem_and_the_file(self):
        roots = write_text(self.config / "wofi/search-roots", f"{self.root}/missing\n")
        with self.assertRaisesRegex(ValueError, f"Invalid search root: {self.root}/missing"):
            engine.search_roots()
        roots.write_text("# nothing\n")
        with self.assertRaisesRegex(ValueError, f"No directories configured in {roots}"):
            engine.search_roots()
        own = write_text(self.config / "quickshell-launcher/search-roots", "")
        with self.assertRaisesRegex(ValueError, f"No directories configured in {own}"):
            engine.search_roots()

    def test_recent_paths_merge_both_sources_newest_first(self):
        old, both, new = (self.touch(name) for name in ("old", "both ü.txt", "new"))
        stamp = int(datetime(2026, 1, 3, tzinfo=timezone.utc).timestamp() * 1e9)
        write_text(self.state / "path-history.json", json.dumps(
            {str(both): stamp - 5 * 10**15, str(new): stamp + 1, str(self.home / "deleted"): stamp + 2}))
        recent_files(self.data / "recently-used.xbel", [
            (old.as_uri(), "2026-01-01T00:00:00Z"), (both.as_uri(), "2026-01-02T00:00:00Z"),
            ((self.home / "gone").as_uri(), "2026-01-04T00:00:00Z"), ("https://example.org/", "2026-01-05T00:00:00Z")])
        self.assertEqual(engine.recent_paths(), [str(new), str(both), str(old)])

    def test_recent_files_are_read_from_the_uris_of_local_files(self):
        plain, spaced, odd = self.touch("plain"), self.touch("50% ü#?.txt"), self.home / os.fsdecode(b"caf\xe9")
        odd.touch()
        here = f"{self.home}/plain"
        cases = ((f"file://{here}", plain), (f"file://localhost{here}", plain), (f"FILE://{here}", plain),
                 (f"file://{socket.gethostname()}{here}", plain), (f"file:{here}", plain),
                 (spaced.as_uri(), spaced), (odd.as_uri(), odd),
                 (f"file://elsewhere.invalid{here}", None), (f"https://localhost{here}", None), (here, None),
                 ("file:plain", None), ("file://", None), ("file://[", None), (f"file://{here}%00", None))
        # Python 3.12 does not have the method.
        with mock.patch.object(Path, "from_uri", create=True, side_effect=AttributeError("from_uri")):
            for uri, path in cases:
                with self.subTest(uri):
                    # The last entry proves that a refused one does not end the reading.
                    recent_files(self.data / "recently-used.xbel", [
                        (uri, "2026-01-02T00:00:00Z"), (self.home.as_uri(), "2026-01-01T00:00:00Z")])
                    self.assertEqual(engine.recent_paths(), [*([str(path)] if path else []), str(self.home)])

    @unittest.skipIf(os.geteuid() == 0, "nothing is unreadable for root")
    def test_paths_in_an_unreadable_directory_are_left_out(self):
        hidden, report = self.touch("closed/report"), self.touch("report")
        for path in (hidden, report):
            engine.record_path_use(path)
        file_index(self.cache, [hidden, report], [self.home])
        hidden.parent.chmod(0)
        self.addCleanup(hidden.parent.chmod, 0o700)
        self.assertEqual(engine.recent_paths(), [str(report)])
        self.assertEqual(engine.file_results("report", existing=True), [str(report)])
        self.assertEqual(engine.path_suggestion(str(hidden)).title, "File: report")

    def test_recent_paths_stop_at_one_hundred(self):
        paths = [self.touch(f"many/{number:03}") for number in range(130)]
        recent_files(self.data / "recently-used.xbel",
                     [(path.as_uri(), f"2026-01-01T00:{index // 60:02}:{index % 60:02}Z") for index, path in enumerate(paths)])
        self.assertEqual(engine.recent_paths(), [str(path) for path in reversed(paths[30:])])

    def test_missing_index_lists_recent_paths_before_the_building_message(self):
        report = self.touch("report")
        engine.record_path_use(report)
        self.assertEqual([row.title for row in self.rows("files")], ["File: report", "Building file suggestions…"])
        self.assertEqual([row.title for row in self.rows("files", "rep")], ["Building file suggestions…"])

    def test_index_for_other_roots_counts_as_building(self):
        file_index(self.cache, [self.touch("report")], [self.home])
        self.assertEqual([row.title for row in self.rows("files", "rep")], ["File: report"])
        self.assertEqual([row.title for row in self.rows("files")], ["Type a fuzzy file or directory name"])
        write_text(self.config / "quickshell-launcher/search-roots", str(self.data))
        self.assertEqual([row.title for row in self.rows("files", "rep")], ["Building file suggestions…"])

    def test_index_is_refreshed_after_five_minutes_or_for_other_roots(self):
        self.assertTrue(engine.index_needs_refresh())
        file_index(self.cache, [], [self.home])
        self.assertFalse(engine.index_needs_refresh())
        index = self.cache / "files.index"
        os.utime(index, (time.time() - 290,) * 2)
        self.assertFalse(engine.index_needs_refresh())
        os.utime(index, (time.time() - 310,) * 2)
        self.assertTrue(engine.index_needs_refresh())
        file_index(self.cache, [], ["/elsewhere"])
        self.assertTrue(engine.index_needs_refresh())

    def test_index_that_vanishes_during_the_check_needs_a_refresh(self):
        file_index(self.cache, [], [self.home])
        is_current = engine.index_is_current

        def vanishing():
            current = is_current()
            (self.cache / "files.index").unlink()
            return current

        with mock.patch.object(engine, "index_is_current", vanishing):
            self.assertIs(engine.index_needs_refresh(), True)

    def test_index_from_the_future_needs_a_refresh(self):
        file_index(self.cache, [], [self.home])
        os.utime(self.cache / "files.index", (time.time() + 3600,) * 2)
        self.assertTrue(engine.index_needs_refresh())

    def test_second_index_build_does_not_wait_for_the_first(self):
        with engine.open_lock(self.cache / "files.lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIs(engine.refresh_file_index(), False)


class WebTests(EngineTestCase):
    def test_query_and_hint(self):
        row = self.only("web", " a & b ")
        self.assertEqual((row.kind, row.title, row.value), ("web", "Search the web: a & b", "a & b"))
        self.assertEqual((self.only("web", " ").kind, self.only("web", " ").title), ("message", "Type a web search"))


class CalculatorTests(EngineTestCase):
    @needs_qalc
    def test_results(self):
        for expression, value in (("6*10", "60"), ("2^10", "1024"), ("sqrt(81)", "9"),
                                  ("(6+4)/2", "5"), ("=6*10", "60"), (" = 6*10 ", "60"), ("50%", "0.5"),
                                  ("2*π", "6.28318530718"), ("tau", "6.28318530718"), ("e", "2.71828182846")):
            with self.subTest(expression=expression):
                row = self.only("calculator", expression)
                self.assertEqual((row.kind, row.title, row.value, row.completion),
                                 ("copy", f"= {value}", value, expression.strip()))

    @needs_qalc
    def test_sine_is_one_with_the_precision_qalc_prints(self):
        # qalc marks the approximate result with trailing zeros, as in the Wofi launcher.
        row = self.only("calculator", "sin(pi/2)")
        self.assertEqual((row.kind, row.value), ("copy", "1.00000000000"))

    @needs_qalc
    def test_all_math_functions_work_without_units(self):
        for expression, expected in (("cbrt(27)", "3"), ("abs(-7)", "7"), ("cos(pi)", "−1.00000000000"),
                                     ("ln(e)", "1"), ("log10(1000)", "3"), ("floor(3.7)", "3"),
                                     ("ceil(3.2)", "4"), ("round(3.5)", "4"), ("factorial(5)", "120")):
            with self.subTest(expression=expression):
                self.assertEqual(self.only("calculator", expression).value, expected)

    def test_incomplete_invalid_and_rejected_input_only_gives_a_message(self):
        for expression in ("6*", "sqrt(", "sqrt()", "hello", "().__class__", "pi.real", "sqrt(x=4)", "open(1)",
                           "[1]", "'a'", "1 if 1 else 2", "1<2", "1;2", "1e100", "-1e100", "9" * 101,
                           "1+" * 128 + "1", "sqrt sqrt"):
            with self.subTest(expression=expression[:20]):
                row = self.only("calculator", expression)
                self.assertEqual((row.kind, row.title, row.value), ("message", "Complete or correct the expression", ""))

    def test_more_than_256_characters_are_refused(self):
        self.assertEqual(self.only("calculator", "1" + " " * 254 + "+1").kind, "message")
        self.assertEqual(self.only("calculator", "1" + " " * 254 + "+1").detail, "Calculation is too long")

    @needs_qalc
    def test_256_characters_are_calculated(self):
        self.assertEqual(self.only("calculator", "1" + " " * 253 + "+1").value, "2")

    def test_empty_input_shows_a_hint(self):
        self.assertEqual(self.only("calculator", "").title, "Type an expression")


class ConversionTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.store_rates()

    def test_catalog_sizes(self):
        self.assertEqual([row.title for row in self.rows("conversions")],
                         ["Currency", "Weight", "Length", "Temperature", "Volume", "Time", "Area", "Speed", "Data size"])
        self.assertEqual(len(self.rows("convert:currency")), 154)

    def test_popular_currencies_come_first(self):
        rows = self.rows("convert:currency")
        self.assertEqual([row.title[:3] for row in rows[:16]], POPULAR)
        others = [row.title[:3] for row in rows[16:]]
        self.assertEqual(others, sorted(others))

    def test_search_by_name_code_and_alias(self):
        for text, title, completion in (("franc", "CHF — Swiss franc", "1 CHF to "), ("pounds", "lb — Pound", "1 lb to "),
                                        ("kg", "kg — Kilogram", "1 kg to "), ("mph", "mi/h — Miles per hour", "1 mi/h to ")):
            with self.subTest(text=text):
                rows = {row.title: row for row in self.rows("conversions", text)}
                self.assertEqual((rows[title].kind, rows[title].completion), ("source", completion))
        self.assertIn("convert:temperature", self.values("conversions", "temperature"))

    def test_source_selection_keeps_a_typed_amount(self):
        without = next(row for row in self.rows("convert:currency") if row.title == "CHF — Swiss franc")
        self.assertEqual((without.kind, without.completion), ("complete", "1 CHF to "))
        typed = next(row for row in self.rows("convert:weight", "10") if row.title == "kg — Kilogram")
        self.assertEqual(typed.completion, "10 kg to ")

    def test_amount_alone_is_carried_into_the_categories(self):
        rows = self.rows("conversions", "10")
        self.assertEqual([row.completion for row in rows[:9]], ["10 "] * 9)
        self.assertEqual({row.kind for row in rows[:9]}, {"submenu"})
        self.assertIn("10 kg to ", [row.completion for row in rows[9:]])

    def test_amount_and_source_list_every_target(self):
        for mode in ("conversions", "convert:currency"):
            rows = self.rows(mode, "10 CHF")
            self.assertEqual(len(rows), 153)
            self.assertEqual({row.kind for row in rows}, {"copy"})

    @needs_qalc
    def test_amount_and_unit_list_every_target(self):
        self.assertEqual([row.value for row in self.rows("conversions", "10 kg")][:2], ["10000 g", "10000000 mg"])
        self.assertEqual(len(self.rows("conversions", "10 kg")), 8)

    def test_currency_batch_validates_rates_once_and_rejects_damaged_rates(self):
        search = SearchEngine()
        with mock.patch.object(engine, "validate_rates", wraps=engine.validate_rates) as validated:
            rows = self.rows("conversions", "10 CHF", search)
            self.assertEqual(len(rows), 153)
            self.assertEqual(validated.call_count, 1)
        search.rates = {"date": "2999-01-01", "rates": {"EUR": "1", "CHF": "0.95", "USD": "1.1"}}
        row = self.rows("convert:currency", "10 CHF to USD", search)[0]
        self.assertEqual((row.kind, row.title), ("message", "Cannot convert to USD"))

    def test_currency_value_and_detail(self):
        row = self.only("convert:currency", "10 chf to eur")
        # 10 / 0.95 = 10.526…
        self.assertEqual((row.title, row.value, row.completion), ("EUR — Euro: 10.53 EUR", "10.53 EUR", "10 CHF to EUR"))
        self.assertEqual(row.detail, "10 CHF → EUR | Currency API 2026-01-02 | cached")
        # 10 × 1.10 / 0.95 = 11.578…
        self.assertEqual(self.only("conversions", "10 CHF to USD").value, "11.58 USD")
        self.assertEqual(self.only("convert:currency", "10 CHF to CHF").value, "10.00 CHF")

    @needs_qalc
    def test_unit_values_carry_their_unit(self):
        for text, value in (("10 km to m", "10000 m"), ("32 degF to degC", "0 °C"), ("1 GiB to MiB", "1024 MiB"),
                            ("2 h to min", "120 min"), ("1 ft to in", "12 in")):
            with self.subTest(text=text):
                self.assertEqual(self.only("conversions", text).value, value)
        self.assertRegex(self.only("conversions", "10 kg to lb").value, r"^22\.0462\d* lb$")

    def test_target_filter(self):
        self.assertEqual([row.title.split(":")[0] for row in self.rows("convert:currency", "1 CHF to jpy")], ["JPY — Japanese yen"])

    @needs_qalc
    def test_unit_spelling(self):
        self.assertEqual(self.only("convert:length", "1 km -> m").value, "1000 m")

    @needs_qalc
    def test_free_unit_pair_and_equivalent_separators(self):
        # 10 N / 4.4482216152605 N per pound-force = 2.24808943…
        values = [self.only("conversions", f"10 N {separator} lbf").value for separator in ("to", "in", "->")]
        self.assertEqual(len(set(values)), 1)
        self.assertRegex(values[0], r"^2\.248089\d* lbf$")

    @needs_qalc
    def test_incompatible_units_only_give_a_message(self):
        row = self.only("conversions", "10 N to furlong")
        self.assertEqual((row.kind, row.detail), ("message", "Unknown or incompatible conversion units"))

    def test_misspelled_currency_offers_corrections(self):
        message, *corrections = self.rows("conversions", "10 CHR to EUR")
        self.assertEqual((message.kind, message.title), ("message", "Unknown currency code: CHR"))
        self.assertEqual((corrections[0].kind, corrections[0].completion), ("complete", "10 CHF to EUR"))
        self.assertLessEqual(len(corrections), 3)


class RateTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        del os.environ["LAUNCHER_OFFLINE"]
        os.environ["LAUNCHER_RATE_URLS"] = (self.root / "absent.json").as_uri()
        os.environ["LAUNCHER_ECB_URL"] = (self.root / "absent.xml").as_uri()

    def test_missing_rate_offers_a_fetch_row_and_typing_downloads_nothing(self):
        with mock.patch.object(engine, "urlopen", side_effect=AssertionError("network used while typing")):
            for mode in ("convert:currency", "conversions"):
                row = self.only(mode, "10 CHF to EUR")
                self.assertEqual((row.kind, row.completion, row.value), ("refresh", "10 CHF to EUR", ""))
            self.store_rates({"EUR", "CHF"})
            kinds = Counter(row.kind for row in self.rows("conversions", "10 CHF"))
            self.assertEqual(kinds, {"copy": 1, "refresh": 152})

    def test_fetched_rates_update_the_same_engine(self):
        search = SearchEngine()
        self.assertEqual(self.rows("conversions", "10 CHF to EUR", search)[0].kind, "refresh")
        os.environ["LAUNCHER_RATE_URLS"] += " " + rate_source(self.root / "rates.json", engine.CURRENCIES)
        search.refresh_rates(force=True)
        row, = self.rows("conversions", "10 CHF to EUR", search)
        self.assertEqual((row.value, row.detail), ("10.53 EUR", "10 CHF → EUR | Currency API 2026-01-02"))
        self.assertEqual(self.only("conversions", "10 CHF to EUR").value, "10.53 EUR")

    def test_a_cache_without_francs_converts_the_other_currencies(self):
        for missing, query, value in (("CHF", "10 GBP to EUR", "12.50 EUR"), ("USD", "10 CHF to EUR", "10.53 EUR")):
            with self.subTest(missing=missing):
                self.store_rates(engine.CURRENCIES - {missing})
                search = SearchEngine()
                search.refresh_rates()
                for mode in ("conversions", "convert:currency"):
                    row, = self.rows(mode, query, search)
                    self.assertEqual((row.kind, row.value), ("copy", value))
                    self.assertTrue(row.detail.endswith(" | offline cache"), row.detail)
                    row, = self.rows(mode, f"10 GBP to {missing}", search)
                    self.assertEqual((row.kind, row.completion), ("refresh", f"10 GBP to {missing}"))

    def test_a_download_without_francs_does_not_replace_a_good_cache(self):
        self.store_rates(fetched_at=0)
        before = (self.cache / "exchange-rates.json").read_bytes()
        cut_short = rate_source(self.root / "short.json", engine.CURRENCIES - {"CHF"})
        os.environ["LAUNCHER_RATE_URLS"] = cut_short
        self.assertEqual(engine.exchange_rates(force=True)[1], "offline cache")
        self.assertEqual((self.cache / "exchange-rates.json").read_bytes(), before)
        os.environ["LAUNCHER_RATE_URLS"] += " " + rate_source(self.root / "whole.json", engine.CURRENCIES)
        self.assertIn("CHF", engine.exchange_rates(force=True)[0]["rates"])

    def test_the_fallback_without_francs_is_refused(self):
        source = ecb_source(self.root / "ecb.xml")
        path = self.root / "ecb.xml"
        path.write_text(path.read_text().replace('<Cube currency="CHF" rate="0.9"/>', ""))
        os.environ["LAUNCHER_ECB_URL"] = source
        with self.assertRaisesRegex(ValueError, "Exchange rates unavailable"):
            engine.exchange_rates()
        self.assertFalse((self.cache / "exchange-rates.json").exists())

    def test_a_damaged_cache_is_not_used(self):
        rates = rate_cache(engine.CURRENCIES)["rates"]
        for changes in ({"date": "2999-01-01"}, {"rates": {**rates, "EUR": "2"}}, {"rates": {"CHF": "0.95"}},
                        {"rates": {**rates, "USD": "0"}}, {"rates": {**rates, "usd": "1"}}, {"rates": []}):
            with self.subTest(**{key: str(value)[:20] for key, value in changes.items()}):
                self.store_rates(**changes)
                self.assertIsNone(engine.read_rate_cache())

    def test_ecb_is_the_fallback_without_a_cache(self):
        os.environ["LAUNCHER_ECB_URL"] = ecb_source(self.root / "ecb.xml")
        data, status = engine.exchange_rates()
        self.assertEqual((data["source"], data["date"], status), ("ECB", "2026-01-05", ""))
        self.assertEqual(data["rates"], {"EUR": "1", "USD": "1.2", "CHF": "0.9"})

    def test_offline_wins_over_the_replaced_sources(self):
        os.environ["LAUNCHER_RATE_URLS"] = rate_source(self.root / "rates.json", engine.CURRENCIES)
        os.environ["LAUNCHER_ECB_URL"] = ecb_source(self.root / "ecb.xml")
        os.environ["LAUNCHER_OFFLINE"] = "1"
        with mock.patch.object(engine, "urlopen", side_effect=AssertionError("download while offline")), \
                self.assertRaisesRegex(ValueError, "Exchange rates unavailable"):
            engine.exchange_rates()

    def test_offline_keeps_converting_with_the_labelled_cache(self):
        self.store_rates(fetched_at=0)
        search = SearchEngine()
        search.refresh_rates()
        self.assertEqual(search.rate_status, "offline cache")
        row, = self.rows("conversions", "10 CHF to EUR", search)
        self.assertEqual((row.value, row.detail),
                         ("10.53 EUR", "10 CHF → EUR | Currency API 2026-01-02 | offline cache"))

    def test_download_only_when_old_incomplete_or_forced(self):
        os.environ["LAUNCHER_RATE_URLS"] = rate_source(self.root / "rates.json", engine.CURRENCIES)
        for codes, age, force, status in ((engine.CURRENCIES, 3500, False, "cached"), (engine.CURRENCIES, 3700, False, ""),
                                          ({"EUR", "CHF"}, 0, False, ""), (engine.CURRENCIES, 0, True, "")):
            with self.subTest(age=age, force=force, count=len(codes)):
                self.store_rates(codes, fetched_at=time.time() - age)
                self.assertEqual(engine.exchange_rates(force=force)[1], status)

    def test_unusable_download_time_counts_as_old(self):
        for value in ({}, [], None, "yesterday", True, float("nan"), float("inf"), 10 ** 400):
            with self.subTest(fetched_at=str(value)[:20]):
                self.store_rates(fetched_at=value)
                self.assertEqual(engine.exchange_rates()[1], "offline cache")
        os.environ["LAUNCHER_RATE_URLS"] = rate_source(self.root / "rates.json", engine.CURRENCIES)
        self.assertEqual(engine.exchange_rates()[1], "")
        self.assertEqual(engine.exchange_rates()[1], "cached")

    def test_default_sources_and_scan_root(self):
        for name in ("LAUNCHER_RATE_URLS", "LAUNCHER_ECB_URL", "LAUNCHER_REPO_ROOT"):
            del os.environ[name]
        sources = engine.data_sources()
        self.assertEqual((sources.rate_urls, sources.ecb_url, sources.repo_root, sources.offline),
                         (engine.RATE_URLS, engine.ECB_URL, "/", False))


class ClipboardTests(EngineTestCase):
    def database(self, *contents, **options):
        return clipboard_database(self.home / ".clipboard.sqlite", contents, **options)

    def test_newest_first_with_duplicates_merged_and_binary_data_skipped(self):
        self.database("first", "second", b"\x89PNG\xff\xfe", "", "first", " \n\t ")
        rows = self.rows("clipboard")
        self.assertEqual([row.title for row in rows], ["Whitespace", "first", "second"])
        self.assertEqual([engine.clipboard_text(row.value) for row in rows], [" \n\t ", "first", "second"])
        self.assertEqual([row.title for row in self.rows("clipboard", "scnd")], ["second"])
        self.assertEqual([row.title for row in self.rows("clipboard", "zzz")], ["No matching clipboard entries"])

    def test_preview_is_one_line_of_at_most_180_characters(self):
        self.database("a\n  b\tc " + "x" * 300 + " needle")
        row, = self.rows("clipboard")
        self.assertEqual(row.title, "a b c " + "x" * 174)
        found = self.only("clipboard", "needle")
        self.assertEqual(found, row)

    def test_text_is_returned_byte_for_byte(self):
        text = "  line one\r\nline two ü\0\n\n"
        self.database(text)
        self.assertEqual(engine.clipboard_text(self.only("clipboard", "").value), text)

    def test_missing_database(self):
        self.assertEqual(self.only("clipboard", "").title, "Clipboard history unavailable")

    def test_only_the_listed_text_is_returned(self):
        path = self.database("other", "meeting at ten")
        value = self.rows("clipboard")[0].value
        tracker = sqlite3.connect(path)
        self.addCleanup(tracker.close)
        # The last ones look the same in the list.
        for contents in ("meeting at two", b"\xff", None, "", "meeting at ten ", "meeting  at ten"):
            with self.subTest(contents=contents):
                tracker.execute("UPDATE c SET contents = ? WHERE id = 2", (contents,))
                tracker.commit()
                with self.assertRaisesRegex(ValueError, "^This clipboard entry has changed; search again$"):
                    engine.clipboard_text(value)
        tracker.execute("UPDATE c SET contents = 'meeting at ten' WHERE id = 2")
        tracker.commit()
        self.assertEqual(engine.clipboard_text(value), "meeting at ten")
        tracker.execute("DELETE FROM c WHERE id = 2")
        tracker.commit()
        with self.assertRaisesRegex(ValueError, "^This clipboard entry has expired; search again$"):
            engine.clipboard_text(value)

    def test_the_value_of_a_row_cannot_be_reproduced_by_another_process(self):
        self.database("meeting at ten")
        code = "from backend import engine; print(engine.SearchEngine().suggestions('', mode='clipboard')[0].value)"
        other = subprocess.run([sys.executable, "-B", "-c", code], cwd=PROJECT, capture_output=True, text=True,
                               timeout=30, check=True).stdout.strip()
        value = self.only("clipboard", "").value
        self.assertNotEqual(value, other)
        self.assertNotIn("meeting", value)

    def test_database_is_read_only_unchanged_and_never_stale(self):
        path = self.database("one", wal=True)
        tracker = sqlite3.connect(path)
        self.addCleanup(tracker.close)

        def fingerprint():
            return hashlib.sha256(path.read_bytes()).digest(), path.stat().st_mtime_ns
        before = fingerprint()
        connect = sqlite3.connect
        with mock.patch.object(engine.sqlite3, "connect", side_effect=connect) as opened:
            row = self.only("clipboard", "")
            self.assertEqual(engine.clipboard_text(row.value), "one")
        self.assertEqual([call.args[0] for call in opened.call_args_list], [f"{path.as_uri()}?mode=ro"] * 2)
        self.assertEqual(fingerprint(), before)
        connection = engine.clipboard_connection()
        with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
            connection.execute("DELETE FROM c")
        connection.close()
        tracker.execute("INSERT INTO c (contents) VALUES ('two')")
        tracker.commit()
        self.assertEqual([row.title for row in self.rows("clipboard")], ["two", "one"])

    def test_cached_clipboard_sees_insert_update_delete_and_replace_within_one_engine(self):
        for wal in (False, True):
            with self.subTest(wal=wal):
                path = self.home / ".clipboard.sqlite"
                for suffix in ("", "-wal", "-shm"):
                    Path(f"{path}{suffix}").unlink(missing_ok=True)
                self.database("first", "meeting at ten", wal=wal)
                search = SearchEngine()
                self.assertEqual([row.title for row in self.rows("clipboard", "", search)], ["meeting at ten", "first"])
                self.assertEqual([row.title for row in self.rows("clipboard", "meeting", search)], ["meeting at ten"])
                tracker = sqlite3.connect(path)
                self.addCleanup(tracker.close)
                # Same-length in-place update
                tracker.execute("UPDATE c SET contents = 'meeting at two' WHERE id = 2")
                tracker.commit()
                self.assertEqual([row.title for row in self.rows("clipboard", "two", search)], ["meeting at two"])
                self.assertEqual([row.title for row in self.rows("clipboard", "ten", search)], ["No matching clipboard entries"])
                # Insert
                tracker.execute("INSERT INTO c (contents) VALUES ('third note')")
                tracker.commit()
                self.assertEqual([row.title for row in self.rows("clipboard", "", search)][0], "third note")
                # Delete
                tracker.execute("DELETE FROM c WHERE id = 3")
                tracker.commit()
                self.assertEqual([row.title for row in self.rows("clipboard", "", search)], ["meeting at two", "first"])
                tracker.close()
                # File replacement
                path.unlink()
                for suffix in ("-wal", "-shm"):
                    Path(f"{path}{suffix}").unlink(missing_ok=True)
                self.database("fresh", wal=wal)
                self.assertEqual([row.title for row in self.rows("clipboard", "", search)], ["fresh"])
                # Deletion
                path.unlink()
                self.assertEqual(self.rows("clipboard", "", search)[0].title, "Clipboard history unavailable")

    def test_a_query_that_the_close_overtook_leaves_no_clipboard_text_behind(self):
        self.database("first", "meeting at ten")
        search = SearchEngine()
        cancelled = threading.Event()
        load = engine._load_clipboard_entries

        def closed_meanwhile():
            entries = load()
            # The helper cancels the queries of a session before it clears what the session held.
            cancelled.set()
            search.clear_session()
            return entries

        with mock.patch.object(engine, "_load_clipboard_entries", closed_meanwhile):
            search.suggestions("meeting", cancelled, "clipboard")
        self.assertIsNone(search._clipboard_cache)

    def test_the_clipboard_cache_ends_with_the_session(self):
        self.database("first", "meeting at ten")
        search = SearchEngine()
        self.rows("clipboard", "meeting", search)
        self.assertIsNotNone(search._clipboard_cache)
        search.clear_session()
        self.assertIsNone(search._clipboard_cache)

    def test_a_locked_database_gives_the_cached_list_and_no_stale_one(self):
        path = self.database("first", "meeting at ten")
        search = SearchEngine()
        self.assertEqual([row.title for row in self.rows("clipboard", "", search)], ["meeting at ten", "first"])
        tracker = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(tracker.close)
        # Nothing is written yet, so the list in memory is still the content of the database.
        tracker.execute("BEGIN EXCLUSIVE")
        self.assertEqual([row.title for row in self.rows("clipboard", "", search)], ["meeting at ten", "first"])
        tracker.execute("INSERT INTO c (contents) VALUES ('third note')")
        tracker.execute("COMMIT")
        self.assertEqual([row.title for row in self.rows("clipboard", "", search)][0], "third note")


class RepositoryTests(EngineTestCase):
    def store(self, *paths):
        write_text(self.cache / "repositories.json", json.dumps({"paths": [str(path) for path in paths]}))

    def scan_root(self):
        # The excluded names (tmp, run, dev) apply to every part of a path, so a usual
        # temporary directory can never hold a repository that the scan reports.
        directory = tempfile.TemporaryDirectory(prefix=".repository-test-", dir=PROJECT)
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        if not engine.repository_path_allowed(str(root)):
            self.skipTest(f"the checkout is below a directory that the repository scan excludes: {root}")
        return root

    def test_cached_repositories_and_labels(self):
        os.environ["HOME"] = "/home/someone"
        self.store("/srv/GitHub/team/alpha", "/home/someone/code/beta", "/opt/gamma", "/x/.cache/hidden", "relative")
        rows = self.rows("repos")
        self.assertEqual([(row.title, row.detail) for row in rows],
                         [("team/alpha", "/srv/GitHub/team/alpha"), ("code/beta", "/home/someone/code/beta"),
                          ("/opt/gamma", "/opt/gamma")])
        self.assertEqual([row.title for row in self.rows("repos", "beta")], ["code/beta"])
        self.assertEqual([row.title for row in self.rows("repos", "zzz")], ["No matching repositories"])

    def test_cached_path_with_a_nul_is_dropped(self):
        self.store("/opt/gam\0ma", "/opt/gamma")
        self.assertEqual(self.values("repos"), ["/opt/gamma"])
        self.assertEqual(self.values("repos", "gam"), ["/opt/gamma"])

    def test_messages_during_and_after_a_scan(self):
        self.store("/opt/gamma")
        search = SearchEngine()
        search.repos_loading = True
        self.assertEqual([row.title for row in self.rows("repos", "", search)], ["/opt/gamma", "Scanning repositories…"])
        search.repos_loading, search.repo_error = False, "Repository scan failed"
        self.assertEqual(self.rows("repos", "", search)[-1].detail, "Repository scan failed")

    def test_scan_honours_depth_exclusions_and_worktrees(self):
        root = self.scan_root()
        for name in ("one/.git/HEAD", "a/b/two/.git/HEAD", ".cache/no/.git/HEAD", "x/.cargo/no/.git/HEAD"):
            write_text(root / name, "")
        write_text(root / "tree/.git", "gitdir: /elsewhere")
        os.environ["LAUNCHER_REPO_ROOT"] = str(root)
        self.assertEqual(engine.discover_repositories(threading.Event()),
                         [str(root / "a/b/two"), str(root / "one"), str(root / "tree")])
        os.environ["REPOS_WOFI_MAX_DEPTH"] = "2"
        shallow = [str(root / "one"), str(root / "tree")]
        self.assertEqual(engine.discover_repositories(threading.Event(), root=root), shallow)
        self.assertEqual(engine.cached_repositories(), shallow)

    def test_cancelled_scan_keeps_the_cache(self):
        self.store("/opt/gamma")
        cancelled = threading.Event()
        cancelled.set()
        self.assertIsNone(engine.discover_repositories(cancelled))
        self.assertEqual(engine.cached_repositories(), ["/opt/gamma"])


class QuickActionTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.provide_quick_actions()

    def test_empty_menu_shows_only_the_four_categories(self):
        self.assertEqual([(row.kind, row.title) for row in self.rows("quick-actions")],
                         [("submenu", title) for title in ("Screenshots", "Desktop", "Audio", "Session & power")])

    def test_categories_hold_fourteen_actions(self):
        actions = {category: self.values(f"quick:{category}") for category in ("screenshots", "desktop", "audio", "session")}
        self.assertEqual(actions, {
            "screenshots": ["screenshot-region", "screenshot-window", "screenshot-output"],
            "desktop": ["color-picker", "notifications", "waybar"],
            "audio": ["mute-output", "mute-microphone"],
            "session": ["lock", "suspend", "hibernate", "logout", "reboot", "shutdown"]})
        self.assertEqual(sum(map(len, actions.values())), 14)

    def test_parent_searches_categories_and_all_actions(self):
        rows = self.rows("quick-actions", "audio")
        self.assertEqual({row.value for row in rows}, {"quick:audio", "mute-output", "mute-microphone"})
        self.assertIn("reboot", self.values("quick-actions", "restart"))
        self.assertIn("shutdown", self.values("quick-actions", "power"))
        self.assertEqual(self.values("quick:audio", "micro"), ["mute-microphone"])


class QuickActionProgramTests(EngineTestCase):
    """What is offered depends on the programs that are there."""
    programs = {
        "hypr/scripts/screenshot.py": {"screenshot-region", "screenshot-window", "screenshot-output"},
        "hypr/scripts/toggle_waybar.sh": {"waybar"},
        "waybar/scripts/power_action.sh": {"lock", "suspend", "hibernate", "logout", "reboot", "shutdown"},
        "hyprpicker": {"color-picker"},
        "swaync-client": {"notifications"},
        "wpctl": {"mute-output", "mute-microphone"},
    }

    def setUp(self):
        super().setUp()
        self.directory = self.provide_quick_actions()
        os.environ["PATH"] = str(self.directory)

    def path(self, program):
        return (self.config if "/" in program else self.directory) / program

    def offered(self):
        """Return {category: actions} as the menus show them."""
        return {row.value: self.values(row.value) for row in self.rows("quick-actions")}

    def check_offered(self, missing):
        actions = {action for actions in self.offered().values() for action in actions}
        self.assertEqual(actions, set(engine.QUICK_ACTIONS) - missing)

    def test_everything_is_offered_if_all_programs_are_there(self):
        self.check_offered(set())
        self.assertEqual(set(self.offered()), {"quick:screenshots", "quick:desktop", "quick:audio", "quick:session"})
        self.assertIn("quick-actions", self.values("main"))

    def test_entries_of_one_missing_program_are_not_offered(self):
        emptied = {"hypr/scripts/screenshot.py": "quick:screenshots", "wpctl": "quick:audio",
                   "waybar/scripts/power_action.sh": "quick:session"}
        for program, actions in self.programs.items():
            with self.subTest(program):
                script = self.path(program).read_text()
                self.path(program).unlink()
                self.check_offered(actions)
                self.assertEqual({"quick:screenshots", "quick:desktop", "quick:audio", "quick:session"} - set(self.offered()),
                                 {emptied[program]} if program in emptied else set())
                self.assertIn("quick-actions", self.values("main"))
                write_executable(self.path(program), script)

    def test_a_file_that_is_not_executable_does_not_count(self):
        for program, actions in self.programs.items():
            with self.subTest(program):
                self.path(program).chmod(0o644)
                self.check_offered(actions)
                self.path(program).chmod(0o755)

    def test_search_leaves_out_what_is_missing(self):
        os.environ["PATH"] += f":{os.path.dirname(FZF)}"
        self.path("waybar/scripts/power_action.sh").unlink()
        for text in ("restart", "power"):
            self.assertNotIn("quick:session", self.values("quick-actions", text))
            self.assertEqual(self.programs["waybar/scripts/power_action.sh"] & set(self.values("quick-actions", text)), set())
        self.assertEqual(self.values("quick:session", "restart"), [])
        self.path("hypr/scripts/toggle_waybar.sh").unlink()
        self.assertNotIn("waybar", self.values("quick:desktop", "waybar"))

    def test_no_menu_is_left_if_all_programs_are_missing(self):
        for program in self.programs:
            self.path(program).unlink()
        self.assertEqual(self.offered(), {})
        self.assertEqual(self.values("quick:audio"), [])
        self.assertEqual({row.value for row in self.rows("main")}, MENUS - {"quick-actions"})


class DecisionTests(EngineTestCase):
    def summary(self, row, key, mode):
        decision = decide(row, key, mode)
        return decision.effect, decision.mode, decision.text

    def test_menus_and_sources_open_with_both_keys(self):
        cases = (
            (Suggestion("submenu", "Files", value="files"), "main", "", "Files and directories: type a fuzzy name…", "← Back"),
            (Suggestion("submenu", "Weight", value="convert:weight", completion="10 "), "conversions", "10 ",
             "Weight: select a source, or type an amount and unit…", "← Conversions"),
            (Suggestion("source", "CHF", value="convert:currency", completion="1 CHF to "), "conversions", "1 CHF to ",
             "Currency: select a source, or type an amount and unit…", "← Conversions"),
            (Suggestion("submenu", "Audio", value="quick:audio"), "quick-actions", "", "Audio: search actions…",
             "← Quick Actions"))
        for row, mode, text, placeholder, back in cases:
            for key in ("enter", "tab"):
                with self.subTest(row=row.title, key=key):
                    decision = decide(row, key, mode)
                    self.assertEqual((decision.effect, decision.mode, decision.text, decision.placeholder, decision.back,
                                      decision.record_use), ("mode", row.value, text, placeholder, back, True))

    def test_placeholders_of_the_seven_menus(self):
        self.assertEqual({mode: decide(Suggestion("submenu", "", value=mode), "enter", "main").placeholder for mode in MENUS}, {
            "files": "Files and directories: type a fuzzy name…", "web": "Search the web…",
            "conversions": "Search all conversions, or choose a category…", "calculator": "Calculate: 6*10 · sqrt(81)…",
            "clipboard": "Search clipboard history…", "repos": "Search repositories…",
            "quick-actions": "Search all quick actions, or choose a type…"})

    def test_completions_with_both_keys(self):
        for kind, fetch in (("refresh", True), ("complete", False)):
            for key in ("enter", "tab"):
                decision = decide(Suggestion(kind, "", completion="10 CHF to EUR"), key, "conversions")
                self.assertEqual((decision.effect, decision.text, decision.refresh_rates), ("text", "10 CHF to EUR", fetch))

    def test_action_rows(self):
        for kind in ("copy", "clipboard", "app", "path", "web", "repo", "action"):
            with self.subTest(kind=kind):
                row = Suggestion(kind, "title", value="value", completion="completion")
                decision = decide(row, "enter", "main")
                self.assertEqual((decision.effect, decision.suggestion, decision.after_close), ("close", row, kind == "action"))
                self.assertEqual(self.summary(row, "tab", "main"), ("text", "", "completion"))
                self.assertEqual(self.summary(Suggestion(kind, "title", value="value"), "tab", "main"), ("none", "", ""))

    def test_message_rows_do_nothing(self):
        for key in ("enter", "tab"):
            self.assertEqual(self.summary(Suggestion("message", "x", completion="y"), key, "main"), ("none", "", ""))

    def test_deciding_has_no_side_effect_and_unknown_keys_are_refused(self):
        decide(Suggestion("submenu", "", value="web"), "enter", "main")
        self.assertFalse(self.state.exists())
        with self.assertRaisesRegex(ValueError, "Unknown key"):
            decide(Suggestion("submenu", "", value="web"), "space", "main")

    def test_use_counts_only_when_another_menu_than_main_opens(self):
        for target, mode, counts in (("web", "main", True), ("web", "web", False), ("main", "web", False)):
            self.assertEqual(decide(Suggestion("submenu", "", value=target), "enter", mode).record_use, counts)
        carry_out(decide(Suggestion("submenu", "", value="quick:audio"), "enter", "quick-actions"), None)
        self.assertEqual(set(engine.submenu_usage()), {"quick:audio", "quick-actions"})


class CarryOutTests(EngineTestCase):
    def activate(self, row, mode="main"):
        return carry_out(decide(row, "enter", mode), actions_from_environment())

    def test_actions_reach_the_adapter(self):
        clipboard_database(self.home / ".clipboard.sqlite", ["canary\nsecond line"])
        clip = self.only("clipboard", "")
        self.fake_programs("kitty", "nvim")
        repository = self.root / "repos/project"
        write_text(repository / ".git", "gitdir: /x")
        report = write_text(self.home / "report", "")
        cases = ((Suggestion("copy", "", value="60"), "copy"), (clip, "copy"),
                 (Suggestion("app", "", value="x.desktop"), "start-application"),
                 (Suggestion("path", "", value=str(report)), "open-path"),
                 (Suggestion("path", "", value=str(self.home)), "open-path"),
                 (Suggestion("web", "", value="q"), "web-search"),
                 (Suggestion("repo", "", value=str(repository)), "open-repository"))
        for row, _ in cases:
            self.assertEqual(self.activate(row).effect, "close")
        intents = self.intents()
        self.assertEqual([intent["action"] for intent in intents], [action for _, action in cases])
        self.assertEqual(intents[1]["sha256"], hashlib.sha256(b"canary\nsecond line").hexdigest())
        self.assertEqual([intent["argv"] for intent in intents[3:5]],
                         [["xdg-open", str(report)], ["xdg-open", str(self.home)]])
        self.assertEqual(intents[6]["argv"], ["kitty", "-e", "nvim", "."])
        self.assertEqual(intents[6]["path"], str(repository))
        self.assertNotIn("canary", self.intents_file.read_text())
        self.assertEqual(engine.recent_paths(), [str(repository), str(self.home), str(report)])

    def test_quick_action_is_carried_out_after_the_close(self):
        decision = decide(Suggestion("action", "", value="lock"), "enter", "quick:session")
        self.assertTrue(decision.after_close)
        self.assertEqual(self.intents(), [])
        self.assertEqual(carry_out(decision, actions_from_environment()).effect, "close")
        intents = wait_until(lambda: self.intents() if len(self.intents()) == 2 else None)
        self.assertEqual(intents[1]["argv"], [str(self.config / "waybar/scripts/power_action.sh"), "lock"])

    def test_vanished_targets_give_an_error_and_record_nothing(self):
        clipboard = clipboard_database(self.home / ".clipboard.sqlite", ["one"])
        clip = self.only("clipboard", "")
        clipboard.unlink()
        clipboard_database(clipboard, [])
        plain = self.root / "repos/plain"
        plain.mkdir()
        for row, message in (
                (Suggestion("path", "", value=str(self.home / "gone")), "This path no longer exists and is no longer suggested"),
                (Suggestion("repo", "", value=str(self.home / "gone")), "This repository no longer exists; reopen to refresh"),
                (Suggestion("repo", "", value=str(plain)), "This repository no longer exists; reopen to refresh"),
                (clip, "This clipboard entry has expired; search again")):
            with self.subTest(message=message):
                decision = self.activate(row)
                self.assertEqual((decision.effect, decision.message), ("error", message))
        self.assertEqual(self.intents(), [])
        self.assertFalse((self.state / "path-history.json").exists())

    def test_program_that_cannot_start_gives_an_error_and_records_no_use(self):
        with mock.patch.object(RecordingActions, "open_path", side_effect=FileNotFoundError("xdg-open is missing")):
            decision = self.activate(Suggestion("path", "", value=str(self.home)))
        self.assertEqual((decision.effect, decision.message), ("error", "xdg-open is missing"))
        self.assertEqual(engine.recent_paths(), [])

    def test_unwritable_history_does_not_undo_the_action(self):
        write_text(self.root / "state", "a file where the directory belongs")
        with mock.patch("sys.stderr"):
            self.assertEqual(self.activate(Suggestion("path", "", value=str(self.home))).effect, "close")
            self.assertEqual(self.activate(Suggestion("submenu", "", value="web")).effect, "mode")
        self.assertEqual(len(self.intents()), 1)


class FzfVersionTests(EngineTestCase):
    NEEDED = "Fuzzy suggestions require fzf 0.68.0 or newer; "
    # Answers like an older fzf: whole lines, whatever --accept-nth says. Counts how often its version was asked.
    PROGRAM = f"""#!{sys.executable} -B
import os, sys
if sys.argv[1:] == ['--version']:
    with open(os.environ['FAKE_CAPTURE'] + '/versions', 'a') as log:
        log.write('asked\\n')
    sys.exit(print('VERSION'))
sys.stdout.write(sys.stdin.read())
"""

    def install(self, version):
        return self.fake_programs("fzf", script=self.PROGRAM.replace("VERSION", version)) / "fzf"

    def asked(self):
        return len((self.capture / "versions").read_text().splitlines())

    def assert_refused(self, message, count=1):
        for _ in range(count):
            with self.assertRaises(ValueError) as refusal:
                self.search.suggestions("beta", mode="main")
            self.assertEqual(str(refusal.exception), message)

    def setUp(self):
        super().setUp()
        self.search = SearchEngine([("b.desktop", "beta", "", "")])

    def test_an_older_version_is_named_instead_of_finding_nothing(self):
        for version, found in (("0.67.0 (abc)", "0.67.0"), ("0.60 (debian)", "0.60"), ("0.9.9", "0.9.9")):
            with self.subTest(version):
                self.install(version)
                self.assert_refused(f"{self.NEEDED}found {found}")

    def test_a_version_that_cannot_be_read_is_an_error(self):
        program = self.install("unknown")
        message = f"{self.NEEDED}the version of {program} could not be read"
        self.assert_refused(message)
        program.write_text("#!/nonexistent\n")
        self.assert_refused(message)
        self.fake_programs("fzf", script=SLOW_PROGRAM)
        started = time.monotonic()
        self.assert_refused(message)
        self.assertLess(time.monotonic() - started, 3.5)

    def test_accepted_versions(self):
        for version in ("0.68.0 (abc)", "0.100.0", "1.0.0"):
            with self.subTest(version):
                self.install(version)
                self.assertTrue(engine.fzf_is_usable())

    def test_the_version_is_asked_once_and_again_after_an_update(self):
        self.install("0.67.0")
        self.assert_refused(f"{self.NEEDED}found 0.67.0", count=3)
        self.assertEqual(self.asked(), 1)
        self.install("0.68.0-updated")
        for _ in range(3):
            self.assertEqual(engine.fuzzy_matches("beta", values=["beta"]), ["beta"])
        self.assertEqual(self.asked(), 2)

    def test_cancelling_ends_the_question(self):
        self.fake_programs("fzf", script=SLOW_PROGRAM)
        cancelled = threading.Event()
        threading.Timer(0.2, cancelled.set).start()
        started = time.monotonic()
        self.assertEqual(engine.fuzzy_matches("beta", values=["beta"], cancelled=cancelled), [])
        self.assertLess(time.monotonic() - started, 1.5)


class ChildProcessTests(EngineTestCase):
    """Programs that ignore SIGTERM are still ended, reaped and stripped of their pipes."""

    @contextmanager
    def cancelled_once_running(self, limit=2):
        descriptors = len(os.listdir("/proc/self/fd"))
        cancelled = threading.Event()
        pid_file = self.capture / "pid"
        started = []
        cancelled_at = []

        def cancel():
            wait_until(pid_file.exists)
            started.append(int(pid_file.read_text()))
            cancelled_at.append(time.monotonic())
            cancelled.set()

        canceller = threading.Thread(target=cancel)
        canceller.start()
        yield cancelled
        returned = time.monotonic()
        canceller.join()
        # The child ignores SIGTERM, so stopping it takes the full second of grace. A search
        # that only ends at its own deadline returns three to four seconds after its start.
        self.assertGreater(returned, cancelled_at[0], "the call ended before it was cancelled")
        self.assertLess(returned - cancelled_at[0], limit)
        self.assertFalse(Path(f"/proc/{started[0]}").exists(), "the child still exists, at least as a zombie")
        self.assertEqual(len(os.listdir("/proc/self/fd")), descriptors)

    def test_cancelled_search(self):
        self.fake_programs("fzf", script=fake_fzf(STUBBORN_PROGRAM))
        file_index(self.cache, ["/a"], [self.home])
        with self.cancelled_once_running() as cancelled:
            self.assertEqual(engine.fuzzy_matches("a", path=self.cache / "files.index", cancelled=cancelled), [])

    def test_cancelled_search_while_the_input_is_written(self):
        self.fake_programs("fzf", script=fake_fzf(SLOW_PROGRAM))
        with self.cancelled_once_running(limit=1) as cancelled:
            self.assertEqual(engine.fuzzy_matches("a", values=LARGE_VALUES, cancelled=cancelled), [])

    def test_deadline_covers_the_input_of_a_search(self):
        self.fake_programs("fzf", script=fake_fzf(SLOW_PROGRAM))
        started = time.monotonic()
        self.assertEqual(engine.fuzzy_matches("a", values=LARGE_VALUES), [])
        self.assertLess(time.monotonic() - started, 4.5)

    def test_search_program_that_exits_early_finds_nothing(self):
        self.fake_programs("fzf", script=fake_fzf(f"#!{sys.executable} -B\nraise SystemExit(2)\n"))
        self.assertEqual(engine.fuzzy_matches("a", values=LARGE_VALUES), [])

    def test_large_input_gives_the_matches_of_fzf_in_its_order(self):
        values = [f"{'x' * 60}{number} {'ne edle' if number % 1000 else 'needle' + 'y' * (number // 1000)}"
                  for number in range(50_000)]
        expected = subprocess.run(["fzf", "--read0", "--print0", "--filter", "needle", "--delimiter=\\t", "--nth=1"],
                                  input="\0".join(values) + "\0", capture_output=True, text=True, timeout=30,
                                  env={**os.environ, "FZF_DEFAULT_OPTS": ""}).stdout.split("\0")[:-1]
        self.assertGreater(len(expected), 20)
        self.assertEqual(engine.fuzzy_matches("needle", values=values), expected[:20])
        self.assertEqual(engine.fuzzy_matches("needle", values=values, limit=len(values)), expected)

    def test_filter_suggestions_handles_embedded_tabs_and_large_texts(self):
        rows = [Suggestion("clipboard", f"item {number}", value=str(number)) for number in range(4)]
        search_texts = ["alpha\tignored-second-field", "alpha " + "x" * 100_000, "beta", "alpha"]
        self.assertEqual([row.value for row in engine.filter_suggestions(rows, "alpha", search_texts=search_texts)],
                         ["3", "0", "1"])
        self.assertEqual(engine.filter_suggestions(rows, "ignored", search_texts=search_texts), [])

    def test_refused_write_to_the_search_program_is_repeated(self):
        values = [f"{number} needle" for number in range(20_000)]
        expected = engine.fuzzy_matches("needle", values=values, limit=len(values))
        self.assertEqual(len(expected), len(values))
        write = os.write
        refused = []

        def refuse_second(descriptor, data):
            refused.append(len(refused) == 1)
            if refused[-1]:
                raise BlockingIOError
            return write(descriptor, data)

        with mock.patch.object(engine.os, "write", refuse_second):
            self.assertEqual(engine.fuzzy_matches("needle", values=values, limit=len(values)), expected)
        self.assertGreater(len(refused), 2)

    def test_cancelled_calculation(self):
        self.fake_programs("qalc", script=STUBBORN_PROGRAM)
        with self.cancelled_once_running() as cancelled, self.assertRaisesRegex(ValueError, "cancelled"):
            engine.arithmetic("6*10", cancelled)

    def test_cancelled_batch_conversion(self):
        self.fake_programs("qalc", script=STUBBORN_PROGRAM)
        with self.cancelled_once_running() as cancelled:
            self.assertEqual(SearchEngine().suggestions("10 kg", cancelled, "convert:weight"), [])

    @needs_qalc
    def test_qalc_batch_isolates_failing_expressions(self):
        outcomes = engine.qalc_batch(["10 kg to -g", "1/0", "10 °C to -°F"])
        self.assertEqual(outcomes[0], ("10000 g", None))
        self.assertIsNone(outcomes[1][0])
        self.assertIsInstance(outcomes[1][1], ValueError)
        self.assertEqual(outcomes[2], ("50 °F", None))

    @needs_qalc
    def test_qalc_batch_gets_the_expressions_over_its_input_and_not_in_a_file(self):
        with mock.patch.object(engine, "run_process", wraps=engine.run_process) as run:
            self.assertEqual(engine.qalc_batch(["10 kg to -g", "2 kg to -g"]), [("10000 g", None), ("2000 g", None)])
        (args,), options = run.call_args
        self.assertEqual(args[-2:], ["-f", "-"])
        self.assertIn("10 kg to -g\n", options["input"])
        self.assertFalse([argument for argument in args if "kg" in argument])

    def test_input_reaches_a_child_that_runs_longer_than_one_wait(self):
        code = "import sys, time; time.sleep(0.3); sys.stdout.write(sys.stdin.read().upper())"
        done = engine.run_process([sys.executable, "-c", code], timeout=5, input="ten kg\n", text=True,
                                  stdout=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stdout), (0, "TEN KG\n"))

    @needs_qalc
    def test_qalc_batch_that_takes_longer_than_one_wait_still_answers(self):
        real = shutil.which("qalc")
        self.fake_programs("qalc", script=f"#!/bin/sh\nsleep 0.3\nexec {real} \"$@\"\n")
        self.assertEqual(engine.qalc_batch(["10 kg to -g", "2 kg to -g"]), [("10000 g", None), ("2000 g", None)])

    def test_cancelled_index_build_keeps_the_old_index(self):
        self.fake_programs("fd", script=STUBBORN_PROGRAM)
        file_index(self.cache, ["/old"], [self.home])
        with self.cancelled_once_running() as cancelled:
            self.assertIsNone(engine.refresh_file_index(cancelled))
        self.assertEqual((self.cache / "files.index").read_bytes(), b"/old\0")
        self.assertEqual({path.name for path in self.cache.iterdir()}, {"files.index", "files-roots.json", "files.lock"})

    def test_cancelled_repository_scan(self):
        self.fake_programs("fd", script=STUBBORN_PROGRAM)
        with self.cancelled_once_running() as cancelled:
            self.assertIsNone(engine.discover_repositories(cancelled))

    def test_deadline_ends_the_child(self):
        self.fake_programs("slow", script=STUBBORN_PROGRAM)
        with self.assertRaises(subprocess.TimeoutExpired):
            engine.run_process(["slow"], timeout=0.5, stdout=subprocess.PIPE)
        self.assertEqual(Path(f"/proc/self/task/{os.getpid()}/children").read_text(), "")

from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
import time
from unittest import mock

from backend import engine, migrate
from tests.support import LauncherTestCase, file_index, rate_cache, write_text


NAMES = ("submenu-usage.json", "path-history.json", "exchange-rates.json", "repositories.json",
         "files.index", "files-roots.json")


class ImportTests(LauncherTestCase):
    def wofi_files(self):
        write_text(self.wofi_state / "submenu-usage.json", '{"web": 5, "conversions": 9}')
        write_text(self.wofi_state / "path-history.json", '{"/etc/hosts": 7}')
        write_text(self.wofi_cache / "exchange-rates.json", json.dumps(rate_cache(engine.CURRENCIES)))
        write_text(self.wofi_cache / "repositories.json", '{"paths": ["/srv/github/x"], "max_depth": 6}')
        write_text(self.wofi_cache / "files.lock", "")
        file_index(self.wofi_cache, ["/a", "/b"], [self.home])
        os.utime(self.wofi_cache / "files.index", (1_700_000_000, 1_700_000_000))

    def snapshot(self, *directories):
        return {str(path): (path.read_bytes() if path.is_file() else None, path.stat().st_mtime_ns, path.stat().st_mode)
                for directory in directories for path in (directory, *sorted(directory.rglob("*")))}

    def wofi(self):
        return self.snapshot(self.wofi_cache, self.wofi_state)

    def destination(self, name):
        return (self.state if name in NAMES[:2] else self.cache) / name

    def source(self, name):
        return (self.wofi_state if name in NAMES[:2] else self.wofi_cache) / name

    def assert_no_temporaries(self):
        names = {path.name for directory in (self.cache, self.state) if directory.exists()
                 for path in directory.iterdir()}
        self.assertLessEqual(names, {*NAMES, "import.json", "import.lock"})

    def test_valid_files_arrive_and_the_second_run_changes_nothing(self):
        self.wofi_files()
        before = self.wofi()
        results, imported = migrate.import_from_wofi()
        self.assertTrue(imported)
        self.assertEqual(results, dict.fromkeys(NAMES, "copied"))
        for name in NAMES:
            self.assertEqual(self.destination(name).read_bytes(), self.source(name).read_bytes())
            self.assertEqual(self.destination(name).stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads((self.state / "import.json").read_text())["files"], results)
        self.assertTrue(engine.index_is_current())
        self.assertTrue(engine.index_needs_refresh(), "an old index must not look new after the copy")
        self.assert_no_temporaries()

        after = self.snapshot(self.cache, self.state)
        self.assertEqual(migrate.import_from_wofi(), (results, False))
        self.assertEqual(self.snapshot(self.cache, self.state), after)
        self.assertEqual(self.wofi(), before)

    def test_works_on_read_only_wofi_directories(self):
        self.wofi_files()
        directories = (self.wofi_cache, self.wofi_state)
        for directory in directories:
            for path in directory.iterdir():
                path.chmod(0o400)
            directory.chmod(0o500)
            self.addCleanup(directory.chmod, 0o700)
        before = self.wofi()
        self.assertEqual(migrate.import_from_wofi()[0], dict.fromkeys(NAMES, "copied"))
        self.assertEqual(self.wofi(), before)

    def test_missing_lock_file_is_not_created(self):
        self.wofi_files()
        (self.wofi_cache / "files.lock").unlink()
        self.assertEqual(migrate.import_from_wofi()[0]["files.index"], "copied")
        self.assertFalse((self.wofi_cache / "files.lock").exists())

    def test_nothing_to_import(self):
        self.assertEqual(migrate.import_from_wofi()[0], dict.fromkeys(NAMES, "skipped: missing"))
        self.assertFalse(self.wofi_cache.exists())

    def test_invalid_sources_are_skipped_one_by_one(self):
        self.wofi_files()
        future = rate_cache(engine.CURRENCIES, date="2999-01-01")
        for name, content in (("submenu-usage.json", '["web"]'), ("path-history.json", '{"/etc/hosts": "yesterday"}'),
                              ("exchange-rates.json", json.dumps(future)), ("repositories.json", '{"paths": "/srv"}'),
                              ("files-roots.json", '{"no": "list"}')):
            self.source(name).write_text(content)
        self.assertEqual(migrate.import_from_wofi()[0], dict.fromkeys(NAMES, "skipped: invalid"))
        for name in NAMES:
            self.assertFalse(self.destination(name).exists(), name)
        self.assert_no_temporaries()

    def test_index_is_copied_only_together_with_its_roots(self):
        self.wofi_files()
        (self.wofi_cache / "files-roots.json").unlink()
        results = migrate.import_from_wofi()[0]
        self.assertEqual((results["files.index"], results["files-roots.json"]), ("skipped: missing",) * 2)
        self.assertFalse((self.cache / "files.index").exists())

    def test_existing_destinations_are_kept(self):
        self.wofi_files()
        for name in NAMES:
            write_text(self.destination(name), "mine")
        self.assertEqual(migrate.import_from_wofi()[0], dict.fromkeys(NAMES, "skipped: destination exists"))
        for name in NAMES:
            self.assertEqual(self.destination(name).read_text(), "mine")

    def test_destination_that_appears_during_the_copy_is_kept(self):
        self.wofi_files()
        check = migrate.check_history

        def other_writer(path):
            check(path)
            if path.name.startswith("path-history.json"):
                write_text(self.state / "path-history.json", "mine")

        with mock.patch.object(migrate, "check_history", other_writer):
            results = migrate.import_from_wofi()[0]
        self.assertEqual(results["path-history.json"], "skipped: destination exists")
        self.assertEqual((self.state / "path-history.json").read_text(), "mine")
        self.assertEqual(results["submenu-usage.json"], "copied")
        self.assert_no_temporaries()

    def test_interruption_before_the_marker_is_repeatable(self):
        self.wofi_files()
        with mock.patch.object(engine, "write_json", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            migrate.import_from_wofi()
        self.assertFalse((self.state / "import.json").exists())
        self.assert_no_temporaries()
        self.assertEqual(migrate.import_from_wofi(), (dict.fromkeys(NAMES, "skipped: destination exists"), True))
        for name in NAMES:
            self.assertEqual(self.destination(name).read_bytes(), self.source(name).read_bytes())

    def test_interruption_between_roots_and_index_is_completed(self):
        self.wofi_files()
        publish = migrate.publish

        def interrupted(temporary, destination):
            if destination.name == "files.index":
                raise KeyboardInterrupt
            publish(temporary, destination)

        with mock.patch.object(migrate, "publish", interrupted), self.assertRaises(KeyboardInterrupt):
            migrate.import_from_wofi()
        self.assertFalse(engine.index_is_current())
        self.assertEqual(migrate.import_from_wofi()[0]["files.index"], "copied")
        self.assertTrue(engine.index_is_current())

    def test_leftover_of_a_killed_import_does_not_damage_the_destination(self):
        self.wofi_files()
        history = write_text(self.state / "path-history.json", '{"/mine": 1}')
        os.link(history, self.state / "path-history.json.import")
        write_text(self.cache / "files.index.import", "half")
        self.assertEqual(migrate.import_from_wofi()[0]["files.index"], "copied")
        self.assertEqual(history.read_text(), '{"/mine": 1}')
        self.assert_no_temporaries()

    def test_busy_index_is_skipped_after_a_bounded_wait(self):
        self.wofi_files()
        with (self.wofi_cache / "files.lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            started = time.monotonic()
            results = migrate.import_from_wofi()[0]
            elapsed = time.monotonic() - started
        self.assertEqual((results["files.index"], results["files-roots.json"]), ("skipped: busy",) * 2)
        self.assertEqual(results["path-history.json"], "copied")
        self.assertGreaterEqual(elapsed, 1.9)
        self.assertLess(elapsed, 3)
        self.assertTrue((self.state / "import.json").exists())

    def test_failure_of_one_file_neither_stops_the_others_nor_ends_the_import(self):
        self.wofi_files()
        with mock.patch.object(migrate, "check_rates", side_effect=OSError("disk trouble")):
            results = migrate.import_from_wofi()[0]
        self.assertEqual(results["exchange-rates.json"], "failed: disk trouble")
        self.assertEqual(results["files.index"], "copied")
        self.assertFalse((self.state / "import.json").exists())
        self.assertEqual(migrate.import_from_wofi()[0]["exchange-rates.json"], "copied")
        self.assertTrue((self.state / "import.json").exists())

    def test_two_importers_do_not_interleave(self):
        self.wofi_files()
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(migrate.import_from_wofi) for _ in range(2)]
            outcomes = [job.result() for job in jobs]
        self.assertEqual(sorted(imported for _, imported in outcomes), [False, True])
        self.assertEqual(outcomes[0][0], outcomes[1][0])
        self.assertEqual(outcomes[0][0], dict.fromkeys(NAMES, "copied"))

    def test_copy_without_reflink_support(self):
        self.wofi_files()
        with mock.patch.object(migrate.fcntl, "ioctl", side_effect=OSError("not supported")):
            self.assertEqual(migrate.import_from_wofi()[0]["files.index"], "copied")
        self.assertEqual((self.cache / "files.index").read_bytes(), b"/a\0/b\0")

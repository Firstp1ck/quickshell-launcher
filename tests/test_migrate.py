from concurrent.futures import ThreadPoolExecutor
import errno
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from unittest import mock

from backend import engine, migrate
from tests.support import PROJECT, LauncherTestCase, directory_contents, file_index, rate_cache, write_text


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

    def wofi(self):
        return directory_contents(self.wofi_cache, self.wofi_state)

    def destination(self, name):
        return (self.state if name in NAMES[:2] else self.cache) / name

    def source(self, name):
        return (self.wofi_state if name in NAMES[:2] else self.wofi_cache) / name

    def assert_no_temporaries(self):
        self.assert_no_temporaries_in(self.cache, self.state)

    def assert_no_temporaries_in(self, *directories):
        names = {path.name for directory in directories if directory.exists()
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

        after = directory_contents(self.cache, self.state)
        self.assertEqual(migrate.import_from_wofi(), (results, False))
        self.assertEqual(directory_contents(self.cache, self.state), after)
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

    def assert_only_invalid(self, *names):
        results = migrate.import_from_wofi()[0]
        self.assertEqual(results, {**dict.fromkeys(NAMES, "copied"), **dict.fromkeys(names, "skipped: invalid")})
        for name in names:
            self.assertFalse(self.destination(name).exists(), name)
        self.assert_no_temporaries()

    def test_truncated_index_is_invalid(self):
        self.wofi_files()
        for content in (b"truncated", b"/a\0/b", b"a\0/b\0", b"\0"):
            with self.subTest(content=content):
                self.source("files.index").write_bytes(content)
                self.assert_only_invalid("files.index", "files-roots.json")
                self.assertFalse(engine.index_is_current())
            for path in (*self.cache.iterdir(), *self.state.iterdir()):
                path.unlink()

    def test_empty_index_is_valid(self):
        self.wofi_files()
        self.source("files.index").write_bytes(b"")
        self.assert_only_invalid()
        self.assertEqual((self.cache / "files.index").read_bytes(), b"")
        self.assertTrue(engine.index_is_current())

    def test_repository_cache_without_absolute_paths_is_invalid(self):
        self.wofi_files()
        for paths in ([False, None, 1, "relative"], ["/srv/github/x", None], ["/srv/github/x", "relative"],
                      ["/srv/github/x", "/srv/git\0hub"]):
            with self.subTest(paths=paths):
                self.source("repositories.json").write_text(json.dumps({"paths": paths}))
                self.assert_only_invalid("repositories.json")
            for path in (*self.cache.iterdir(), *self.state.iterdir()):
                path.unlink()

    def test_rate_cache_without_a_numeric_download_time_is_invalid(self):
        self.wofi_files()
        self.source("exchange-rates.json").write_text(json.dumps(rate_cache(engine.CURRENCIES, fetched_at={})))
        self.assert_only_invalid("exchange-rates.json")

    def test_rate_cache_without_francs_is_imported_like_the_launcher_reads_it(self):
        self.wofi_files()
        self.source("exchange-rates.json").write_text(json.dumps(rate_cache(engine.CURRENCIES - {"CHF"})))
        self.assert_only_invalid()
        self.assertNotIn("CHF", engine.read_rate_cache()["rates"])

    def test_unreadable_source_is_a_failure_and_imported_later(self):
        self.wofi_files()
        self.wofi_state.chmod(0)
        self.addCleanup(self.wofi_state.chmod, 0o700)
        results = migrate.import_from_wofi()[0]
        for name in NAMES[:2]:
            self.assertRegex(results[name], "^failed: .*Permission denied", name)
        self.assertFalse((self.state / "import.json").exists())
        self.wofi_state.chmod(0o700)
        results, imported = migrate.import_from_wofi()
        self.assertTrue(imported)
        self.assertEqual([results[name] for name in NAMES[:2]], ["copied"] * 2)
        for name in NAMES[:2]:
            self.assertEqual(self.destination(name).read_bytes(), self.source(name).read_bytes())
        self.assertTrue((self.state / "import.json").exists())

    def test_state_directory_shared_with_wofi_is_left_alone(self):
        self.wofi_files()
        self.state.symlink_to(self.wofi_state)
        before = self.wofi()
        expected = {**dict.fromkeys(NAMES[:2], "skipped: same directory"), **dict.fromkeys(NAMES[2:], "copied")}
        self.assertEqual(migrate.import_from_wofi()[0], expected)
        self.assertEqual(self.wofi(), before)
        self.assert_no_temporaries_in(self.cache)
        # Without a place for the marker the import runs again, which changes nothing.
        self.assertEqual(migrate.import_from_wofi()[0],
                         {**expected, **dict.fromkeys(NAMES[2:], "skipped: destination exists")})
        self.assertEqual(self.wofi(), before)

    def test_cache_directory_shared_with_wofi_is_left_alone(self):
        self.wofi_files()
        self.cache.symlink_to(self.wofi_cache)
        # The name of an own leftover must not be cleaned up in there either.
        write_text(self.wofi_cache / "files.index.import", "theirs")
        before = self.wofi()
        expected = {**dict.fromkeys(NAMES[:2], "copied"), **dict.fromkeys(NAMES[2:], "skipped: same directory")}
        self.assertEqual(migrate.import_from_wofi(), (expected, True))
        self.assertEqual(json.loads((self.state / "import.json").read_text())["files"], expected)
        self.assertEqual(self.wofi(), before)

    def test_every_overlap_with_the_wofi_directories_is_left_alone(self):
        # Each link name and its target, relative to XDG_CACHE_HOME and to XDG_STATE_HOME.
        for link, target in (("quickshell-launcher", "wofi"), ("quickshell-launcher", "wofi/inside"),
                             ("wofi", "quickshell-launcher"), ("wofi", "quickshell-launcher/inside")):
            with self.subTest(link=link, target=target):
                base = self.root / f"{link} to {target.replace('/', ' ')}"
                for kind in ("cache", "state"):
                    os.environ[f"XDG_{kind.upper()}_HOME"] = str(base / kind)
                    (base / kind / target).mkdir(parents=True)
                    (base / kind / link).symlink_to(target)
                write_text(base / "state/wofi/path-history.json", '{"/etc/hosts": 7}')
                before = directory_contents(base)
                self.assertEqual(migrate.import_from_wofi()[0], dict.fromkeys(NAMES, "skipped: same directory"))
                self.assertEqual(directory_contents(base), before)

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

    def test_lock_that_is_no_regular_file_is_skipped_without_waiting(self):
        self.wofi_files()
        lock = self.wofi_cache / "files.lock"
        lock.unlink()
        os.mkfifo(lock)
        # In a process of its own, whose deadline ends an open() that waits for a writer.
        result = self.run_backend("import-wofi")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout.splitlines(),
                         [*(f"{name}: copied" for name in NAMES[:4]),
                          "files.index: skipped: invalid lock", "files-roots.json: skipped: invalid lock"])

    def test_failure_of_one_file_neither_stops_the_others_nor_ends_the_import(self):
        self.wofi_files()
        with mock.patch.object(migrate, "check_rates", side_effect=OSError("disk trouble")):
            results = migrate.import_from_wofi()[0]
        self.assertEqual(results["exchange-rates.json"], "failed: disk trouble")
        self.assertEqual(results["files.index"], "copied")
        self.assertFalse((self.state / "import.json").exists())
        self.assertEqual(migrate.import_from_wofi()[0]["exchange-rates.json"], "copied")
        self.assertTrue((self.state / "import.json").exists())

    def test_unusable_cache_directory_does_not_stop_the_histories(self):
        self.wofi_files()
        write_text(self.cache / "exchange-rates.json.import", "left by a killed import")
        self.cache.chmod(0o500)
        self.addCleanup(self.cache.chmod, 0o700)
        results = migrate.import_from_wofi()[0]
        self.assertEqual([results[name] for name in NAMES[:2]], ["copied"] * 2)
        self.assertRegex(results["exchange-rates.json"], "^failed: .*File exists")
        for name in NAMES[3:]:
            self.assertRegex(results[name], "^failed: .*Permission denied", name)
        self.cache.chmod(0o700)
        results = migrate.import_from_wofi()[0]
        self.assertEqual([results[name] for name in NAMES[2:]], ["copied"] * 4)
        self.assert_no_temporaries()

    def test_filesystem_without_hard_links(self):
        self.wofi_files()
        for number in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS):
            with self.subTest(error=errno.errorcode[number]), \
                    mock.patch.object(migrate.os, "link", side_effect=OSError(number, "no hard links")):
                self.assertEqual(migrate.import_from_wofi()[0], dict.fromkeys(NAMES, "copied"))
                for name in NAMES:
                    self.assertEqual(self.destination(name).read_bytes(), self.source(name).read_bytes())
                self.assert_no_temporaries()
                temporary = write_text(self.state / "path-history.json.import", "new")
                self.destination("path-history.json").write_text("mine")
                with self.assertRaisesRegex(migrate.Skipped, "destination exists"):
                    migrate.publish(temporary, self.destination("path-history.json"))
                self.assertEqual(self.destination("path-history.json").read_text(), "mine")
            for path in (*self.cache.iterdir(), *self.state.iterdir()):
                path.unlink()

    def test_history_saved_at_the_moment_of_publication_is_kept_without_hard_links(self):
        self.wofi_files()
        rename = migrate.rename_without_replacing

        def after_other_writer(temporary, destination):
            if destination == self.state / "submenu-usage.json":
                engine.record_submenu_use("files")
            rename(temporary, destination)

        with mock.patch.object(migrate.os, "link", side_effect=OSError(errno.EPERM, "no hard links")), \
                mock.patch.object(migrate, "rename_without_replacing", after_other_writer):
            results = migrate.import_from_wofi()[0]
        self.assertEqual(results, {**dict.fromkeys(NAMES, "copied"),
                                   "submenu-usage.json": "skipped: destination exists"})
        self.assertEqual(set(engine.submenu_usage()), {"files"})

    def test_filesystem_without_any_exclusive_publication_is_a_failure(self):
        self.wofi_files()
        refusals = {"refused": mock.Mock(renameat2=mock.Mock(return_value=-1)), "not in libc": object()}
        for kind, library in refusals.items():
            with self.subTest(kind=kind), \
                    mock.patch.object(migrate.os, "link", side_effect=OSError(errno.EPERM, "no hard links")), \
                    mock.patch.object(migrate.ctypes, "CDLL", return_value=library), \
                    mock.patch.object(migrate.ctypes, "get_errno", return_value=errno.EINVAL):
                results = migrate.import_from_wofi()[0]
                for name in NAMES:
                    self.assertRegex(results[name], "^failed: ", name)
                    self.assertFalse(self.destination(name).exists(), name)
                self.assertFalse((self.state / "import.json").exists())
                self.assert_no_temporaries()
        self.assertEqual(migrate.import_from_wofi(), (dict.fromkeys(NAMES, "copied"), True))

    def test_other_link_errors_are_failures(self):
        self.wofi_files()
        with mock.patch.object(migrate.os, "link", side_effect=OSError(errno.ENOSPC, "disk full")):
            results = migrate.import_from_wofi()[0]
        self.assertEqual(results, dict.fromkeys(NAMES, "failed: [Errno 28] disk full"))

    def test_unusable_roots_destination_is_kept_and_costs_no_index_copy(self):
        self.wofi_files()
        roots = self.cache / "files-roots.json"
        for kind in ("directory", "broken link", "unreadable", "other roots"):
            with self.subTest(kind=kind):
                self.cache.mkdir(parents=True, exist_ok=True)
                if kind == "directory":
                    roots.mkdir()
                elif kind == "broken link":
                    roots.symlink_to("nowhere")
                else:
                    roots.write_text('["/elsewhere"]')
                    roots.chmod(0 if kind == "unreadable" else 0o600)
                before = roots.lstat()
                with mock.patch.object(migrate, "check_index", side_effect=AssertionError("the index was copied")):
                    results = migrate.import_from_wofi()[0]
                self.assertEqual([results[name] for name in NAMES[4:]], ["skipped: destination exists"] * 2)
                self.assertEqual(roots.lstat(), before)
                self.assertFalse((self.cache / "files.index").exists())
                self.assertTrue((self.state / "import.json").exists())
                self.assert_no_temporaries()
            roots.rmdir() if kind == "directory" else roots.unlink()
            for path in (*self.cache.iterdir(), *self.state.iterdir()):
                path.unlink()

    def test_roots_that_link_to_the_temporary_copy_are_not_in_place(self):
        self.wofi_files()
        roots = self.cache / "files-roots.json"
        roots.parent.mkdir(parents=True)
        roots.symlink_to("files-roots.json.import")
        results = migrate.import_from_wofi()[0]
        self.assertEqual([results[name] for name in NAMES[4:]], ["skipped: destination exists"] * 2)
        self.assertFalse((self.cache / "files.index").exists())
        self.assertEqual(os.readlink(roots), "files-roots.json.import")
        self.assert_no_temporaries()

    def test_marker_that_is_no_regular_file_is_replaced_without_waiting(self):
        self.wofi_files()
        marker = self.state / "import.json"
        marker.parent.mkdir(parents=True)
        os.mkfifo(marker)
        # In a process of its own, whose deadline ends an open() that waits for a writer.
        result = subprocess.run([sys.executable, "-B", "-m", "backend.cli", "import-wofi"], cwd=PROJECT,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.splitlines(), [f"{name}: copied" for name in NAMES])
        self.assertIn(f"{marker} is damaged", result.stderr)
        self.assertEqual(migrate.import_from_wofi(), (dict.fromkeys(NAMES, "copied"), False))

    def test_import_lock_that_is_a_link_is_refused_and_leads_to_nothing(self):
        self.wofi_files()
        # The lock moves to the cache directory when the state directory is shared.
        for directory in (self.state, self.cache):
            if directory == self.cache:
                self.state.rmdir()
                self.state.symlink_to(self.wofi_state)
            directory.mkdir(parents=True)
            lock = directory / "import.lock"
            for name in ("absent.lock", "files.lock"):
                with self.subTest(directory=directory.parent.name, target=name):
                    lock.symlink_to(self.wofi_cache / name)
                    before = self.wofi()
                    with self.assertRaisesRegex(OSError, re.escape(str(lock))):
                        migrate.import_from_wofi()
                    self.assertEqual(self.wofi(), before)
                    self.assertEqual(list(directory.iterdir()), [lock])
                lock.unlink()

    def test_invalid_roots_cost_no_index_copy(self):
        self.wofi_files()
        self.source("files-roots.json").write_text("[]")
        with mock.patch.object(migrate, "check_index", side_effect=AssertionError("the index was copied")):
            self.assert_only_invalid("files.index", "files-roots.json")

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

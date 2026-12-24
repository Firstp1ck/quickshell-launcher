import io
import json
import os
import subprocess
import sys
from unittest import mock
from urllib.error import URLError
from urllib.request import urlopen

from backend import cli, engine
from backend.engine import CURRENCIES
from tests.support import PROJECT, LauncherTestCase, ecb_source, rate_source, wait_until, write_text


DAMAGED_MARKERS = ("", '{"files": {"submenu-us', "[]", "{}", '{"files": []}', '{"files": null}', '{"files": {"a": 1}}')


class RefreshDataTests(LauncherTestCase):
    def test_writes_both_caches_and_reports_them(self):
        del os.environ["LAUNCHER_OFFLINE"]
        os.environ["LAUNCHER_RATE_URLS"] = rate_source(self.root / "rates.json", CURRENCIES)
        os.environ["LAUNCHER_ECB_URL"] = ecb_source(self.root / "ecb.xml")
        write_text(self.home / "Documents/report.pdf", "")
        result = self.run_backend("refresh-data")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, "Rates: Currency API, 2026-01-02, 154 currencies \nFile index refreshed\n")
        self.assertEqual(json.loads((self.cache / "exchange-rates.json").read_text())["rates"]["CHF"], "0.95")
        self.assertIn(f"{self.home}/Documents/report.pdf".encode(),
                      (self.cache / "files.index").read_bytes().split(b"\0"))
        for path in self.cache.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600, path)
        self.assertEqual(self.cache.stat().st_mode & 0o777, 0o700)

    def test_failed_download_still_builds_the_index_and_exits_with_1(self):
        result = self.run_backend("refresh-data")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "Launcher refresh: Exchange rates unavailable; "
                                        "connect to the internet to refresh\n")
        self.assertEqual(result.stdout, "File index refreshed\n")
        self.assertTrue((self.cache / "files.index").exists())

    def test_no_real_address_is_asked_without_the_offline_switch(self):
        del os.environ["LAUNCHER_OFFLINE"]
        broken = write_text(self.root / "rates.json", "broken").as_uri()
        os.environ["LAUNCHER_RATE_URLS"] = broken
        requested = []

        def recorded(url, **options):
            requested.append(url)
            if not url.startswith("file:"):
                raise URLError("a test asked a real address")
            return urlopen(url, **options)

        with mock.patch.object(engine, "urlopen", recorded), \
                self.assertRaisesRegex(ValueError, "Exchange rates unavailable"):
            engine.exchange_rates(force=True)
        self.assertEqual(requested[0], broken)
        self.assertEqual(len(requested), 2, "the fallback source was not asked")
        self.assertEqual([url for url in requested if not url.startswith("file:")], [])

    def test_damaged_import_marker_does_not_stop_the_refresh(self):
        os.environ["LAUNCHER_ECB_URL"] = ecb_source(self.root / "ecb.xml")
        os.environ["LAUNCHER_RATE_URLS"] = rate_source(self.root / "rates.json", CURRENCIES)
        del os.environ["LAUNCHER_OFFLINE"]
        marker = self.state / "import.json"
        for content in DAMAGED_MARKERS:
            with self.subTest(content=content):
                write_text(marker, content)
                result = self.run_backend("refresh-data")
                self.assertEqual((result.returncode, result.stderr),
                                 (0, f"Launcher import: {marker} is damaged; importing again\n"))
                self.assertIn("Rates: Currency API, 2026-01-02", result.stdout)
                self.assertIn("File index refreshed", result.stdout)
                self.assertEqual(len(json.loads(marker.read_text())["files"]), 6)
        with self.subTest("a directory with contents"):
            marker.unlink()
            write_text(marker / "keep", "mine")
            result = self.run_backend("refresh-data")
            self.assertEqual(result.returncode, 0)
            self.assertIn("Import of import.json failed:", result.stderr)
            self.assertIn("File index refreshed", result.stdout)
            self.assertEqual((marker / "keep").read_text(), "mine")

    def test_unexpected_import_error_does_not_stop_the_refresh(self):
        with mock.patch.object(cli.migrate, "import_from_wofi", side_effect=AttributeError("odd")), \
                mock.patch.object(cli, "refresh_data", return_value=0) as refresh, \
                mock.patch("sys.stderr", io.StringIO()) as errors:
            self.assertEqual(cli.main(["refresh-data"]), 0)
        refresh.assert_called_once_with()
        self.assertEqual(errors.getvalue(), "Launcher import: odd\n")

    def test_imports_from_wofi_first(self):
        write_text(self.wofi_state / "submenu-usage.json", '{"web": 5}')
        self.run_backend("refresh-data")
        self.assertEqual((self.state / "submenu-usage.json").read_text(), '{"web": 5}')


class ImportCommandTests(LauncherTestCase):
    def test_prints_one_result_per_file(self):
        write_text(self.wofi_state / "submenu-usage.json", '{"web": 5}')
        write_text(self.wofi_state / "path-history.json", "broken")
        lines = ["submenu-usage.json: copied", "path-history.json: skipped: invalid",
                 "exchange-rates.json: skipped: missing", "repositories.json: skipped: missing",
                 "files.index: skipped: missing", "files-roots.json: skipped: missing"]
        first = self.run_backend("import-wofi")
        self.assertEqual((first.returncode, first.stdout.splitlines(), first.stderr), (0, lines, ""))
        second = self.run_backend("import-wofi")
        self.assertEqual((second.returncode, second.stdout.splitlines()),
                         (0, ["Already imported; nothing changed. Recorded results:", *lines]))

    def test_failure_is_named_on_standard_error(self):
        write_text(self.root / "cache/quickshell-launcher", "a file where the directory belongs")
        write_text(self.wofi_cache / "exchange-rates.json", "{}")
        write_text(self.wofi_state / "submenu-usage.json", '{"web": 5}')
        result = self.run_backend("import-wofi")
        self.assertEqual(result.returncode, 1)
        lines = result.stdout.splitlines()
        self.assertEqual([lines[0], lines[1], *lines[3:]],
                         ["submenu-usage.json: copied", "path-history.json: skipped: missing",
                          "repositories.json: skipped: missing", "files.index: skipped: missing",
                          "files-roots.json: skipped: missing"])
        self.assertRegex(lines[2], "^exchange-rates.json: failed: .")
        self.assertRegex(result.stderr, r"\AImport of exchange-rates.json failed: .*\n\Z")
        self.assertEqual((self.state / "submenu-usage.json").read_text(), '{"web": 5}')
        self.assertFalse((self.state / "import.json").exists())

    def test_damaged_marker_counts_as_absent(self):
        write_text(self.wofi_state / "submenu-usage.json", '{"web": 5}')
        write_text(self.state / "submenu-usage.json", '{"files": 9}')
        marker = self.state / "import.json"
        for content in (*DAMAGED_MARKERS, None):
            with self.subTest(content=content):
                if content is None:
                    marker.unlink()
                    marker.mkdir()
                else:
                    write_text(marker, content)
                result = self.run_backend("import-wofi")
                self.assertEqual((result.returncode, result.stderr),
                                 (0, f"Launcher import: {marker} is damaged; importing again\n"))
                self.assertEqual(result.stdout.splitlines()[0], "submenu-usage.json: skipped: destination exists")
                self.assertEqual(json.loads(marker.read_text())["files"]["submenu-usage.json"],
                                 "skipped: destination exists")
                self.assertEqual((self.state / "submenu-usage.json").read_text(), '{"files": 9}')


class ClosedOutputTests(LauncherTestCase):
    def run_without_reader(self, *arguments):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            result = subprocess.run([sys.executable, "-B", *arguments], cwd=PROJECT, stdout=writer,
                                    stderr=subprocess.PIPE, text=True, timeout=30)
        finally:
            os.close(writer)
        self.assertEqual(self.intents(), [], "a notification was raised")
        return result.returncode, result.stderr

    def test_command_ends_quietly_with_the_status_of_its_work(self):
        write_text(self.wofi_state / "submenu-usage.json", '{"web": 5}')
        for options in ((), ("-u",)):
            with self.subTest(options=options):
                self.assertEqual(self.run_without_reader(*options, "-m", "backend.cli", "import-wofi"), (0, ""))
                self.assertTrue((self.state / "import.json").exists())
                status, errors = self.run_without_reader(*options, "-m", "backend.cli", "refresh-data")
                self.assertEqual((status, errors), (1, "Launcher refresh: Exchange rates unavailable; "
                                                       "connect to the internet to refresh\n"))
        (self.state / "import.json").unlink()
        self.cache.rename(self.root / "old cache")
        write_text(self.cache, "a file where the directory belongs")
        write_text(self.wofi_cache / "exchange-rates.json", "{}")
        for options in ((), ("-u",)):
            status, errors = self.run_without_reader(*options, "-m", "backend.cli", "import-wofi")
            self.assertEqual(status, 1)
            self.assertRegex(errors, r"\AImport of exchange-rates.json failed: .*\n\Z")


class QuickActionCommandTests(LauncherTestCase):
    def test_records_the_command(self):
        result = self.run_backend("quick-action", "notifications")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        intent, = self.intents()
        self.assertEqual(intent["argv"], ["swaync-client", "-t", "-sw"])

    def test_live_failure_is_reported_and_notified(self):
        self.use_live_actions("notify-send")
        result = self.run_backend("quick-action", "color-picker")
        self.assertEqual(result.returncode, 1)
        self.assertIn("quick-action failed", result.stderr)
        self.assertIn("hyprpicker", result.stderr)
        program, = self.captured()
        self.assertEqual(program["args"][0], "Launcher")
        self.assertIn("hyprpicker", program["args"][1])

    def test_error_notification_is_recorded_in_recording_mode(self):
        self.fake_programs("notify-send")
        write_text(self.root / "state", "a file where the directory belongs")
        result = self.run_backend("import-wofi")
        self.assertEqual(result.returncode, 1)
        self.assertIn("import-wofi failed", result.stderr)
        intent = wait_until(self.intents)[0]
        self.assertEqual(intent["action"], "notify")
        self.assertIn("import-wofi failed", intent["argv"][2])
        self.assertEqual(list(self.capture.iterdir()), [])

    def test_malformed_adapter_stops_the_command(self):
        os.environ["LAUNCHER_ACTIONS"] = "recrod:/x"
        result = self.run_backend("quick-action", "shutdown")
        self.assertEqual(result.returncode, 1)
        self.assertIn("LAUNCHER_ACTIONS must be record:<file>", result.stderr)

import json
import os

from backend.engine import CURRENCIES
from tests.support import LauncherTestCase, rate_source, wait_until, write_text


class RefreshDataTests(LauncherTestCase):
    def test_writes_both_caches_and_reports_them(self):
        del os.environ["LAUNCHER_OFFLINE"]
        os.environ["LAUNCHER_RATE_URLS"] = rate_source(self.root / "rates.json", CURRENCIES)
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
        result = self.run_backend("import-wofi")
        self.assertEqual(result.returncode, 1)
        self.assertIn("exchange-rates.json", result.stderr)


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

import os
from pathlib import Path

from backend.paths import resolve_paths
from tests.support import LauncherTestCase


class PathsTests(LauncherTestCase):
    def test_every_location_follows_the_xdg_variables(self):
        paths = resolve_paths()
        for name in ("exchange-rates.json", "files.index", "files-roots.json", "files.lock", "repositories.json"):
            self.assertIn(self.cache / name, vars(paths).values())
        for name in ("submenu-usage.json", "path-history.json", "history.lock", "import.json", "import.lock"):
            self.assertIn(self.state / name, vars(paths).values())
        self.assertEqual(paths.search_roots, self.config / "quickshell-launcher/search-roots")
        self.assertEqual(paths.wofi_search_roots, self.config / "wofi/search-roots")
        self.assertEqual(paths.clipboard_db, self.home / ".clipboard.sqlite")
        self.assertEqual(paths.desktop_recents, self.data / "recently-used.xbel")
        self.assertEqual((paths.wofi_cache, paths.wofi_state), (self.wofi_cache, self.wofi_state))
        self.assertEqual(paths.screenshot_script, self.config / "hypr/scripts/screenshot.py")
        self.assertEqual(paths.waybar_script, self.config / "hypr/scripts/toggle_waybar.sh")
        self.assertEqual(paths.power_script, self.config / "waybar/scripts/power_action.sh")

    def test_unset_empty_and_relative_variables_use_the_defaults_below_home(self):
        for value in (None, "", "relative"):
            for name in ("CONFIG", "CACHE", "STATE", "DATA"):
                os.environ.pop(f"XDG_{name}_HOME", None)
                if value is not None:
                    os.environ[f"XDG_{name}_HOME"] = value
            with self.subTest(value=value):
                paths = resolve_paths()
                self.assertEqual(paths.cache, self.home / ".cache/quickshell-launcher")
                self.assertEqual(paths.state, self.home / ".local/state/quickshell-launcher")
                self.assertEqual(paths.search_roots, self.home / ".config/quickshell-launcher/search-roots")
                self.assertEqual(paths.desktop_recents, self.home / ".local/share/recently-used.xbel")

    def test_directories_shared_with_wofi_are_recognised_through_links(self):
        self.wofi_state.mkdir(parents=True)
        paths = resolve_paths()
        self.assertFalse(paths.shared_with_wofi(self.state))
        self.assertFalse(paths.shared_with_wofi(self.cache))
        self.assertTrue(paths.shared_with_wofi(self.wofi_state))
        self.assertTrue(paths.shared_with_wofi(self.wofi_cache / "below"))
        self.assertTrue(paths.shared_with_wofi(self.root / "state"))
        self.state.symlink_to(self.wofi_state)
        self.assertTrue(paths.shared_with_wofi(self.state))
        self.assertFalse(paths.shared_with_wofi(self.cache))
        paths.require_own_directory(self.cache)
        with self.assertRaisesRegex(OSError, str(self.state)):
            paths.require_own_directory(self.state)

    def test_locations_are_resolved_at_call_time_and_cannot_be_changed(self):
        before = resolve_paths()
        os.environ["HOME"] = "/somewhere/else"
        self.assertEqual(resolve_paths().clipboard_db, Path("/somewhere/else/.clipboard.sqlite"))
        self.assertEqual(before.clipboard_db, self.home / ".clipboard.sqlite")
        with self.assertRaises(AttributeError):
            before.home = Path("/")

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.support import PROJECT, LauncherTestCase, desktop_entry, read_line, wait_until, write_executable


# GLib keeps the data directories it saw first, so every test asks a new process.
LIST = """
import json
from backend import apps
print(json.dumps(apps.list_applications()))
"""
# The machine's own Flatpak applications are always searched as well.
INSTALLED_FLATPAKS = {path.name for path in Path("/var/lib/flatpak/exports/share/applications").glob("*.desktop")}
LAUNCH = """
import os
from backend.apps import Gio, launch_application
app = Gio.DesktopAppInfo.new_from_filename(os.environ['DESKTOP_FILE'])
assert launch_application(app, None)
"""
FAKE_EXECUTABLE = f"""#!{sys.executable} -B
import json
import os
from pathlib import Path
import sys
Path(os.environ['LAUNCH_CAPTURE']).write_text(json.dumps({{
    'program': Path(sys.argv[0]).name,
    'args': sys.argv[1:],
    'cwd': os.getcwd(),
}}))
"""


def run_python(code, **options):
    return subprocess.run([sys.executable, "-B", "-c", code], cwd=PROJECT, capture_output=True,
                          text=True, timeout=15, **options)


class ApplicationListTests(LauncherTestCase):
    def setUp(self):
        super().setUp()
        self.system = self.root / "system"
        os.environ["XDG_DATA_DIRS"] = str(self.system)

    def listed(self):
        result = run_python(LIST)
        self.assertEqual(result.returncode, 0, result.stderr)
        return {row[0]: row[1:] for row in json.loads(result.stdout) if row[0] not in INSTALLED_FLATPAKS}

    def test_visible_entries_with_name_description_and_icon(self):
        desktop_entry(self.system, "editor", title="Text Editor",
                      extra="Exec=true\nComment=Edits text\nIcon=text-editor\n")
        desktop_entry(self.system, "tool", extra="Exec=true\nIcon=/opt/tool/My icon.png\n")
        desktop_entry(self.system, "dotted", extra="Exec=true\nIcon=.dotted\n")
        desktop_entry(self.system, "plain")
        desktop_entry(self.system, "hidden", extra="Exec=true\nNoDisplay=true\n")
        desktop_entry(self.system, "deleted", extra="Exec=true\nHidden=true\n")
        self.assertEqual(self.listed(), {
            "editor.desktop": ["Text Editor", "Edits text", "text-editor"],
            "tool.desktop": ["tool", "", "/opt/tool/My icon.png"],
            "dotted.desktop": ["dotted", "", ".dotted"],
            "plain.desktop": ["plain", "", ""],
        })

    def test_flatpak_exports_are_searched_without_being_configured(self):
        desktop_entry(self.home / ".local/share/flatpak/exports/share", "org.example.Flat")
        desktop_entry(self.system, "native")
        self.assertEqual(set(self.listed()) & {"org.example.Flat.desktop", "native.desktop"},
                         {"org.example.Flat.desktop", "native.desktop"})
        del os.environ["XDG_DATA_DIRS"]
        self.assertIn("org.example.Flat.desktop", self.listed())

    def test_flatpak_directories_are_added_once_and_before_the_defaults(self):
        show = "import os; from backend import apps; print(os.environ['XDG_DATA_DIRS'])"
        flatpak = f"{self.home}/.local/share/flatpak/exports/share"
        self.assertEqual(run_python(show).stdout.strip(),
                         f"{flatpak}:/var/lib/flatpak/exports/share:{self.system}")
        os.environ["XDG_DATA_DIRS"] = f"/usr/share:{flatpak}/:/var/lib/flatpak/exports/share"
        self.assertEqual(run_python(show).stdout.strip(), os.environ["XDG_DATA_DIRS"])
        del os.environ["XDG_DATA_DIRS"]
        self.assertEqual(run_python(show).stdout.strip(),
                         f"{flatpak}:/var/lib/flatpak/exports/share:/usr/local/share:/usr/share")

    def test_empty_and_relative_data_directories_are_ignored(self):
        working = self.root / "working"
        desktop_entry(working, "decoy")
        desktop_entry(working / "rel", "decoy")
        desktop_entry(self.system, "native")
        flatpak = f"{self.home}/.local/share/flatpak/exports/share:/var/lib/flatpak/exports/share"
        defaults = "/usr/local/share:/usr/share"
        for value, kept in ((":", defaults), ("rel", defaults), (f"{self.system}:", str(self.system)),
                            (f"rel:{self.system}:.", str(self.system))):
            with self.subTest(value=value):
                result = subprocess.run([sys.executable, "-B", "-c", LIST + "import os\n"
                                         "print(os.environ['XDG_DATA_DIRS'])"], cwd=working, capture_output=True,
                                        text=True, timeout=15, env={**os.environ, "XDG_DATA_DIRS": value,
                                                                    "PYTHONPATH": str(PROJECT)})
                self.assertEqual(result.returncode, 0, result.stderr)
                rows, directories = result.stdout.splitlines()
                names = {row[0] for row in json.loads(rows)}
                self.assertNotIn("decoy.desktop", names)
                self.assertEqual("native.desktop" in names, kept == str(self.system))
                self.assertEqual(directories, f"{flatpak}:{kept}")

    def test_list_follows_installed_and_removed_entries_of_a_running_process(self):
        removed = desktop_entry(self.system, "removed")
        process = subprocess.Popen([sys.executable, "-B", "-c", """
import json, sys
from backend import apps
for line in sys.stdin:
    print(json.dumps([row[0] for row in apps.list_applications()]), flush=True)
"""], cwd=PROJECT, bufsize=0, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait, 5)
        self.addCleanup(process.kill)
        self.addCleanup(process.stdin.close)

        def listed():
            process.stdin.write(b"list\n")
            return [name for name in json.loads(read_line(process.stdout)) if name not in INSTALLED_FLATPAKS]

        self.assertEqual(listed(), ["removed.desktop"])
        desktop_entry(self.system, "added")
        removed.unlink()
        wait_until(lambda: listed() == ["added.desktop"], message="the list still shows the old entries")

    def test_removed_application_reports_an_error(self):
        result = run_python("from backend import apps; apps.find_application('gone.desktop')")
        self.assertIn("ValueError: This application is no longer installed; reopen to refresh", result.stderr)


class TerminalLaunchTests(LauncherTestCase):
    """The cases of test_wofi_terminal.py, against backend.apps."""

    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory(prefix="launcher terminal % ")
        self.addCleanup(directory.cleanup)
        self.programs = Path(directory.name)
        self.result = self.programs / "capture.json"
        self.desktop = self.programs / "probe.desktop"
        for name in ("kitty", "konsole", "other terminal", "probe-app", "btop"):
            write_executable(self.programs / name, FAKE_EXECUTABLE)
        os.environ.update(PATH=str(self.programs), LAUNCH_CAPTURE=str(self.result), DESKTOP_FILE=str(self.desktop))

    def entry(self, *, command="probe-app", terminal=True, extra=""):
        self.desktop.write_text(
            "[Desktop Entry]\nType=Application\nName=Probe App\n"
            "Icon=utilities-terminal\n"
            f"Exec={command}\nTerminal={'true' if terminal else 'false'}\n{extra}"
        )

    def launch(self):
        result = run_python(LAUNCH)
        self.assertEqual(result.returncode, 0, result.stderr)

        def captured():
            try:
                return json.loads(self.result.read_text())
            except (FileNotFoundError, json.JSONDecodeError):
                return None
        return wait_until(captured, message="Gio did not invoke the fake executable")

    def test_terminal_app_defaults_to_kitty_even_with_konsole_installed(self):
        self.entry(command='probe-app --label "two words"')
        launch = self.launch()
        self.assertEqual(launch["program"], "kitty")
        self.assertEqual(launch["args"], ["-e", "probe-app", "--label", "two words"])

    def test_terminal_environment_supports_quoted_executable_and_arguments(self):
        os.environ["TERMINAL"] = '"other terminal" --title "10% done"'
        self.entry()
        launch = self.launch()
        self.assertEqual(launch["program"], "other terminal")
        self.assertEqual(launch["args"], ["--title", "10% done", "-e", "probe-app"])

    def test_nonterminal_app_launch_is_unchanged(self):
        os.environ["TERMINAL"] = "missing-terminal"
        self.entry(command='probe-app --label "two words"', terminal=False)
        launch = self.launch()
        self.assertEqual(launch["program"], "probe-app")
        self.assertEqual(launch["args"], ["--label", "two words"])

    def test_desktop_working_directory_is_preserved(self):
        working_directory = self.programs / "working directory"
        working_directory.mkdir()
        self.entry(extra=f"Path={working_directory}\n")
        self.assertEqual(self.launch()["cwd"], str(working_directory))

    def test_desktop_field_codes_are_expanded_without_shell_execution(self):
        self.entry(command='probe-app %c %k %i %% %%k %f %F %u %U "$(touch sentinel)"')
        launch = self.launch()
        self.assertEqual(launch["args"], ["-e", "probe-app", "Probe App", str(self.desktop),
                                          "--icon", "utilities-terminal", "%", "%k",
                                          "$(touch sentinel)"])
        self.assertFalse((self.programs / "sentinel").exists())
        self.assertFalse((PROJECT / "sentinel").exists())

    def test_terminal_entry_does_not_bypass_wrapper_via_dbus(self):
        self.entry(extra="DBusActivatable=true\n")
        self.assertEqual(self.launch()["program"], "kitty")

    def chosen_launch(self):
        """Return the arguments of Gio's launch(), or None when the entry was spawned instead."""
        result = run_python("""
import json, os
from unittest import mock
from backend.apps import Gio, launch_application
app = Gio.DesktopAppInfo.new_from_filename(os.environ['DESKTOP_FILE'])
with mock.patch.object(Gio.DesktopAppInfo, 'launch', return_value=True) as launch:
    assert launch_application(app, None)
print(json.dumps(launch.call_args and launch.call_args.args))
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_entry_without_a_command_is_activated_over_dbus(self):
        # No session bus exists here, so only the choice of the way to start it is proven.
        self.desktop.write_text("[Desktop Entry]\nType=Application\nName=Probe App\nDBusActivatable=true\n")
        self.assertEqual(self.chosen_launch(), [[], None])

    def test_activatable_entry_with_a_command_is_still_spawned(self):
        self.entry(terminal=False, extra="DBusActivatable=true\n")
        self.assertIsNone(self.chosen_launch())
        self.assertEqual(wait_until(lambda: self.result.exists() and self.result.read_text()
                                    and json.loads(self.result.read_text()))["program"], "probe-app")

    def test_blank_terminal_preference_reports_error(self):
        os.environ["TERMINAL"] = "   "
        self.entry()
        result = run_python(LAUNCH)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("TERMINAL must name a terminal executable", result.stderr)
        self.assertFalse(self.result.exists())

    @unittest.skipUnless(Path("/usr/share/applications/btop.desktop").exists(), "btop is not installed")
    def test_installed_btop_entry_uses_kitty(self):
        os.environ["DESKTOP_FILE"] = "/usr/share/applications/btop.desktop"
        os.environ["TERMINAL"] = "kitty"
        launch = self.launch()
        self.assertEqual(launch["program"], "kitty")
        self.assertEqual(launch["args"], ["-e", "btop"])

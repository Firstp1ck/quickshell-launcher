import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from backend.openers import terminal_command
from tests.support import (PROJECT, LauncherTestCase, desktop_entry, read_line, wait_until, write_executable,
                           write_text)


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
        del os.environ["TERMINAL"]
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


class OpenRepositoryTests(LauncherTestCase):
    """Repositories open in the user's editor. Every test asks a new process, because GLib keeps what it saw first."""

    def setUp(self):
        super().setUp()
        self.repository = self.root / "repos/a project"
        self.repository.mkdir()
        self.system = self.root / "system"
        os.environ["XDG_DATA_DIRS"] = str(self.system)
        self.use_live_actions("kitty", "nvim", "emacs", "emacsclient", "writer")
        desktop_entry(self.system, "nvim", extra="Exec=nvim %F\nTerminal=true\nMimeType=text/plain;\n")
        desktop_entry(self.system, "emacs", extra="Exec=emacs %F\nTerminal=false\n")
        desktop_entry(self.system, "writer", extra="Exec=writer --new %F\nMimeType=text/plain;\n")

    def open(self, before=""):
        return run_python(f"{before}\nfrom backend.actions import actions_from_environment\n"
                          f"actions_from_environment().open_repository({str(self.repository)!r})")

    def check(self, program, arguments, cwd=None):
        result = self.open()
        self.assertEqual(result.returncode, 0, result.stderr)
        started, = self.captured()
        self.assertEqual((started["program"], started["args"]), (program, arguments))
        if cwd:
            self.assertEqual(started["cwd"], str(cwd))

    def prefer(self, name):
        write_text(self.config / "mimeapps.list", f"[Default Applications]\ntext/plain={name}.desktop\n")

    def test_the_editor_runs_in_the_terminal(self):
        os.environ.update(TERMINAL="kitty --title code", EDITOR="nvim -R")
        self.check("kitty", ["--title", "code", "-e", "nvim", "-R", "."], self.repository)

    def test_visual_comes_before_editor_and_a_graphical_one_needs_no_terminal(self):
        os.environ["VISUAL"] = "emacs"
        self.check("emacs", [str(self.repository)], self.repository)

    def test_a_graphical_editor_can_be_told_to_stay_in_the_terminal(self):
        os.environ["VISUAL"] = "emacs -nw"
        self.check("kitty", ["-e", "emacs", "-nw", "."], self.repository)

    def test_emacsclient_can_be_told_to_stay_in_the_terminal(self):
        desktop_entry(self.system, "emacsclient", extra="Exec=emacsclient -c %F\nTerminal=false\n")
        os.environ["VISUAL"] = "emacsclient -t"
        self.check("kitty", ["-e", "emacsclient", "-t", "."], self.repository)

    def test_a_missing_terminal_is_named_for_a_default_editor_too(self):
        del os.environ["EDITOR"]
        self.prefer("nvim")
        os.environ["TERMINAL"] = "gone --fast"
        self.assertIn("ValueError: gone, the terminal in TERMINAL, is missing or not executable", self.open().stderr)

    def test_without_a_variable_the_default_text_editor_opens_the_directory(self):
        os.environ.update(VISUAL="", EDITOR=" ")
        self.prefer("writer")
        self.check("writer", ["--new", str(self.repository)])

    def test_a_default_text_editor_for_the_terminal_runs_in_it(self):
        del os.environ["EDITOR"]
        self.prefer("nvim")
        self.check("kitty", ["-e", "nvim", str(self.repository)], self.repository)

    def test_a_missing_editor_is_named_and_starts_nothing(self):
        os.environ["EDITOR"] = "gone --fast"
        self.assertIn("ValueError: gone, the editor in EDITOR, is missing or not executable", self.open().stderr)
        del os.environ["EDITOR"]
        none = "from backend.apps import Gio\nGio.AppInfo.get_default_for_type = lambda *arguments: None"
        self.assertIn("ValueError: No text editor was found; set VISUAL or EDITOR to yours", self.open(none).stderr)
        self.assertEqual(list(self.capture.iterdir()), [])

    def test_the_default_editor_is_recorded_by_its_entry(self):
        del os.environ["EDITOR"]
        self.prefer("writer")
        os.environ["LAUNCHER_ACTIONS"] = f"record:{self.intents_file}"
        self.assertEqual(self.open().returncode, 0)
        intent, = self.intents()
        self.assertEqual((intent["action"], intent["path"], intent["id"]),
                         ("open-repository", str(self.repository), "writer.desktop"))


class TerminalCommandTests(LauncherTestCase):
    def test_the_first_installed_terminal_is_taken_without_the_variable(self):
        del os.environ["TERMINAL"]
        empty = self.root / "empty"
        empty.mkdir()
        os.environ["PATH"] = str(empty)
        with self.assertRaisesRegex(ValueError, "No terminal was found; set TERMINAL to yours"):
            terminal_command()
        for name, option in (("mate-terminal", "-x"), ("gnome-terminal", "--"), ("konsole", "-e"), ("kitty", "-e"),
                             ("x-terminal-emulator", "-e"), ("xdg-terminal-exec", "-e")):
            write_executable(empty / name)
            self.assertEqual(terminal_command(), [name, option])
        os.environ["TERMINAL"] = f"{empty}/gnome-terminal --wait"
        self.assertEqual(terminal_command(), [f"{empty}/gnome-terminal", "--wait", "--"])

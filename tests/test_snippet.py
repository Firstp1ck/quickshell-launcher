"""hypr/launcher.lua and the lines of docs/integration.md that load it, against a stand-in for Hyprland's `hl`."""

import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from tests.support import PROJECT, write_executable, write_text

LUA = shutil.which("lua")
SNIPPET = (PROJECT / "hypr/launcher.lua").read_text()
GUIDE = (PROJECT / "docs/integration.md").read_text()
# The guide's checkout, below the home directory.
CHECKOUT = "quickshell-launcher"

# Runs the file in arg[1], presses the bound key on the monitor arg[2] and logs in. Prints one line per event.
STAND_IN = r"""
local press, login
hl = {
    bind = function(keys, action) press = action; print("bind " .. keys) end,
    exec_cmd = function(command) print("exec " .. command) end,
    layer_rule = function(rule) print("namespace " .. rule.match.namespace) end,
    get_monitor_at_cursor = function() return arg[2] and { name = arg[2] } end,
    on = function(event, action) assert(event == "hyprland.start"); login = action end,
    notification = { create = function(options)
        assert(type(options.text) == "string" and type(options.timeout) == "number")
        print("notification " .. options.text:gsub("\n", " "))
    end },
}
dofile(arg[1])
print("loaded")
if press then press(); login() end
"""

RECORDER = '#!/usr/bin/env python3\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n'


def guide_block(mark):
    [block] = [block for block in re.findall(r"```lua\n(.*?)```", GUIDE, re.S) if mark in block]
    return block


@unittest.skipIf(LUA is None, "missing tool: lua")
class SnippetTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="snippet-test-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def checkout(self, path):
        """Put the snippet and a command that prints its arguments into a checkout at this path."""
        write_text(path / "hypr/launcher.lua", SNIPPET)
        write_executable(path / "bin/quickshell-launcher", RECORDER)
        return path

    def play(self, configuration, *monitor, home=None, **variables):
        file = write_text(self.root / "configuration.lua", configuration)
        done = subprocess.run([LUA, "-", file, *monitor], input=STAND_IN, capture_output=True, text=True, timeout=10,
                              env={"PATH": "/usr/bin:/bin", "HOME": str(home or self.root), **variables})
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout.splitlines()

    def called(self, lines):
        """Run what Hyprland would hand to the shell and return the arguments each command received."""
        return [json.loads(subprocess.run(["sh", "-c", "sleep() { :; }; " + line.removeprefix("exec ")], check=True,
                                          timeout=10, capture_output=True, text=True).stdout)
                for line in lines if line.startswith("exec ")]

    def test_the_shell_gets_every_name_whole(self):
        checkout = self.checkout(self.root / "it's $HOME; a \"checkout\"")
        loading = f"dofile([==[{checkout}/hypr/launcher.lua]==])"
        for monitor in ("DP-1", "it's", "'; echo no; '", "-h", None):
            with self.subTest(monitor):
                lines = self.play(loading, *([monitor] if monitor else []))
                self.assertEqual(self.called(lines), [["toggle", monitor or ""], ["start"], ["refresh-data"]])

    def test_only_the_launcher_is_dimmed(self):
        checkout = self.checkout(self.root / "checkout")
        self.assertIn("namespace ^quickshell-launcher$", self.play(f'dofile("{checkout}/hypr/launcher.lua")'))

    def test_the_lines_of_the_guide_run_the_checkout_they_name(self):
        # Pasted as they are, on a machine where the checkout is somewhere else than the author's.
        self.checkout(self.root / "home" / CHECKOUT)
        lines = self.play(guide_block("launcher_checkout"), "DP-1", home=self.root / "home")
        self.assertEqual(lines[0], "bind SUPER + ALT + SPACE")
        self.assertEqual(self.called(lines), [["toggle", "DP-1"], ["start"], ["refresh-data"]])

    def test_a_missing_checkout_only_gives_a_hint(self):
        [hint, loaded] = self.play(guide_block("launcher_checkout"), home=self.root / "empty")
        self.assertRegex(hint, f"^notification .*empty/{CHECKOUT}/hypr/launcher.lua")
        self.assertEqual(loaded, "loaded")

    def test_a_configuration_chooses_the_keys_without_a_change_to_the_file(self):
        self.checkout(self.root / "home" / CHECKOUT)
        lines = self.play(guide_block("keys =") + guide_block("launcher_checkout"), home=self.root / "home")
        self.assertEqual(lines[0], "bind SUPER + SPACE")

    def test_a_configuration_can_name_another_checkout(self):
        self.checkout(self.root / "home" / CHECKOUT)
        other = self.checkout(self.root / "other")
        (self.root / "home" / CHECKOUT / "bin/quickshell-launcher").unlink()
        lines = self.play(f'QUICKSHELL_LAUNCHER = {{ repository = "{other}" }}\n' + guide_block("launcher_checkout"),
                          "DP-1", home=self.root / "home")
        self.assertEqual(self.called(lines)[0], ["toggle", "DP-1"])

    def test_the_lines_for_the_appimage_run_the_installed_command(self):
        # --install leaves the command in ~/.local/bin and this file deep below ~/.local/share. The copy of the
        # command beside the file must not run: only the installed one sets up the bundled programs.
        home = self.root / "home"
        write_executable(home / ".local/bin/quickshell-launcher", RECORDER)
        # --install uses XDG_DATA_HOME only when it is an absolute path.
        for variables, data in (({}, home / ".local/share"), ({"XDG_DATA_HOME": "relative"}, home / ".local/share"),
                                ({"XDG_DATA_HOME": str(self.root / "data")}, self.root / "data")):
            with self.subTest(variables):
                file = write_text(data / "quickshell-launcher/app/usr/share/quickshell-launcher/hypr/launcher.lua", SNIPPET)
                lines = self.play(guide_block("launcher_data"), "DP-1", home=home, **variables)
                self.assertEqual(self.called(lines), [["toggle", "DP-1"], ["start"], ["refresh-data"]])
                self.assertIn(f"exec '{home}/.local/bin/quickshell-launcher' start", lines)
                file.unlink()

    def test_a_file_loaded_by_a_relative_path_says_what_to_do(self):
        self.checkout(self.root / "home" / CHECKOUT)
        configuration = ('local loaded, problem = pcall(dofile, "hypr/launcher.lua")\n'
                         'print(loaded, problem)\n')
        file = write_text(self.root / "configuration.lua", configuration)
        done = subprocess.run([LUA, "-", file], input=STAND_IN, capture_output=True, text=True, timeout=10,
                              cwd=self.root / "home" / CHECKOUT)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout.splitlines()[0], "^false\t.*absolute path, or set QUICKSHELL_LAUNCHER.repository")


if __name__ == "__main__":
    unittest.main()

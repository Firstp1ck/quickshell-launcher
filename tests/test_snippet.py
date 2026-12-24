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
REPOSITORY = re.search(r'^local repository = "(.+)"$', SNIPPET, re.M)[1]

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


@unittest.skipIf(LUA is None, "missing tool: lua")
class SnippetTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="snippet-test-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def play(self, configuration, *monitor):
        file = write_text(self.root / "configuration.lua", configuration)
        done = subprocess.run([LUA, "-", file, *monitor], input=STAND_IN, capture_output=True, text=True, timeout=10)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout.splitlines()

    def commands(self, lines):
        return [line.removeprefix("exec ") for line in lines if line.startswith("exec ")]

    def test_the_shell_gets_every_name_whole(self):
        checkout = self.root / "it's $HOME; a \"checkout\""
        write_executable(checkout / "bin/quickshell-launcher",
                         '#!/usr/bin/env python3\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n')
        # The path stands in a Lua string there.
        snippet = SNIPPET.replace(REPOSITORY, str(checkout).replace('"', '\\"'))
        for monitor in ("DP-1", "it's", "'; echo no; '", "-h", None):
            with self.subTest(monitor):
                called = [json.loads(subprocess.run(["sh", "-c", "sleep() { :; }; " + command], check=True, timeout=10,
                                                    capture_output=True, text=True).stdout)
                          for command in self.commands(self.play(snippet, *([monitor] if monitor else [])))]
                self.assertEqual(called, [["toggle", monitor or ""], ["start"], ["refresh-data"]])

    def test_only_the_launcher_is_dimmed(self):
        self.assertIn("namespace ^quickshell-launcher$", self.play(SNIPPET))

    def loading_lines(self, path):
        [block] = [block for block in re.findall(r"```lua\n(.*?)```", GUIDE, re.S) if "dofile" in block]
        self.assertEqual(block.count(f"{REPOSITORY}/hypr/launcher.lua"), 1)
        return block.replace(f"{REPOSITORY}/hypr/launcher.lua", str(path))

    def test_a_missing_checkout_only_gives_a_hint(self):
        [hint, loaded] = self.play(self.loading_lines(self.root / "missing.lua"))
        self.assertRegex(hint, "^notification .*missing.lua")
        self.assertEqual(loaded, "loaded")
        self.assertEqual(self.play(self.loading_lines(PROJECT / "hypr/launcher.lua"))[0], "bind SUPER + ALT + SPACE")

    def test_a_configuration_chooses_the_keys_and_the_checkout_without_a_change_to_the_file(self):
        checkout = self.root / "elsewhere"
        [chosen] = [block for block in re.findall(r"```lua\n(.*?)```", GUIDE, re.S) if "keys =" in block]
        chosen = chosen.replace("}", f', repository = "{checkout}" }}')
        lines = self.play(chosen + self.loading_lines(PROJECT / "hypr/launcher.lua"), "DP-1")
        self.assertEqual(lines[0], "bind SUPER + SPACE")
        self.assertEqual(self.commands(lines)[0], f"'{checkout}/bin/quickshell-launcher' toggle 'DP-1'")


if __name__ == "__main__":
    unittest.main()

"""The real launcher under a real Hyprland, started only through bin/quickshell-launcher.

The trace of the helper (LAUNCHER_TRACE) says which query was answered, the recorded intents say what an
activation would have done, and Hyprland says what is on screen. Clicks are not covered: no virtual pointer
tool is installed.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest

from backend.engine import CURRENCIES, repository_path_allowed
from tests.nested import session as nested
from tests.support import (PROJECT, clipboard_database, desktop_entry, file_index, rate_cache, wait_until,
                           write_executable, write_text)
from tests.support.helper import HELD_PROGRAM

LAUNCHER = PROJECT / "bin/quickshell-launcher"
CONFIG = PROJECT / "quickshell/launcher/shell.qml"
FIXTURES = Path(__file__).with_name("fixtures")
SMOKE = Path(__file__).with_name("smoke.qml")
MISSING = nested.missing_tools() + [tool for tool in ("fd", "fzf") if shutil.which(tool) is None]

NAMESPACE = "quickshell-launcher"
OUTPUT = "WAYLAND-1"
BACKGROUND = bytes.fromhex("405060")  # tests/nested/hyprland.lua
FILE_ICON, THEME_ICON = bytes.fromhex("e08a1b"), bytes.fromhex("1be08a")
CANARY = "canary5d1e secret from the clipboard"
MENUS = ("files", "web", "conversions", "calculator", "clipboard", "repos", "quick-actions")


class Picture:
    """The pixels of one output."""

    def __init__(self, path):
        header, size, depth, self.pixels = path.read_bytes().split(b"\n", 3)
        assert (header, depth) == (b"P6", b"255"), (header, depth)
        self.width, self.height = map(int, size.split())

    def at(self, x, y):
        start = 3 * (y * self.width + x)
        return self.pixels[start:start + 3]

    def colors(self):
        return {self.pixels[at:at + 3] for at in range(0, len(self.pixels), 3)}


@unittest.skipIf(MISSING, "missing tools: " + ", ".join(MISSING))
class LiveTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = nested.NestedSession.start(environment={"LC_ALL": "C.UTF-8", "LANGUAGE": "en"})
        cls.addClassCleanup(cls.end_session)
        cls.home = cls.session.home
        cls.intents_file = cls.home / "intents.jsonl"
        cls.trace_file = cls.home / "trace.jsonl"

    @classmethod
    def end_session(cls):
        cls.session.stop()
        if left := cls.session.processes():
            raise AssertionError(f"processes left: {left}")
        cls.session.remove()

    def setUp(self):
        self.clear_home()
        self.build_home()
        self.environment = {
            "PATH": f"{self.home / 'bin'}:{os.environ['PATH']}",
            # Without the Flatpak directory, which the launcher has to add.
            "XDG_DATA_DIRS": str(self.home / "system"),
            "LAUNCHER_ACTIONS": f"record:{self.intents_file}",
            "LAUNCHER_TRACE": str(self.trace_file),
            "LAUNCHER_OFFLINE": "1",
            "LAUNCHER_REPO_ROOT": str(self.home / "repos"),
        }
        self.addCleanup(self.end_launcher)

    def clear_home(self):
        # The compositors of the session, and a launcher that is still ending, write their shader
        # caches at any time; removing those while they are written fails.
        entries = [entry for entry in self.home.iterdir() if entry.name != ".cache"]
        if (cache := self.home / ".cache").is_dir():
            entries += [entry for entry in cache.iterdir() if not entry.name.startswith("mesa_shader_cache")]
        for entry in entries:
            shutil.rmtree(entry) if entry.is_dir() else entry.unlink()

    def build_home(self):
        system = self.home / "system"
        icon = self.home / "icons with space/#1.svg"  # Not valid in a URL as it is.
        icon.parent.mkdir()
        shutil.copy(FIXTURES / "file-icon.svg", icon)
        # The Flatpak applications of the computer appear as well, so the names are ones that none of them has.
        desktop_entry(system, "alpha", title="Qxalpha Editor", extra=f"Exec=true\nComment=Edits text\nIcon={icon}\n")
        desktop_entry(system, "beta", title="Qxbeta Monitor", extra="Exec=true\nTerminal=true\nComment=In a terminal\n")
        desktop_entry(system, "gamma", title="Zzgamma Notes")
        flatpak = self.home / ".local/share/flatpak/exports/share"
        desktop_entry(flatpak, "org.example.Delta", title="Qxdelta Flatpak", extra="Exec=true\nIcon=org.example.Delta\n")
        for source, target in (("index.theme", system / "icons/hicolor/index.theme"),
                               ("theme-icon.svg", flatpak / "icons/hicolor/scalable/apps/org.example.Delta.svg")):
            target.parent.mkdir(parents=True)
            shutil.copy(FIXTURES / source, target)

        self.documents = self.home / "documents"
        files = [write_text(self.documents / name, name) for name in ("report.txt", "holiday.txt", "sub/budget.txt")]
        write_text(self.home / ".config/quickshell-launcher/search-roots", f"{self.documents}\n")
        cache = self.home / ".cache/quickshell-launcher"
        file_index(cache, files, [self.documents])
        write_text(cache / "exchange-rates.json", json.dumps(rate_cache(CURRENCIES)))
        clipboard_database(self.home / ".clipboard.sqlite", ["first entry", CANARY, "last entry"])

    def end_launcher(self):
        self.launcher("stop")
        self.wait(lambda: not self.helpers(), "the helper did not end")

    # The launcher from outside

    def launcher(self, *arguments, check=True):
        return self.session.run([LAUNCHER, *arguments], environment=self.environment, check=check)

    def state(self):
        # The question an IPC client asks; it starts nothing.
        return self.session.run(["qs", "ipc", "-p", CONFIG, "call", "launcher", "state"]).stdout.strip()

    def log(self):
        return self.session.run(["qs", "log", "-p", CONFIG]).stdout

    def wait(self, probe, message, timeout=10):
        try:
            return wait_until(probe, timeout, message)
        except AssertionError as error:
            shot = self.evidence("failure-" + self.id().rsplit(".", 1)[1])
            raise AssertionError(f"{message}; last trace lines {self.trace()[-6:]}, intents {self.intents()}, "
                                 f"screenshot {shot}, log:\n{self.log()}") from error

    def layers(self):
        return self.session.find_layers(NAMESPACE)

    def instances(self):
        return self.pids("qs .*quickshell/launcher/shell.qml")

    def helpers(self):
        return self.pids("^[^ ]*python3 .*-m backend.helper$")

    def pids(self, pattern):
        # Not the commands of these tests, such as "qs ipc …".
        found = self.session.run(["pgrep", "-af", pattern]).stdout.splitlines()
        return [int(line.split()[0]) for line in found if " ipc " not in line and " log " not in line]

    def evidence(self, name, output=None):
        """Keep a screenshot when a folder for them is given."""
        folder = os.environ.get("LAUNCHER_EVIDENCE")
        if not folder:
            return None
        Path(folder).mkdir(parents=True, exist_ok=True)
        return self.session.screenshot(Path(folder) / f"{name}.png", output)

    def picture(self, output=OUTPUT):
        return Picture(self.session.screenshot(self.session.directory / "out/picture.ppm", output))

    # What the helper saw and did

    def read_lines(self, path):
        # The last line may still be on its way.
        text = path.read_text() if path.exists() else ""
        return [json.loads(line) for line in text[:text.rfind("\n") + 1].splitlines()]

    def intents(self):
        return self.read_lines(self.intents_file)

    def trace(self):
        return self.read_lines(self.trace_file)

    def requests(self, *operations):
        return [line for line in self.trace() if line.get("op") in operations]

    def question(self):
        """Return (session, generation, mode) of the newest opening or query."""
        newest = self.requests("open", "query")[-1]
        return newest["session"], newest.get("gen", 0), newest.get("mode", "main")

    def answer(self):
        """Return the number of rows that answered the newest question, or None."""
        session, generation, _ = self.question()
        return next((line["rows"] for line in self.trace() if line.get("event") == "rows"
                     and (line["session"], line["gen"]) == (session, generation)), None)

    def settle(self, mode, generation=0):
        """Wait until the window shows the answer of this mode; return its number of rows."""
        def answered():
            _, newest, current = self.question()
            return current == mode and newest >= generation and self.answer()
        rows = self.wait(answered, f"no answer for {mode}, generation {generation}")
        # The answer is in the pipe before these calls are in the socket, so the window has read it after them.
        for _ in range(2):
            self.state()
        return rows

    # The user

    def open_launcher(self, *command):
        openings = len(self.requests("open"))
        self.launcher(*(command or ("toggle",)))
        self.wait(self.layers, "no window appeared")
        self.wait(lambda: len(self.requests("open")) > openings, "the helper was not told")
        return self.settle("main")

    def type(self, text):
        _, generation, mode = self.question()
        self.session.type_text(text)
        return self.settle(mode, generation + len(text))

    def enter_menu(self, mode, key="Return"):
        """Open one of the main menus of a fresh home, where they have their first order."""
        self.session.press(*["Down"] * MENUS.index(mode), key)
        return self.settle(mode)

    def wait_closed(self):
        self.wait(lambda: not self.layers(), "the window is still there")
        self.assertEqual(self.state(), "closed")

    def wait_intents(self, count=1):
        return self.wait(lambda: len(self.intents()) >= count and self.intents(), f"no {count} intents")


class WindowTest(LiveTestCase):
    def add_output(self, name="HEADLESS-1080"):
        self.session.add_output(name)
        self.addCleanup(self.session.run, ["hyprctl", "output", "remove", name])
        return name

    def layer_on(self, monitor):
        self.wait(lambda: [layer["monitor"] for layer in self.layers()] == [monitor], f"not only on {monitor}")
        return self.layers()[0]

    def test_toggle_starts_one_instance_and_hides_it_again(self):
        self.assertEqual(self.launcher("status", check=False).returncode, 1)
        self.open_launcher()
        self.assertEqual((len(self.layers()), self.state()), (1, "open"))
        status = self.launcher("status")
        self.assertEqual((status.returncode, status.stdout), (0, "running\n"))
        self.launcher("toggle")
        self.wait_closed()
        self.assertEqual(self.launcher("status").stdout, "running\n")
        self.open_launcher("open")
        self.launcher("close")
        self.wait_closed()
        self.assertEqual((len(self.instances()), len(self.helpers())), (1, 1))

    def fire(self, count):
        commands = [self.session.run_background([LAUNCHER, "toggle"], environment=self.environment)
                    for _ in range(count)]
        self.wait(lambda: all(command.poll() is not None for command in commands), "a toggle does not end", 20)
        self.assertEqual([(command.poll(), command.stderr) for command in commands], [(0, "")] * count)

    def test_two_cold_toggles_start_one_instance(self):
        self.fire(2)
        self.assertEqual((len(self.instances()), len(self.helpers())), (1, 1))
        self.wait_closed()

    def test_ten_toggles_at_once_end_closed_and_leave_one_instance(self):
        for beginning in ("cold", "warm"):
            with self.subTest(beginning):
                self.fire(10)
                self.wait_closed()
                self.assertEqual((len(self.instances()), len(self.helpers())), (1, 1))
        self.open_launcher()
        self.assertEqual(len(self.layers()), 1)

    def test_another_quickshell_application_is_never_addressed(self):
        other = self.session.start_quickshell(SMOKE, "nested-smoke")
        self.addCleanup(other.stop)
        status = self.launcher("status", check=False)
        self.assertEqual((status.returncode, status.stdout), (1, "stopped\n"))
        self.open_launcher()
        self.assertEqual(self.launcher("status").stdout, "running\n")
        self.launcher("toggle")
        self.wait_closed()
        self.launcher("stop")
        self.assertEqual(self.launcher("status", check=False).stdout, "stopped\n")
        self.assertIsNone(other.poll())
        self.assertEqual(len(self.session.find_layers("nested-smoke")), 1)

    def test_size_place_and_dimming(self):
        self.assertEqual(self.picture().at(100, 100), BACKGROUND)
        self.open_launcher()
        layer = self.layer_on(OUTPUT)
        self.assertEqual([layer[key] for key in "xywh"], [660, 290, 600, 500])
        dimmed = self.wait(lambda: (pixel := self.picture().at(100, 100)) != BACKGROUND and pixel, "nothing is dimmed")
        self.assertTrue(all(now < before for now, before in zip(dimmed, BACKGROUND)), dimmed)
        # The corners are rounded: the outermost pixel of the window shows the dimmed background.
        self.assertEqual(self.picture().at(660, 290), dimmed)
        self.evidence("window-main")
        self.launcher("toggle")
        self.wait_closed()
        self.wait(lambda: self.picture().at(100, 100) == BACKGROUND, "still dimmed")

    def test_the_named_monitor_shows_it_and_open_moves_it_with_its_text(self):
        other = self.add_output()
        self.open_launcher("toggle", other)
        layer = self.layer_on(other)
        monitor = next(each for each in self.session.monitors() if each["name"] == other)
        self.assertEqual([layer[key] for key in "xywh"], [monitor["x"] + 660, 290, 600, 500])
        self.evidence("window-second-monitor")
        self.type("Zzgam")
        self.launcher("open", OUTPUT)
        self.layer_on(OUTPUT)
        self.type("ma")
        self.assertEqual(len(self.requests("open")), 1)
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["id"], "gamma.desktop")
        self.wait_closed()
        # An unknown name is no reason to stay away; the compositor decides.
        self.session.move_cursor_to(OUTPUT)
        self.open_launcher("toggle", "NO-SUCH-OUTPUT")
        self.layer_on(OUTPUT)

    def test_a_monitor_that_goes_away_closes_it_and_the_next_opening_is_whole(self):
        other = self.add_output()
        self.open_launcher("toggle", other)
        self.layer_on(other)
        self.session.run(["hyprctl", "output", "remove", other], check=True)
        self.wait_closed()
        self.open_launcher()
        self.assertEqual([self.layer_on(OUTPUT)[key] for key in "xywh"], [660, 290, 600, 500])

    def test_a_small_monitor_gets_a_smaller_window(self):
        other = self.add_output("HEADLESS-SMALL")  # Hyprland remembers the mode for the name.
        self.session.run(["hyprctl", "eval", f'hl.monitor({{ output = "{other}", mode = "480x360@60", '
                          'position = "auto", scale = 1 })'], check=True)
        self.wait(lambda: any(each["width"] == 480 for each in self.session.monitors()), "the mode did not change")
        self.open_launcher("toggle", other)
        self.wait(lambda: [(layer["w"], layer["h"]) for layer in self.layers()] == [(480, 360)], "wrong size")
        self.evidence("window-small-monitor", other)

    def test_the_instance_is_detached_and_stop_leaves_nothing(self):
        self.open_launcher()
        [instance], [helper] = self.instances(), self.helpers()
        groups = self.session.run(["ps", "-o", "sid=", "-p", f"{instance},{helper}"]).stdout.split()
        self.assertEqual(groups[0], str(instance))
        self.launcher("stop")
        self.wait(lambda: not self.instances() and not self.helpers(), "something is left")
        self.assertEqual(self.layers(), [])
        self.assertEqual(self.session.run(["pgrep", "-af", "backend[.]"]).stdout, "")
        # Also when the instance has no chance to say goodbye.
        self.launcher("start")
        self.assertEqual((self.layers(), self.state()), ([], "closed"))
        self.session.run(["kill", "-KILL", *self.instances()], check=True)
        self.wait(lambda: not self.helpers(), "the helper outlived the instance")


class UseTest(LiveTestCase):
    def test_typing_starts_an_application_and_the_next_opening_is_fresh(self):
        everything = self.open_launcher()
        self.assertGreaterEqual(everything, len(MENUS) + 4)
        self.assertEqual(self.type("Qxbeta"), 1)
        self.evidence("main-typed")
        self.session.press("Return")
        [intent] = self.wait_intents()
        self.assertEqual((intent["action"], intent["id"]), ("start-application", "beta.desktop"))
        self.wait_closed()
        # The empty main menu starts with the menus: the first row is one, not Qxbeta Monitor.
        self.assertEqual(self.open_launcher(), everything)
        self.session.press("Return")
        self.settle("files")
        self.assertEqual(len(self.intents()), 1)

    def test_flatpak_application_and_icons(self):
        self.open_launcher()
        self.session.press("Up")  # The last row, so the applications are in view.
        self.wait(lambda: {FILE_ICON, THEME_ICON} <= self.picture().colors(), "an icon is missing")
        self.evidence("applications-with-icons")
        self.assertEqual(self.type("Qxdelta"), 1)
        self.wait(lambda: THEME_ICON in self.picture().colors(), "the Flatpak icon is missing")
        self.evidence("flatpak-application")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["id"], "org.example.Delta.desktop")

    def test_keyboard_through_the_menus(self):
        self.open_launcher()
        self.session.press("Up", "Return")
        self.assertEqual(self.wait_intents()[0]["id"], "gamma.desktop")
        self.wait_closed()

        self.open_launcher()
        self.session.press("Up", "Down", "Down", "Tab")
        self.settle("web")
        self.session.press("Escape")
        self.settle("main")

        # Going back keeps the first order of the menus on screen only until the next answer: web leads now.
        self.session.press("Down", "Down", "Tab")
        self.settle("conversions")
        self.evidence("conversions")
        self.session.press("Return")
        category = self.wait(lambda: self.question()[2].startswith("convert:") and self.question()[2], "no category")
        self.settle(category)
        self.session.press("Escape")
        self.settle("conversions")
        self.session.press("Escape")
        self.settle("main")
        self.assertEqual(self.state(), "open")
        self.session.press("Escape")
        self.wait_closed()
        self.assertEqual(len(self.intents()), 1)

    def repositories(self, *names):
        """Create repositories; the scan skips everything below a directory called tmp, as the home may be."""
        directory = tempfile.TemporaryDirectory(prefix=".repository-test-", dir=PROJECT)
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        if not repository_path_allowed(str(root)):
            self.skipTest(f"the checkout is below a directory that the repository scan excludes: {root}")
        for name in names:
            (root / name / ".git").mkdir(parents=True)
        self.environment["LAUNCHER_REPO_ROOT"] = str(root)
        return root

    def test_files(self):
        self.open_launcher()
        self.enter_menu("files")
        self.assertEqual(self.type("budget"), 1)
        self.evidence("files")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["argv"], ["xdg-open", str(self.documents / "sub/budget.txt")])
        self.wait_closed()

    def test_repositories(self):
        root = self.repositories("one", "two")
        self.open_launcher()
        self.enter_menu("repos")
        self.wait(lambda: self.answer() == 2, "the scan did not end")
        self.settle("repos")
        self.evidence("repositories")
        self.session.press("Down", "Return")
        self.assertEqual(self.wait_intents()[0]["argv"][2], str(root / "two"))

    def test_missing_index_updates_by_itself_and_never_blocks_typing(self):
        shutil.rmtree(self.home / ".cache/quickshell-launcher")
        write_executable(self.home / "bin/fd", HELD_PROGRAM)
        capture = self.home / "capture"
        capture.mkdir()
        hold = capture / "hold-index"
        hold.touch()
        self.addCleanup(hold.unlink, missing_ok=True)
        self.environment["FAKE_CAPTURE"] = str(capture)

        everything = self.open_launcher()
        self.enter_menu("files")
        self.assertEqual(self.type("report"), 1)
        self.evidence("files-building")
        self.session.press("Return")  # On the message, which cannot be selected.
        self.session.press("Escape")
        self.settle("main")
        self.assertEqual(self.type("Qxalpha"), 1)
        self.assertIn("index ", (capture / "fd.log").read_text())
        self.assertFalse((self.home / ".cache/quickshell-launcher/files.index").exists())
        self.session.press("ctrl+a", "Delete")
        self.wait(lambda: self.answer() == everything, "the menus are not back")
        self.settle("main")
        self.enter_menu("files")
        self.assertEqual(self.type("report"), 1)
        _, generation, _ = self.question()
        self.assertEqual(self.requests("activate"), [line for line in self.requests("activate")
                                                     if line["gen"] != generation])
        activations = len(self.requests("activate"))

        hold.unlink()
        self.settle("files", generation + 1)  # Without a key.
        self.evidence("files-after-building")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["argv"], ["xdg-open", str(self.documents / "report.txt")])
        self.assertEqual(len(self.requests("activate")), activations + 1)

    def test_quick_action_runs_after_the_window_is_gone(self):
        self.open_launcher()
        self.enter_menu("quick-actions")
        self.type("color")
        self.evidence("quick-actions")
        self.session.press("Return")
        accepted, command = self.wait_intents(2)
        self.assertEqual(self.layers(), [])
        self.assertEqual((accepted["action"], command["action"]), ("quick-action", "quick-action-command"))
        self.assertEqual(command["argv"][0], "hyprpicker")
        self.assertGreaterEqual(command["ts"] - accepted["ts"], 200_000_000)
        # The window sends `close` after it was hidden.
        self.assertLess(self.requests("close")[-1]["ts"], command["ts"])

    def test_clipboard_text_leaves_no_trace(self):
        self.open_launcher()
        self.enter_menu("clipboard")
        self.assertEqual(self.type(CANARY.split()[0]), 1)
        self.evidence("clipboard")
        self.session.press("Return")
        [intent] = self.wait_intents()
        self.assertEqual(intent["sha256"], hashlib.sha256(CANARY.encode()).hexdigest())
        self.wait_closed()
        self.open_launcher()
        self.launcher("close")
        self.wait_closed()
        self.assertNotIn(CANARY.split()[0], self.log())
        self.launcher("stop")

        searched = set()
        for path in self.session.directory.rglob("*"):
            if path.is_file() and not path.is_symlink() and path != self.home / ".clipboard.sqlite":
                searched.add(path.name)
                self.assertNotIn(CANARY.split()[0].encode(), path.read_bytes(), path)
        self.assertLessEqual({"intents.jsonl", "trace.jsonl", "submenu-usage.json", "log.log", "log.qslog"}, searched)


class HelperLossTest(LiveTestCase):
    def one_new_helper(self, old, timeout=8):
        """Wait for the next helper and see that there never are two; return the seconds it took."""
        begin = time.monotonic()

        def replaced():
            found = self.helpers()
            self.assertLessEqual(len(found), 1)
            return found and found != old
        self.wait(replaced, "no new helper", timeout)
        return time.monotonic() - begin

    def kill_helper(self):
        old = self.helpers()
        self.assertEqual(len(old), 1)
        self.session.run(["kill", "-KILL", *old], check=True)
        return old

    def test_killed_while_open(self):
        self.open_launcher()
        self.type("Zzgam")
        before = self.picture()
        old = self.kill_helper()
        self.wait(lambda: self.picture().pixels != before.pixels, "the status line says nothing")
        self.evidence("helper-stopped")
        self.assertTrue(2 < self.one_new_helper(old) < 5)
        # Asks again by itself, then answers the next key.
        self.settle("main", 6)
        self.assertEqual(self.type("ma"), 1)
        self.evidence("helper-back")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["id"], "gamma.desktop")
        self.assertEqual(len(self.helpers()), 1)

    def test_killed_while_hidden(self):
        self.launcher("start")
        self.wait(self.helpers, "no helper")
        old = self.kill_helper()
        self.open_launcher()  # During the pause before the restart; the answer comes after it.
        self.assertNotEqual(self.helpers(), old)
        self.assertEqual(self.type("Qxalpha"), 1)
        self.launcher("toggle")
        self.wait_closed()
        self.one_new_helper(self.kill_helper())
        self.open_launcher()
        self.assertEqual(self.type("Qxalpha"), 1)
        self.assertEqual(len(self.helpers()), 1)

    def test_a_helper_that_cannot_start(self):
        # Everything the launcher needs, except for python3.
        tools = self.home / "tools"
        tools.mkdir()
        for name in ("bash", "readlink", "dirname", "timeout", "flock", "sleep", "qs", "fd", "fzf", "true"):
            (tools / name).symlink_to(shutil.which(name))
        self.environment["PATH"] = str(tools)
        self.launcher("open")
        self.wait(self.layers, "no window appeared")
        self.wait(lambda: self.log().count("failed to start") >= 3, "not three attempts", 12)
        self.evidence("helper-unavailable")
        (tools / "python3").symlink_to(shutil.which("python3"))
        self.assertEqual(self.helpers(), [])
        self.launcher("toggle")
        self.wait_closed()
        self.open_launcher()
        self.assertEqual(self.type("Qxalpha"), 1)


# Its tests are those of the classes above.
del LiveTestCase


if __name__ == "__main__":
    unittest.main()

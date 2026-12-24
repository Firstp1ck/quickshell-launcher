"""The real launcher under a real Hyprland, started only through bin/quickshell-launcher.

The launcher itself says what it shows (`snapshot` in shell.qml), its timing points in the trace (LAUNCHER_TRACE)
say what has been drawn, the recorded intents say what an activation would have done, and Hyprland says which
windows there are. Clicks are not covered: no virtual pointer tool is installed.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time
import unittest

from backend.engine import CURRENCIES, find_fd, repository_path_allowed
from tests.nested import session as nested
from tests.support import (PROJECT, QUICK_ACTION_PROGRAMS, clipboard_database, desktop_entry, file_index,
                           quick_action_scripts, rate_cache, wait_until, write_executable, write_text)
from tests.support.helper import HELD_PROGRAM

LAUNCHER = PROJECT / "bin/quickshell-launcher"
CONFIG = PROJECT / "quickshell/launcher/shell.qml"
FIXTURES = Path(__file__).with_name("fixtures")
SMOKE = Path(__file__).with_name("smoke.qml")
MISSING = nested.missing_tools() + [tool for tool, path in (("fd", find_fd()), ("fzf", shutil.which("fzf")))
                                     if path is None]

NAMESPACE = "quickshell-launcher"
OUTPUT = "WAYLAND-1"
BACKGROUND = bytes.fromhex("405060")  # tests/nested/hyprland.lua
FILE_ICON, THEME_ICON = bytes.fromhex("e08a1b"), bytes.fromhex("1be08a")
CANARY = "canary5d1e secret from the clipboard"
HINT = "Enter launches/opens submenu · Tab completes · Esc closes"
SUBMENU_HINT = "Enter opens/copies · Tab completes · Esc goes back"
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


def file_contents(directory):
    """Yield (path, bytes) of every file below a directory whose programs still replace and remove files."""
    for parent, _, names in os.walk(directory):
        for path in (Path(parent, name) for name in names):
            try:
                if stat.S_ISREG(path.lstat().st_mode):
                    yield path, path.read_bytes()
            except FileNotFoundError:
                pass


class FileContentsTest(unittest.TestCase):
    def test_a_file_may_vanish(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in ("one", "two", "three"):
                write_text(Path(directory, name), name)
            found = file_contents(directory)
            first, content = next(found)
            self.assertEqual(content, first.name.encode())
            gone = next(path for path in Path(directory).iterdir() if path != first)
            gone.unlink()
            self.assertEqual({path.name for path, _ in found}, {"one", "two", "three"} - {first.name, gone.name})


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
            "TERMINAL": "sh",
            "EDITOR": "sh",  # Both have to exist, and every computer has this one.
        }
        self.opening = 0  # The line of the trace where the newest opening begins.
        self.mode, self.generation = "main", 0  # What settle() saw last.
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
        # All quick actions are offered, whatever this computer has.
        quick_action_scripts(self.home / ".config")
        for name in QUICK_ACTION_PROGRAMS:
            write_executable(self.home / "bin" / name, "#!/bin/sh\n")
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
                                 f"window {self.snapshot()}, "
                                 f"screenshot {shot}, log:\n{self.log()}") from error

    def layers(self):
        return self.session.find_layers(NAMESPACE)

    def instances(self):
        return self.pids(r"[^ ]*qs .*quickshell/launcher/shell\.qml")

    def helpers(self):
        return self.pids(r"[^ ]*python3 .*-m backend\.helper$")

    def pids(self, pattern):
        lines = self.session.run(["ps", "-e", "-o", "pid=,ppid=,args="], check=True).stdout.splitlines()
        found = {int(pid): int(parent) for pid, parent, command in (line.split(None, 2) for line in lines)
                 # Not the commands of these tests, such as "qs ipc …".
                 if re.match(pattern, command) and " ipc " not in command and " log " not in command}
        # A child looks like its parent until it has become the program that the parent starts.
        return [pid for pid, parent in found.items() if parent not in found]

    def assert_one_instance(self):
        """See that one instance and one helper run, and that there was never a second helper."""
        self.wait(self.ready_helpers, "no helper is ready")
        self.assertEqual((len(self.instances()), len(self.helpers()), self.ready_helpers()), (1, 1, 1))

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

    def reached(self, point, session, generation=None):
        """Tell whether the interface has sent this timing point since the launcher was opened."""
        return any(line.get("side") == "qml" and (line["point"], line["session"]) == (point, session)
                   and generation in (None, line["gen"]) for line in self.trace()[self.opening:])

    def ready_helpers(self):
        """Count the helpers that have reported ready since the test began."""
        return sum(line.get("event") == "ready" for line in self.trace())

    # What the window shows

    def snapshot(self):
        """Return what shell.qml says about itself, or None while no instance answers."""
        answer = self.session.run(["qs", "ipc", "-p", CONFIG, "call", "launcher", "snapshot"]).stdout
        try:
            return json.loads(answer)
        except ValueError:
            return None

    def settle(self, mode, text="", *, session=0, after=-1, rows=None):
        """Wait until the answer to exactly this mode and text is on screen and the window has the keyboard.

        Returns the number of rows.
        `session` is the earliest opening that may answer.
        `after` is a generation that must have passed, for a question that repeats an earlier one.
        `rows` is a number to wait for, for an answer that a background job completes.
        """
        wanted = (mode, hashlib.md5(text.encode()).hexdigest())

        def shown():
            now = self.snapshot()
            return (now and (now["mode"], now["text"]) == wanted and not now["waiting"] and now["focused"]
                    and now["session"] >= session and now["gen"] > after
                    and rows in (None, now["rows"]) and self.reached("painted", now["session"], now["gen"]) and now)
        now = self.wait(shown, f"no answer on screen for {mode}, {text!r}, after generation {after}")
        self.mode, self.generation = mode, now["gen"]
        return now["rows"]

    def wait_status(self, text):
        self.wait(lambda: (now := self.snapshot()) and now["status"] == text, f"the status line does not say {text!r}")

    def wait_focus(self):
        # A key that is sent earlier goes nowhere.
        self.wait(lambda: self.state() == "open" and self.snapshot()["focused"], "the window has no keyboard")

    # The user

    def open_launcher(self, *command):
        before = self.snapshot()
        self.opening = len(self.trace())
        self.launcher(*(command or ("toggle",)))
        self.wait(self.layers, "no window appeared")
        # The copy of the main menu can be on screen earlier (`visible`), but the rows of the helper always follow it.
        return self.settle("main", session=before["session"] + 1 if before else 1)

    def type(self, text, whole=None):
        """Type into the field; `whole` is what it holds afterwards, if that is more than `text`."""
        self.session.type_text(text)
        return self.settle(self.mode, whole or text)

    def select(self, index, *keys):
        """Press keys that move the selection and wait until it is on the row."""
        self.session.press(*keys)
        self.wait(lambda: self.snapshot()["selected"] == index, f"row {index} is not selected")

    def enter_menu(self, mode, key="Return"):
        """Open one of the main menus of a fresh home, where they have their first order."""
        if index := MENUS.index(mode):
            self.select(index, *["Down"] * index)
        self.session.press(key)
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
        self.assert_one_instance()

    def fire(self, count):
        commands = [self.session.run_background([LAUNCHER, "toggle"], environment=self.environment)
                    for _ in range(count)]
        self.wait(lambda: all(command.poll() is not None for command in commands), "a toggle does not end", 20)
        self.assertEqual([(command.poll(), command.stderr) for command in commands], [(0, "")] * count)

    def test_two_cold_toggles_start_one_instance(self):
        self.fire(2)
        self.assert_one_instance()
        self.wait_closed()

    def test_ten_toggles_at_once_end_closed_and_leave_one_instance(self):
        for beginning in ("cold", "warm"):
            with self.subTest(beginning):
                self.fire(10)
                self.wait_closed()
                self.assert_one_instance()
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
        self.wait_focus()
        self.type("ma", "Zzgamma")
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

    def variables(self, pid):
        return self.session.run(["cat", f"/proc/{pid}/environ"], check=True).stdout

    def test_the_instance_is_detached_and_stop_leaves_nothing(self):
        self.open_launcher()
        [instance], [helper] = self.instances(), self.helpers()
        groups = self.session.run(["ps", "-o", "sid=", "-p", f"{instance},{helper}"]).stdout.split()
        self.assertEqual(groups[0], str(instance))
        # What the start command knows its instance by reaches no program that the user starts.
        self.assertIn("QUICKSHELL_LAUNCHER_START=", self.variables(instance))
        self.assertNotIn("QUICKSHELL_LAUNCHER_START=", self.variables(helper))
        self.launcher("stop")
        self.wait(lambda: not self.instances() and not self.helpers(), "something is left")
        self.assertEqual(self.layers(), [])
        self.assertEqual(self.session.run(["pgrep", "-af", "backend[.]"]).stdout, "")
        # Also when the instance has no chance to say goodbye.
        ready = self.ready_helpers()
        self.launcher("start")
        self.assertEqual((self.layers(), self.state()), ([], "closed"))
        self.wait(lambda: self.ready_helpers() > ready, "the helper is not ready")
        self.assertEqual(len(self.helpers()), 1)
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
        self.type("Qx")  # Only the applications of this test, so their icons are in view.
        self.wait(lambda: {FILE_ICON, THEME_ICON} <= self.picture().colors(), "an icon is missing")
        self.evidence("applications-with-icons")
        self.assertEqual(self.type("delta", "Qxdelta"), 1)
        self.wait(lambda: THEME_ICON in self.picture().colors(), "the Flatpak icon is missing")
        self.evidence("flatpak-application")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["id"], "org.example.Delta.desktop")

    def test_keyboard_through_the_menus(self):
        everything = self.open_launcher()
        self.select(everything - 1, "Up")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["action"], "start-application")
        self.wait_closed()

        self.open_launcher()
        self.session.press("Up", "Down", "Down", "Tab")
        self.settle("web")
        self.session.press("Escape")
        self.settle("main")

        # Used once, so web leads the menus now.
        self.session.press("Down", "Down", "Tab")
        self.settle("conversions")
        self.evidence("conversions")
        self.session.press("Return")
        category = self.wait(lambda: (mode := self.snapshot()["mode"]).startswith("convert:") and mode, "no category")
        self.settle(category)
        self.session.press("Escape")
        self.settle("conversions")
        self.session.press("Escape")
        self.settle("main")
        self.assertEqual(self.state(), "open")
        self.session.press("Escape")
        self.wait_closed()
        self.assertEqual(len(self.intents()), 1)

    def hold(self, key):
        """Hold a key for longer than the 0.6 s after which Hyprland repeats it."""
        self.session.run(["wtype", "-P", key, "-s", "1000", "-p", key], check=True)

    def test_a_held_escape_goes_back_only_once(self):
        self.open_launcher()
        self.hold("x")
        self.assertGreater(self.snapshot()["gen"], 2)  # Keys do repeat here: every one asks again.
        self.session.press("Escape")
        self.wait_closed()
        self.open_launcher()
        self.enter_menu("conversions")
        self.session.press("Return")
        category = self.wait(lambda: (mode := self.snapshot()["mode"]).startswith("convert:") and mode, "no category")
        self.settle(category)
        self.hold("Escape")
        self.settle("conversions")
        self.assertEqual(self.state(), "open")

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

    @staticmethod
    def only(name):
        """Return a query for this file alone: the search also looks at the random name of the session directory."""
        return name + "$"  # In fzf the end of the path, without gaps.

    def test_files(self):
        self.open_launcher()
        self.enter_menu("files")
        self.assertEqual(self.type(self.only("budget.txt")), 1)
        self.evidence("files")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["argv"], ["xdg-open", str(self.documents / "sub/budget.txt")])
        self.wait_closed()

    def test_a_completed_folder_opens_and_not_its_neighbour(self):
        exact, neighbour = (self.documents / name for name in ("Rare budget  double-space", "Rare budget double-space"))
        exact.mkdir()
        neighbour.mkdir()
        file_index(self.home / ".cache/quickshell-launcher", [f"{neighbour}/", f"{exact}/"], [self.documents])
        self.open_launcher()
        self.enter_menu("files")
        self.assertEqual(self.type("Rare budget"), 2)
        self.select(1, "Down")  # The shorter name comes first.
        self.session.press("Tab")
        self.assertEqual(self.settle("files", f"{exact}/"), 2)
        self.assertEqual(self.snapshot()["selected"], 0)
        self.evidence("files-completed")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["argv"], ["xdg-open", f"{exact}/"])
        self.wait_closed()

    GONE = "This path no longer exists and is no longer suggested"

    def meet_a_deleted_file(self):
        """Press Enter on a file that was deleted after it was listed; return the query, which finds one more."""
        report, other = self.documents / "report.txt", write_text(self.documents / "sub/old-report.txt", "")
        file_index(self.home / ".cache/quickshell-launcher", [report, other], [self.documents])
        query = self.only("report.txt")
        self.open_launcher()
        self.enter_menu("files")
        self.assertEqual(self.type(query), 2)
        self.session.run(["rm", "--", report], check=True)
        self.session.press("Return")
        self.wait_status(self.GONE)
        self.assertEqual((self.state(), self.intents()), ("open", []))
        return query

    def test_a_deleted_file_is_not_offered_after_reopening(self):
        query = self.meet_a_deleted_file()
        self.launcher("toggle")
        self.wait_closed()
        self.open_launcher()
        self.enter_menu("files")
        self.assertEqual(self.type(query), 1)
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["argv"], ["xdg-open", str(self.documents / "sub/old-report.txt")])
        self.wait_closed()

    def test_a_deleted_file_leaves_the_list_and_the_error_stays(self):
        query = self.meet_a_deleted_file()
        self.assertEqual(self.settle("files", query, after=self.generation, rows=1), 1)  # Without a key.
        self.assertEqual((self.snapshot()["status"], self.snapshot()["selected"]), (self.GONE, 0))
        self.evidence("files-deleted")
        self.session.press("BackSpace")
        self.settle("files", query[:-1])
        self.assertEqual(self.type(query[-1], query), 1)
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["argv"], ["xdg-open", str(self.documents / "sub/old-report.txt")])

    def test_the_error_of_a_deleted_file_ends_with_the_next_edit(self):
        query = self.meet_a_deleted_file()
        self.settle("files", query, after=self.generation, rows=1)
        write_text(self.documents / "report.txt", "back")
        self.session.press("BackSpace")
        self.settle("files", query[:-1])
        self.wait_status(SUBMENU_HINT)
        self.assertEqual(self.type(query[-1], query), 2)
        self.assertEqual(self.snapshot()["status"], SUBMENU_HINT)
        self.evidence("files-restored")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["argv"], ["xdg-open", str(self.documents / "report.txt")])

    def test_repositories(self):
        root = self.repositories("one", "two")
        self.open_launcher()
        self.enter_menu("repos")
        self.settle("repos", rows=2)  # After the scan.
        self.evidence("repositories")
        self.select(1, "Down")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["path"], str(root / "two"))

    def test_missing_index_updates_by_itself_and_never_blocks_typing(self):
        shutil.rmtree(self.home / ".cache/quickshell-launcher")
        write_executable(self.home / "bin/fd", HELD_PROGRAM)
        capture = self.home / "capture"
        capture.mkdir()
        hold = capture / "hold-index"
        hold.touch()
        self.addCleanup(hold.unlink, missing_ok=True)
        self.environment["FAKE_CAPTURE"] = str(capture)

        report = self.only("report.txt")
        everything = self.open_launcher()
        self.enter_menu("files")
        self.assertEqual(self.type(report), 1)
        self.evidence("files-building")
        on_message = [(self.snapshot()["session"], self.generation)]
        self.session.press("Return")  # On the message, which cannot be selected.
        self.session.press("Escape")
        self.settle("main")
        self.assertEqual(self.type("Qxalpha"), 1)
        log = capture / "fd.log"
        self.wait(lambda: log.exists() and "index " in log.read_text(), "no index is being built")
        self.assertFalse((self.home / ".cache/quickshell-launcher/files.index").exists())
        self.session.press("ctrl+a", "Delete")
        self.assertEqual(self.settle("main"), everything)
        self.enter_menu("files")
        self.assertEqual(self.type(report), 1)
        on_message.append((self.snapshot()["session"], self.generation))
        self.session.press("Return")
        # The next answer proves that Return was handled.
        self.session.press("BackSpace")
        self.type(report[-1], report)
        self.assertGreater(self.generation, on_message[1][1])
        self.assertEqual([line for line in self.requests("activate")
                          if (line["session"], line["gen"]) in on_message], [])
        activations = len(self.requests("activate"))
        self.assertEqual(activations, 2)  # The menu, twice.

        hold.unlink()
        self.assertEqual(self.settle("files", report, after=self.generation), 1)  # Without a key.
        self.assertEqual(self.snapshot()["selected"], 0)
        self.evidence("files-after-building")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["argv"], ["xdg-open", str(self.documents / "report.txt")])
        self.assertEqual(len(self.requests("activate")), activations + 1)

    def test_index_that_vanishes_while_open_comes_back_by_itself(self):
        index = self.home / ".cache/quickshell-launcher/files.index"
        os.utime(index, (0, 0))
        self.open_launcher()
        # The opening's own look at the index is over; only now is the loss one that nobody noticed.
        self.wait(lambda: any(line.get("event") == "changed" for line in self.trace()), "the old index was not replaced")
        surprise = self.documents / "zigzag-surprise.md"
        self.session.run(["sh", "-c", 'rm -- "$1" && touch -- "$2"', "sh", index, surprise], check=True)
        self.enter_menu("files")
        self.assertEqual(self.type(self.only("zigzag-surprise.md")), 1)
        # Without a key: the message cannot be selected, the file is.
        self.wait(lambda: self.snapshot()["selected"] == 0 and not self.snapshot()["waiting"], "the file is not listed")
        self.evidence("files-after-loss")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["argv"], ["xdg-open", str(surprise)])
        self.wait_closed()

    def test_quick_action_runs_after_the_window_is_gone(self):
        self.open_launcher()
        self.enter_menu("quick-actions")
        self.type("color")
        self.evidence("quick-actions")
        self.session.press("Return")
        samples = []  # (before the question, after the answer, whether the compositor has the window)

        def ran():
            begin = time.monotonic_ns()
            listed = bool(self.layers())
            samples.append((begin, time.monotonic_ns(), listed))
            return not listed and len(self.intents()) >= 2
        self.wait(ran, "the window or the command is missing")
        accepted, command = self.intents()
        self.assertEqual((accepted["action"], command["action"]), ("quick-action", "quick-action-command"))
        self.assertEqual(command["argv"][0], "hyprpicker")
        # The window sends `close` after it was hidden, and all three times come from the clock of this computer.
        hidden, = (line["ts"] for line in self.trace() if line.get("point") == "hidden")
        close, = (line["ts"] for line in self.requests("close"))
        self.assertLess(hidden, close)
        self.assertLess(close, accepted["ts"])
        self.assertGreaterEqual(command["ts"] - close, 200_000_000)
        times = [((begin - command["ts"]) // 1_000_000, (end - command["ts"]) // 1_000_000, listed)
                 for begin, end, listed in samples]
        self.assertTrue(any(end < command["ts"] and not listed for _, end, listed in samples),
                        f"no answer from before the command shows the window gone; ms from the command: {times}")
        self.assertFalse(any(begin > command["ts"] and listed for begin, _, listed in samples),
                         f"the window was there after the command; ms from the command: {times}")
        self.wait_closed()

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
        for path, content in file_contents(self.session.directory):
            if path != self.home / ".clipboard.sqlite":
                searched.add(path.name)
                self.assertNotIn(CANARY.split()[0].encode(), content, path)
        self.assertLessEqual({"intents.jsonl", "trace.jsonl", "submenu-usage.json", "log.log", "log.qslog"}, searched)


class HelperLossTest(LiveTestCase):
    def one_new_helper(self, old, timeout=8):
        """Wait for the next helper and see that there never are two."""
        def replaced():
            found = self.helpers()
            self.assertLessEqual(len(found), 1)
            return found and found != old
        self.wait(replaced, "no new helper", timeout)

    def kill_helper(self):
        old = self.helpers()
        self.assertEqual(len(old), 1)
        self.killed = time.monotonic_ns()
        self.session.run(["kill", "-KILL", *old], check=True)
        return old

    def test_killed_while_open(self):
        self.open_launcher()
        self.type("Zzgam")
        before = self.generation
        old = self.kill_helper()
        self.wait_status("Search stopped. Restarting…")
        self.evidence("helper-stopped")
        self.one_new_helper(old)
        # By the clock of the helper, so that a slow look at the window counts neither way.
        ready = self.wait(lambda: [line["ts"] for line in self.trace()
                                   if line.get("event") == "ready" and line["ts"] > self.killed], "no helper is ready")
        self.assertTrue(2 < (ready[0] - self.killed) / 1e9 < 5, (self.killed, ready))
        # Asks again by itself, then answers the next key.
        self.settle("main", "Zzgam", after=before)
        self.wait_status(HINT)
        self.assertEqual(self.type("ma", "Zzgamma"), 1)
        self.evidence("helper-back")
        self.session.press("Return")
        self.assertEqual(self.wait_intents()[0]["id"], "gamma.desktop")
        self.assertEqual(len(self.helpers()), 1)

    def test_killed_while_hidden(self):
        self.launcher("start")
        self.wait(self.ready_helpers, "no helper is ready")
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

    def replace_python(self, script):
        write_executable(self.home / "bin/python3", f"#!{shutil.which('bash')}\n{script}\n")

    def test_lines_that_are_no_objects_are_dropped(self):
        python = shutil.which("python3")
        self.replace_python(f"printf '%s\\n' null -12.5 '[]' '[x'\nexec {python} \"$@\"")
        self.open_launcher()
        self.assertEqual(self.type("Qxalpha"), 1)
        log = self.log()
        for length in (4, 5, 2):
            self.assertIn(f"dropped a line of {length} characters that is not a JSON object", log)
        self.assertNotIn("-12.5", log)  # With characters that no random name in the log has.
        self.assertNotIn("TypeError", log)

    def test_a_helper_that_cannot_start(self):
        # Everything the launcher needs, except for python3.
        tools = self.home / "tools"
        tools.mkdir()
        for name in ("bash", "readlink", "dirname", "timeout", "flock", "sleep", "qs", "fzf", "true"):
            (tools / name).symlink_to(shutil.which(name))
        (tools / "fd").symlink_to(find_fd())
        self.environment["PATH"] = str(tools)
        self.launcher("open")
        self.wait(self.layers, "no window appeared")
        self.wait(lambda: self.log().count("failed to start") >= 3, "not three attempts", 12)
        self.wait_status("Search is unavailable. Reopen the launcher to retry.")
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

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from unittest import mock

from backend import actions, engine
from backend.actions import LiveActions, RecordingActions, actions_from_environment
from tests.support import (PROJECT, STUBBORN_PROGRAM, LauncherTestCase, desktop_entry, wait_until,
                           write_executable)


NULL = {"0": "/dev/null", "1": "/dev/null", "2": "/dev/null"}


class QuickActionCommandTests(LauncherTestCase):
    def expected(self):
        power = str(self.config / "waybar/scripts/power_action.sh")
        screenshot = str(self.config / "hypr/scripts/screenshot.py")
        return {
            "screenshot-region": [screenshot, "region"],
            "screenshot-window": [screenshot, "window"],
            "screenshot-output": [screenshot, "output"],
            "color-picker": ["hyprpicker", "--autocopy", "--format", "hex"],
            "notifications": ["swaync-client", "-t", "-sw"],
            "waybar": [str(self.config / "hypr/scripts/toggle_waybar.sh")],
            "mute-output": ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"],
            "mute-microphone": ["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "toggle"],
            "lock": [power, "lock"], "suspend": [power, "suspend"], "hibernate": [power, "hibernate"],
            "logout": [power, "logout"], "reboot": [power, "reboot"], "shutdown": [power, "shutdown"],
        }

    def test_all_fourteen_commands_through_the_recording_adapter(self):
        expected = self.expected()
        self.assertEqual(len(expected), 14)
        self.assertEqual(set(engine.QUICK_ACTIONS), set(expected))
        recorder = actions_from_environment()
        for name in expected:
            recorder.run_quick_action(name)
        self.assertEqual({intent["name"]: intent["argv"] for intent in self.intents()}, expected)

    def test_both_recorded_steps_are_at_least_the_delay_apart(self):
        actions_from_environment().quick_action("reboot")
        first, second = wait_until(lambda: self.intents() if len(self.intents()) == 2 else None)
        self.assertEqual((first["action"], first["name"]), ("quick-action", "reboot"))
        self.assertEqual((second["action"], second["argv"]),
                         ("quick-action-command", self.expected()["reboot"]))
        self.assertGreaterEqual(second["ts"] - first["ts"], 200_000_000)

    def test_live_action_runs_detached_after_the_delay(self):
        self.use_live_actions("wpctl")
        started = time.monotonic_ns()
        actions_from_environment().quick_action("mute-output")
        program, = self.captured()
        self.assertGreaterEqual(program["time"] - started, 200_000_000)
        self.assertEqual(program["args"], ["set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"])
        self.assertEqual((program["fds"], program["own_session"]), (NULL, True))

    def test_live_power_action_calls_the_script_with_the_action_name(self):
        self.use_live_actions()
        script = write_executable(self.config / "waybar/scripts/power_action.sh")
        actions_from_environment().quick_action("hibernate")
        program, = self.captured()
        self.assertEqual((program["path"], program["args"]), (str(script), ["hibernate"]))

    def test_unknown_action_is_rejected_by_both_adapters(self):
        for adapter in (LiveActions(), actions_from_environment()):
            for method in (adapter.quick_action, adapter.run_quick_action):
                with self.assertRaisesRegex(ValueError, "Unknown quick action: format-disk"):
                    method("format-disk")
        self.assertEqual(self.intents(), [])


class LiveActionTests(LauncherTestCase):
    def check(self, program, name, arguments):
        self.assertEqual((program["program"], program["args"]), (name, arguments))
        self.assertEqual((program["fds"], program["own_session"]), (NULL, True))
        self.assertEqual(program["cwd"], str(self.home))

    def test_paths_web_and_repositories(self):
        self.use_live_actions("dolphin", "xdg-open", "kitty")
        live = actions_from_environment()
        document = self.home / "a file.txt"
        document.touch()
        for start, name, arguments in (
                (lambda: live.open_path(str(self.home)), "dolphin", [str(self.home)]),
                (lambda: live.open_path(str(document)), "xdg-open", [str(document)]),
                (lambda: live.web_search("a&b c=d/ü?"), "xdg-open",
                 ["https://duckduckgo.com/?q=a%26b+c%3Dd%2F%C3%BC%3F"]),
                (lambda: live.open_repository("/code/x"), "kitty",
                 ["--working-directory", "/code/x", "-e", "nvim", "."])):
            with self.subTest(arguments=arguments):
                count = len(list(self.capture.iterdir()))
                start()
                self.check(self.captured(count + 1)[-1], name, arguments)

    def test_copy_sends_the_exact_bytes_on_standard_input(self):
        self.use_live_actions("wl-copy")
        text = "  tab\there\r\nzweite Zeile ü\n\n"
        actions_from_environment().copy_text(text)
        program, = self.captured()
        self.assertEqual(program["args"], ["--type", "text/plain"])
        self.assertEqual(program["stdin"].encode("latin-1"), text.encode())
        self.assertEqual((program["fds"]["1"], program["fds"]["2"]), ("/dev/null", "/dev/null"))

    def start_copy(self, live):
        """Copy in a thread; return it, the list its error goes to and the pid of the fake wl-copy."""
        errors = []

        def copy():
            try:
                live.copy_text("text")
            except Exception as error:
                errors.append(error)
        thread = threading.Thread(target=copy, daemon=True)
        thread.start()
        wait_until((self.capture / "pid").exists)
        return thread, errors, int((self.capture / "pid").read_text())

    def test_ending_a_copy_that_hangs(self):
        polite = STUBBORN_PROGRAM.replace("signal.signal(signal.SIGTERM, signal.SIG_IGN)\n", "")
        for name, script, status in (("terminated", polite, -15), ("killed", STUBBORN_PROGRAM, -9)):
            with self.subTest(name):
                (self.capture / "pid").unlink(missing_ok=True)
                self.fake_programs("wl-copy", script=script)
                live = LiveActions()
                thread, errors, pid = self.start_copy(live)
                begin = time.monotonic()
                live.end_copy(0.2)
                self.assertLess(time.monotonic() - begin, 1)
                self.assertFalse(Path(f"/proc/{pid}").exists())
                thread.join(5)
                self.assertFalse(thread.is_alive())
                self.assertEqual([error.returncode for error in errors], [status])
                self.assertIsNone(live.copy)
                with self.assertRaisesRegex(ValueError, "The launcher is ending"):
                    live.copy_text("another")

    def test_ending_does_not_wait_for_a_copy_that_is_being_started(self):
        self.fake_programs("wl-copy", script=STUBBORN_PROGRAM)
        live, created, gate, errors = LiveActions(), [], threading.Event(), []
        self.addCleanup(gate.set)
        start = subprocess.Popen

        def stalled(*arguments, **options):
            created.append(start(*arguments, **options))
            gate.wait(5)
            return created[0]

        def copy():
            try:
                live.copy_text("text")
            except Exception as error:
                errors.append(str(error))
        with mock.patch.object(actions.subprocess, "Popen", stalled):
            thread = threading.Thread(target=copy, daemon=True)
            thread.start()
            wait_until((self.capture / "pid").exists)
            begin = time.monotonic()
            live.end_copy(0.2)
            self.assertLess(time.monotonic() - begin, 1)
            gate.set()
            thread.join(0.8)  # Less than the second that a polite end of this program takes.
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, ["The launcher is ending"])
        self.assertEqual(created[0].returncode, -9)
        self.assertIsNone(live.copy)

    def test_ending_waits_for_a_start_that_returns_in_time(self):
        self.use_live_actions("wl-copy")
        live, created, stalled, gate, errors = LiveActions(), [], threading.Event(), threading.Event(), []
        self.addCleanup(gate.set)
        start = subprocess.Popen

        def stall(*arguments, **options):
            created.append(start(*arguments, **options))
            stalled.set()
            gate.wait(5)
            return created[0]

        def copy():
            try:
                live.copy_text("text")
            except Exception as error:
                errors.append(str(error))
        with mock.patch.object(actions.subprocess, "Popen", stall):
            thread = threading.Thread(target=copy, daemon=True)
            thread.start()
            self.assertTrue(stalled.wait(5))
            release = threading.Timer(0.2, gate.set)
            release.start()
            live.end_copy(3)
            # The helper exits now, without another look at the thread.
            left = Path(f"/proc/{created[0].pid}").exists()
            gate.set()
            thread.join(5)
        self.assertFalse(left, "the exit went on while wl-copy still ran")
        self.assertEqual((errors, created[0].returncode), (["The launcher is ending"], -9))
        self.assertEqual(list(self.capture.iterdir()), [])
        self.assertIsNone(live.copy)

    def test_a_copy_that_cannot_start_does_not_hold_up_the_end(self):
        self.use_live_actions()
        live = LiveActions()
        with self.assertRaisesRegex(OSError, "wl-copy"):
            live.copy_text("text")
        begin = time.monotonic()
        live.end_copy(3)
        self.assertLess(time.monotonic() - begin, 1)

    def test_copy_that_fails_or_hangs_is_an_error(self):
        self.fake_programs("wl-copy", script="#!/bin/sh\nexit 3\n")
        with self.assertRaises(subprocess.CalledProcessError):
            LiveActions().copy_text("text")
        self.fake_programs("wl-copy", script="#!/bin/sh\nexec sleep 20\n")
        with mock.patch.object(actions, "COPY_LIMIT", 0.2), self.assertRaises(subprocess.TimeoutExpired):
            LiveActions().copy_text("text")

    def test_notification(self):
        self.use_live_actions("notify-send")
        actions_from_environment().notify("it failed")
        self.check(self.captured()[0], "notify-send", ["Launcher", "it failed"])

    def test_missing_program_is_an_error(self):
        self.use_live_actions()
        with self.assertRaisesRegex(OSError, "xdg-open"):
            actions_from_environment().web_search("x")

    def test_finished_programs_leave_no_zombie(self):
        self.use_live_actions("xdg-open")
        actions_from_environment().web_search("x")
        self.captured()

        def children():
            return Path(f"/proc/self/task/{os.getpid()}/children").read_text().split()
        wait_until(lambda: not children(), message="a finished program was not reaped")

    def test_applications_hold_no_descriptor_of_a_caller_with_pipes(self):
        self.use_live_actions("probe", "kitty")
        os.environ["XDG_DATA_DIRS"] = str(self.root / "system")
        desktop_entry(self.root / "system", "window", extra="Exec=probe one\n")
        desktop_entry(self.root / "system", "terminal", extra="Exec=probe two\nTerminal=true\n")
        result = subprocess.run([sys.executable, "-B", "-c", """
from backend.actions import actions_from_environment, leave_caller_session
leave_caller_session()
live = actions_from_environment()
live.start_application('window.desktop')
live.start_application('terminal.desktop')
"""], cwd=PROJECT, input="", capture_output=True, text=True, timeout=15)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        programs = sorted(self.captured(2), key=lambda program: program["program"])
        self.assertEqual([(p["program"], p["args"]) for p in programs],
                         [("kitty", ["-e", "probe", "two"]), ("probe", ["one"])])
        for program in programs:
            self.assertEqual((program["fds"], program["cwd"]), (NULL, str(self.home)))

    def test_leaving_the_caller_session(self):
        code = ("import os; from backend.actions import leave_caller_session; leave_caller_session(); "
                "print(os.getsid(0) == os.getpid(), os.getcwd())")
        for new_group in (False, True):
            result = subprocess.run([sys.executable, "-B", "-c", code], cwd=PROJECT, capture_output=True,
                                    text=True, timeout=15, process_group=0 if new_group else None)
            self.assertEqual((result.stdout, result.stderr), (f"{not new_group} {self.home}\n", ""))


class RecordingTests(LauncherTestCase):
    def test_every_intent_is_recorded_and_nothing_runs(self):
        self.fake_programs("dolphin", "xdg-open", "kitty", "wl-copy", "notify-send", "nvim", "wpctl")
        recorder = actions_from_environment()
        self.assertIsInstance(recorder, RecordingActions)
        secret = "canary password\nline two"
        before = time.monotonic_ns()
        recorder.copy_text(secret)
        recorder.start_application("editor.desktop")
        recorder.open_path(str(self.home))
        recorder.web_search("x y")
        recorder.open_repository("/code/x")
        recorder.notify("hello")
        recorder.quick_action("mute-output")
        intents = wait_until(lambda: self.intents() if len(self.intents()) == 8 else None)
        self.assertEqual([intent["action"] for intent in intents],
                         ["copy", "start-application", "open-path", "web-search", "open-repository",
                          "notify", "quick-action", "quick-action-command"])
        stamps = [intent["ts"] for intent in intents]
        self.assertEqual(stamps, sorted(stamps))
        self.assertGreaterEqual(stamps[0], before)
        self.assertEqual((intents[0]["length"], intents[0]["sha256"]),
                         (len(secret), hashlib.sha256(secret.encode()).hexdigest()))
        self.assertEqual(intents[1]["id"], "editor.desktop")
        self.assertEqual(intents[2]["argv"], ["dolphin", str(self.home)])
        self.assertEqual(intents[3]["argv"], ["xdg-open", "https://duckduckgo.com/?q=x+y"])
        self.assertEqual(intents[4]["argv"], ["kitty", "--working-directory", "/code/x", "-e", "nvim", "."])
        self.assertEqual(intents[5]["argv"], ["notify-send", "Launcher", "hello"])
        self.assertNotIn("canary", self.intents_file.read_text())
        self.assertEqual(self.intents_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.capture.iterdir()), [])

    def test_malformed_selection_never_falls_back_to_live(self):
        for value in ("", "record", "record:", "live", "RECORD:/tmp/x", f"record:{self.root}/missing/file",
                      f"record:{self.root}"):
            os.environ["LAUNCHER_ACTIONS"] = value
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "LAUNCHER_ACTIONS"):
                actions_from_environment()

    def test_only_an_unset_variable_selects_the_live_adapter(self):
        del os.environ["LAUNCHER_ACTIONS"]
        self.assertIsInstance(actions_from_environment(), actions.LiveActions)

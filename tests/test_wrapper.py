"""bin/quickshell-launcher without a compositor: a fake qs records its arguments and plays the instance."""

import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from tests.support import PROJECT, wait_until, write_executable
from tests.support.helper import is_running

LAUNCHER = PROJECT / "bin/quickshell-launcher"
CONFIG = str((PROJECT / "quickshell/launcher/shell.qml").resolve())
FLATPAK = ".local/share/flatpak/exports/share"
SYSTEM_FLATPAK = "/var/lib/flatpak/exports/share"

# The file `instance` says "open" or "closed" while an instance runs. With `loading`, one is there but has no
# launcher target yet, which the real qs reports with status 0. With `slow`, the detached process is there, but it
# registers its instance only later, and the caller waits for that as the real one does. With `hang`, the instance
# answers no call but ends when it is told to; with `frozen`, it does not even do that, and with
# `deaf`, qs itself ignores the signal that ends it. `odd` holds a status and a text that qs answers instead of ending the
# instance. The number in `ending` says how
# many more times qs still finds an instance that was told to end and cannot reach it.
FAKE_QS = f"""#!{sys.executable} -B
import fcntl, json, os, pathlib, signal, sys, time
root, arguments = pathlib.Path(os.environ["FAKE_QS"]), sys.argv[1:]
with open(root / "calls", "a") as log:
    log.write(json.dumps({{"arguments": arguments, "data_dirs": os.environ.get("XDG_DATA_DIRS"), "cwd": os.getcwd(),
                          "selection": [name for name in os.environ if name.startswith("QS_")]}}) + "\\n")
instance = root / "instance"
if "ipc" in arguments:
    if (root / "hang").exists():
        if (root / "deaf").exists():
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        time.sleep(30)
    called = arguments[arguments.index("call") + 1:]
    if "--" in called:
        called.remove("--")
    elif any(argument.startswith("-") for argument in called):
        print("Call an IpcHandler function.")
        sys.exit()
    with open(root / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (root / "loading").exists():
            print("Target not found.")
            sys.exit()
        if not instance.exists():
            print("No running instances", file=sys.stderr)
            sys.exit(255)
        state, function = instance.read_text(), called[1]
        if function == "state":
            print(state)
        elif function == "ready":
            print("false" if (root / "helpless").exists() else "true")
        else:
            instance.write_text({{"open": "open", "close": "closed",
                                  "toggle": "closed" if state == "open" else "open"}}[function])
elif "kill" in arguments:
    if (root / "deaf").exists():
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if (root / "frozen").exists() or (root / "deaf").exists():
        time.sleep(30)
    if (root / "odd").exists():
        status, text = (root / "odd").read_text().split(" ", 1)
        print(text)
        sys.exit(int(status))
    left = [name for name in ("instance", "loading") if (root / name).exists()]
    ending = root / "ending"
    if ending.exists() and not left:
        count = int(ending.read_text())
        ending.write_text(str(count - 1)) if count > 1 else ending.unlink()
        print("Socket Error QLocalSocket::ConnectionRefusedError", file=sys.stderr)
        sys.exit(255)
    if not left:
        print(f'No running instances for "{{arguments[-1]}}"', file=sys.stderr)
        sys.exit(255)
    for name in (*left, "hang"):
        (root / name).unlink(missing_ok=True)
else:
    time.sleep(0.3)  # Long enough for a second caller to miss the instance as well.
    if (root / "broken").exists():
        sys.exit(1)
    if (root / "slow").exists():
        if os.fork():
            time.sleep(30)
        os.setsid()
        if (root / "stubborn").exists():
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        (root / "detached").write_text(str(os.getpid()))
        time.sleep(7)
        instance.write_text("closed")
        time.sleep(30)
    if not (root / "mute").exists():
        instance.write_text("closed")
"""


class WrapperTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="wrapper-test-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home, self.fake = self.root / "home", self.root / "fake"
        for path in (self.home, self.fake, self.root / "runtime"):
            path.mkdir()
        tools = self.root / "bin"
        write_executable(tools / "qs", FAKE_QS)
        for name in ("bash", "readlink", "dirname", "timeout", "flock", "sleep", "cat", "grep"):
            (tools / name).symlink_to(shutil.which(name))
        # Records what the backend is started with; the fake qs names its interpreter by path.
        write_executable(tools / "python3", f'#!{shutil.which("bash")}\nprintf "%s\\n" "$PWD" "$@"\nexit 7\n')
        # Built from nothing, so neither the desktop's session nor its programs can be reached.
        self.environment = {"PATH": str(tools), "HOME": str(self.home), "LC_ALL": "C.UTF-8",
                            "XDG_RUNTIME_DIR": str(self.root / "runtime"), "FAKE_QS": str(self.fake)}

    def start(self, *arguments, program=LAUNCHER, **options):
        return subprocess.Popen([program, *arguments], env=self.environment, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=self.root, **options)

    def run_launcher(self, *arguments, **options):
        process = self.start(*arguments, **options)
        output, errors = process.communicate(timeout=20)
        return process.returncode, output, errors

    def calls(self):
        log = self.fake / "calls"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def functions(self):
        """Return the IPC functions called so far, with their arguments."""
        return [call["arguments"][call["arguments"].index("launcher") + 1:] for call in self.calls()
                if "ipc" in call["arguments"]]

    def starts(self):
        return [call for call in self.calls() if not {"ipc", "kill"} & set(call["arguments"])]

    def instance(self, state=None):
        path = self.fake / "instance"
        if state:
            path.write_text(state)
        return path.read_text() if path.exists() else None

    def assert_canonical(self):
        for call in self.calls():
            arguments = call["arguments"]
            self.assertEqual(arguments[arguments.index("-p") + 1], CONFIG, arguments)
            self.assertEqual(call["selection"], [])

    def test_warm_commands_are_one_call(self):
        self.instance("closed")
        for arguments, call, state in ((["toggle", "DP-1"], ["toggle", "DP-1"], "open"),
                                       (["toggle"], ["toggle", ""], "closed"),
                                       (["open", "HDMI-A-1"], ["open", "HDMI-A-1"], "open"),
                                       (["close"], ["close"], "closed")):
            with self.subTest(arguments):
                before = len(self.calls())
                self.assertEqual(self.run_launcher(*arguments), (0, "", ""))
                self.assertEqual((self.functions()[-1], len(self.calls())), (call, before + 1))
                self.assertEqual(self.instance(), state)
        self.assert_canonical()

    def test_every_call_names_the_canonical_configuration(self):
        self.environment.update(QS_CONFIG_PATH="/other", QS_CONFIG_NAME="other", QS_MANIFEST="/other.conf")
        for command, status in (("status", 1), ("toggle", 0), ("status", 0), ("close", 0), ("open", 0),
                                ("stop", 0), ("start", 0), ("stop", 0)):
            self.assertEqual(self.run_launcher(command)[0], status, command)
        self.assertEqual(len(self.starts()), 2)
        self.assert_canonical()

    def test_through_symlinks(self):
        (self.root / "checkout").symlink_to(PROJECT)
        link = self.home / ".local/bin/quickshell-launcher"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.root / "checkout/bin/quickshell-launcher")
        self.assertEqual(self.run_launcher("toggle", program=link), (0, "", ""))
        self.assertEqual(self.instance(), "open")
        self.assert_canonical()

    def test_cold_toggle_and_open_start_and_open(self):
        for command in ("toggle", "open"):
            with self.subTest(command):
                self.assertEqual(self.run_launcher(command, "DP-1"), (0, "", ""))
                self.assertEqual((self.instance(), self.functions()[-1]), ("open", [command, "DP-1"]))
                self.run_launcher("stop")
        self.assertEqual([call["cwd"] for call in self.starts()], [str(self.home)] * 2)

    def test_concurrent_cold_toggles_start_once(self):
        processes = [self.start("toggle") for _ in range(2)]
        for process in processes:
            self.assertEqual((process.communicate(timeout=20), process.returncode), (("", ""), 0))
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual(self.instance(), "closed")  # Two toggles, as with a running instance.

    def test_close_starts_nothing(self):
        self.assertEqual(self.run_launcher("close"), (0, "", ""))
        self.assertEqual(self.starts(), [])

    def test_an_instance_that_still_loads_has_not_answered(self):
        (self.fake / "loading").touch()
        self.assertEqual(self.run_launcher("status")[:2], (1, "stopped\n"))

    def test_failed_starts(self):
        for problem, message in (("broken", "did not start"), ("mute", "did not answer within 5 s")):
            with self.subTest(problem):
                (self.fake / problem).touch()
                status, output, errors = self.run_launcher("toggle")
                self.assertEqual((status, output), (1, ""))
                self.assertIn(message, errors)
                (self.fake / problem).unlink()

    def test_a_start_that_times_out_leaves_no_instance_behind(self):
        # As another Quickshell application would be: the same program, in a session of its own.
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True,
                                 env={**self.environment, "QUICKSHELL_LAUNCHER_START": "of another start"})
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        (self.fake / "slow").touch()
        for problem in ("obedient", "stubborn"):
            with self.subTest(problem):
                (self.fake / problem).touch()
                (self.fake / "detached").unlink(missing_ok=True)
                failing = self.start("toggle")
                self.addCleanup(self.end_detached)
                detached = wait_until(self.detached, 5, "nothing was started")
                output, errors = failing.communicate(timeout=20)
                self.assertEqual((failing.returncode, output), (1, ""))
                self.assertIn("did not start", errors)
                self.assertNotIn("left processes", errors)
                # The lock is free from here on, so whatever still runs could meet a second start.
                self.assertFalse(is_running(detached))
        (self.fake / "slow").unlink()
        self.assertEqual(self.run_launcher("toggle"), (0, "", ""))
        self.assertEqual((len(self.starts()), self.instance()), (3, "open"))
        self.assertIsNone(other.poll())

    def detached(self):
        path = self.fake / "detached"
        return int(path.read_text() or 0) if path.exists() else None

    def end_detached(self):
        if (pid := self.detached()) and is_running(pid):
            os.kill(pid, signal.SIGKILL)

    def test_an_instance_that_hangs_gets_no_rival(self):
        self.instance("closed")
        (self.fake / "hang").touch()
        status, _, errors = self.run_launcher("toggle")
        self.assertEqual(status, 1)
        self.assertIn("does not answer", errors)
        self.assertEqual(self.starts(), [])

    def test_status_start_and_stop(self):
        self.assertEqual(self.run_launcher("status"), (1, "stopped\n", ""))
        self.assertEqual(self.run_launcher("stop"), (0, "", ""))
        for _ in range(2):
            self.assertEqual(self.run_launcher("start"), (0, "", ""))
        self.assertEqual((len(self.starts()), self.instance()), (1, "closed"))
        self.assertEqual(self.run_launcher("status"), (0, "running\n", ""))
        self.assertEqual(self.run_launcher("stop"), (0, "", ""))
        self.assertIsNone(self.instance())

    def test_a_call_that_ignores_the_end_signal_does_not_keep_the_lock(self):
        for name in ("hang", "deaf"):
            (self.fake / name).touch()
        begin = time.monotonic()
        status, _, errors = self.run_launcher("start")
        self.assertEqual(status, 1)
        self.assertIn("does not answer", errors)
        self.assertLess(time.monotonic() - begin, 8)
        for name in ("hang", "deaf"):
            (self.fake / name).unlink()
        begin = time.monotonic()
        self.assertEqual(self.run_launcher("start")[0], 0)
        self.assertLess(time.monotonic() - begin, 3)

    def test_the_lock_never_empties_a_file(self):
        lock, other = self.root / "runtime/quickshell-launcher.lock", self.root / "other"
        for path in (lock, other):
            path.parent.mkdir(exist_ok=True)
            path.write_text("text")
        self.run_launcher("start")
        self.assertEqual(lock.read_text(), "text")
        lock.unlink()
        lock.symlink_to(other)
        status, _, errors = self.run_launcher("stop")
        self.assertEqual((status, other.read_text()), (1, "text"))
        self.assertIn("belongs to something else", errors)

    def test_start_waits_for_the_helper(self):
        (self.fake / "helpless").touch()
        begin = time.monotonic()
        status, _, errors = self.run_launcher("start")
        self.assertEqual(status, 1)
        self.assertIn("its helper does not", errors)
        self.assertGreater(time.monotonic() - begin, 8)
        self.assertEqual(self.run_launcher("toggle")[0], 0)  # The window opens all the same and says what is wrong.

    def test_stop_ends_an_instance_that_does_not_answer(self):
        for problem in ("hang", "loading"):
            with self.subTest(problem):
                if problem == "hang":
                    self.instance("closed")
                (self.fake / problem).touch()
                (self.fake / "ending").write_text("3")
                self.assertEqual(self.run_launcher("stop"), (0, "", ""))
                self.assertEqual({path.name for path in self.fake.iterdir()} - {"calls", "lock"}, set())
                # Nothing is in the way of the next start.
                self.assertEqual(self.run_launcher("toggle"), (0, "", ""))
                self.assertEqual(self.instance(), "open")
                self.run_launcher("stop")
        self.assert_canonical()

    def test_stop_gives_up_on_an_instance_that_never_ends(self):
        self.instance("closed")
        (self.fake / "frozen").touch()
        begin = time.monotonic()
        status, output, errors = self.run_launcher("stop")
        self.assertEqual((status, output), (1, ""))
        self.assertIn("still runs after 5 s", errors)
        self.assertLess(time.monotonic() - begin, 8)

    def test_stop_keeps_its_limit_when_qs_ignores_the_end_signal(self):
        self.instance("closed")
        (self.fake / "deaf").touch()
        begin = time.monotonic()
        status, output, errors = self.run_launcher("stop")
        # 5 s, half a second until the kill, and room for a busy computer.
        self.assertLess(time.monotonic() - begin, 6.5)
        self.assertEqual((status, output), (1, ""))
        self.assertIn("still runs after 5 s", errors)
        self.assertEqual(len(self.calls()), 1)

    def test_stop_believes_only_the_whole_diagnostic(self):
        none = f'No running instances for "{CONFIG}"'
        for odd in (f"0 {none}", f"1 {none}", '255 No running instances for "/other/shell.qml"',
                    f'255 Could not open config file at "{CONFIG}"'):
            with self.subTest(odd):
                self.instance("closed")
                (self.fake / "odd").write_text(odd)
                status, output, errors = self.run_launcher("stop")
                self.assertEqual((status, output), (1, ""))
                self.assertIn(odd.split(" ", 1)[1], errors)
                self.assertEqual(self.instance(), "closed")
        for more in (f"  WARN: The locale is not UTF-8.\n{none}", f"{none}\nDead instances:\n - y227bjqt\n - 4m97bjqt\n"):
            with self.subTest(more):
                (self.fake / "odd").write_text(f"255 {more}")
                self.assertEqual(self.run_launcher("stop"), (0, "", ""))

    def test_stop_understands_a_quoted_path(self):
        checkout = self.root / 'a "quoted" \\ checkout'
        for name in ("bin/quickshell-launcher", "quickshell/launcher/shell.qml"):
            (checkout / name).parent.mkdir(parents=True)
            shutil.copy(PROJECT / name, checkout / name)
        quoted = str(checkout / "quickshell/launcher/shell.qml").replace("\\", "\\\\").replace('"', '\\"')
        (self.fake / "odd").write_text(f'255 No running instances for "{quoted}"')
        self.assertEqual(self.run_launcher("stop", program=checkout / "bin/quickshell-launcher"), (0, "", ""))

    @unittest.skipUnless(shutil.which("qs"), "qs is missing")
    def test_stop_understands_how_the_real_qs_quotes_a_path(self):
        write_executable(self.root / "bin/qs", f'#!{shutil.which("bash")}\nexec {shutil.which("qs")} "$@"\n')
        for name in ("tab\t", "line\nbreak", 'a "quoted" \\ ü &',
                     # Qt has names for some of them and writes the others as a number.
                     "".join(map(chr, (*range(1, 32), 127))) + "f"):
            with self.subTest(name):
                checkout = self.root / "checkouts" / name
                for file in ("bin/quickshell-launcher", "quickshell/launcher/shell.qml"):
                    (checkout / file).parent.mkdir(parents=True)
                    shutil.copy(PROJECT / file, checkout / file)
                self.assertEqual(self.run_launcher("stop", program=checkout / "bin/quickshell-launcher"), (0, "", ""))

    def test_a_monitor_name_is_never_an_option(self):
        self.instance("closed")
        for command, name in (("toggle", "-h"), ("toggle", "--help"), ("open", "-1")):
            with self.subTest(name):
                self.assertEqual(self.run_launcher(command, name), (0, "", ""))
                self.assertEqual(self.functions()[-1], [command, name])
        self.assertEqual((self.instance(), self.starts()), ("open", []))

    def test_flatpak_directories(self):
        own = str(self.home / FLATPAK)
        for given, expected in (
            (None, f"{own}:{SYSTEM_FLATPAK}:/usr/local/share:/usr/share"),
            ("", f"{own}:{SYSTEM_FLATPAK}:/usr/local/share:/usr/share"),
            ("/opt/share:/usr/share", f"{own}:{SYSTEM_FLATPAK}:/opt/share:/usr/share"),
            (f"/usr/share:{SYSTEM_FLATPAK}/", f"{own}:/usr/share:{SYSTEM_FLATPAK}/"),
            (f"{own}:/usr/share:{SYSTEM_FLATPAK}", f"{own}:/usr/share:{SYSTEM_FLATPAK}"),
        ):
            with self.subTest(given):
                self.environment.pop("XDG_DATA_DIRS", None)
                if given is not None:
                    self.environment["XDG_DATA_DIRS"] = given
                self.run_launcher("start")
                self.assertEqual(self.starts()[-1]["data_dirs"], expected)
                self.run_launcher("stop")

    def test_backend_commands(self):
        for command in ("refresh-data", "import-wofi"):
            status, output, _ = self.run_launcher(command)
            self.assertEqual((status, output.splitlines()),
                             (7, [str(PROJECT.resolve()), "-B", "-m", "backend.cli", command]))
        self.assertEqual(self.calls(), [])

    def test_usage_errors(self):
        for arguments in ([], ["frobnicate"], ["toggle", "DP-1", "extra"], ["open", "a", "b"], ["close", "DP-1"],
                          ["status", "x"], ["refresh-data", "x"]):
            with self.subTest(arguments):
                status, output, errors = self.run_launcher(*arguments)
                self.assertEqual((status, output), (2, ""))
                self.assertIn("Usage: quickshell-launcher", errors)
        status, output, errors = self.run_launcher("--help")
        self.assertEqual((status, errors), (0, ""))
        self.assertIn("toggle [monitor]", output)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()

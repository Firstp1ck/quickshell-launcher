"""The parts of the AppImage that need no build: AppRun, serve.sh and install.py, in a bundle with a fake qs."""

import fcntl
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from unittest import mock

from backend.version import __version__
from tests.support import PROJECT, desktop_entry, wait_until, write_executable, write_text
from tests.test_wrapper import FAKE_QS

# The bundled Python gets PYTHONHOME, which the Python of this computer must not follow.
PYTHON = f'#!/bin/sh\nexec "{sys.executable}" -B -E "$@"\n'
MARKER = "# Managed by Quickshell Launcher\n"
# Runs install.py with a problem. `at_swap` is called when the new copy is about to move to its place, and
# `before_command` when it is there. Without `atomic` the file system cannot swap two directories.
INSTALL_WITH = """
import os, sys
sys.path.insert(0, os.environ["PROGRAM"])
import install
nothing = at_swap = before_command = lambda: None
atomic = True
{problem}
real_exchange, real_rename, real_write = install.exchange, install.Path.rename, install.write_command
def exchange(first, second):
    if not atomic:
        return False
    at_swap()
    return real_exchange(first, second)
def rename(path, target):
    if path.name == "new" and target.name == "app":
        at_swap()
    return real_rename(path, target)
def write_command(text):
    global before_command
    now, before_command = before_command, nothing
    now()
    return real_write(text)
def fail():
    raise OSError("no such luck")
install.exchange, install.Path.rename, install.write_command = exchange, rename, write_command
install.main(["--install"])
"""
RECORD = '#!/bin/sh\nenv -0 > "$RECORD/$$.new"\nmv "$RECORD/$$.new" "$RECORD/${0##*/}"\n'
START_BOTH = """
import os, sys
sys.path.insert(0, os.environ["PROGRAM"])
from backend.actions import LiveActions
from backend.apps import Gio, launch_application
LiveActions().web_search("anything")
assert launch_application(Gio.DesktopAppInfo.new_from_filename(os.environ["DESKTOP_FILE"]), None)
"""


class BundleTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="packaging test ")  # A space, as in some home directories.
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home, self.fake, self.runtime = self.root / "home", self.root / "fake", self.root / "runtime"
        for path in (self.home, self.fake, self.runtime):
            path.mkdir()
        self.command = self.home / ".local/bin/quickshell-launcher"
        self.data = self.home / ".local/share/quickshell-launcher"
        self.served = self.runtime / "quickshell-launcher-app"
        self.environment = {"PATH": f"{self.root / 'bin'}:/usr/bin:/bin", "HOME": str(self.home), "LC_ALL": "C.UTF-8",
                            "XDG_RUNTIME_DIR": str(self.runtime), "FAKE_QS": str(self.fake)}
        self.bundle = self.build("mounted")

    def build(self, name):
        """Lay out a bundle as build-appimage.sh does, with fakes for the programs."""
        bundle = self.root / name
        program = bundle / "usr/share/quickshell-launcher"
        ignore = shutil.ignore_patterns("__pycache__")
        for folder in ("bin", "backend", "quickshell/launcher"):
            shutil.copytree(PROJECT / folder, program / folder, ignore=ignore)
        for file in ("serve.sh", "install.py"):
            shutil.copy(PROJECT / "packaging" / file, program)
        shutil.copy(PROJECT / "packaging/AppRun", bundle)
        # The fake qs records the arguments; -E for the same reason as above.
        write_executable(bundle / "usr/bin/qs", FAKE_QS.replace(" -B\n", " -BE\n", 1))
        write_executable(bundle / "usr/bin/python3", PYTHON)
        write_executable(bundle / "usr/bin/gio-launch-desktop", '#!/bin/sh\nexec "$@"\n')
        return bundle

    def run_bundle(self, *arguments, program=None, **variables):
        done = subprocess.run([program or self.bundle / "AppRun", *arguments], env={**self.environment, **variables},
                              cwd=self.root, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40)
        return done.returncode, done.stdout, done.stderr

    def succeed(self, *arguments, **options):
        status, output, errors = self.run_bundle(*arguments, **options)
        self.assertEqual(status, 0, errors)
        self.assertEqual(errors, "")
        return output

    def configurations(self):
        """Return the configuration path of every call of qs so far."""
        calls = [json.loads(line)["arguments"] for line in (self.fake / "calls").read_text().splitlines()]
        return {arguments[arguments.index("-p") + 1] for arguments in calls}


class EnvironmentTest(BundleTestCase):
    maxDiff = None

    def setUp(self):
        super().setUp()
        self.record = self.root / "record"
        self.record.mkdir()
        for name in ("xdg-open", "application"):
            write_executable(self.root / "bin" / name, RECORD)
        entry = desktop_entry(self.root / "system", "application", extra="Exec=application\n")
        self.program = self.bundle / "usr/share/quickshell-launcher"
        # AppRun ends in this command, so what it starts has the environment of the launcher.
        write_executable(self.program / "bin/quickshell-launcher", '#!/bin/sh\nexec python3 -c "$CODE"\n')
        self.environment.update(RECORD=str(self.record), DESKTOP_FILE=str(entry), PROGRAM=str(self.program), CODE=START_BOTH)

    def started(self, name):
        path = self.record / name
        wait_until(path.exists, message=f"{name} was not started")
        environment = dict(line.split("=", 1) for line in path.read_text().split("\0") if line)
        # The shell of the fake, Gio and the search for Flatpak applications add these.
        return {key: value for key, value in environment.items()
                if key not in {"PWD", "SHLVL", "_", "OLDPWD", "XDG_DATA_DIRS"} and not key.startswith("GIO_LAUNCHED_DESKTOP_FILE")}

    def check_started_programs(self):
        self.succeed()
        for name in ("xdg-open", "application"):
            with self.subTest(name):
                self.assertEqual(self.started(name), self.environment)

    def test_started_programs_get_the_environment_of_the_desktop(self):
        self.check_started_programs()

    def test_values_of_the_desktop_come_back(self):
        self.environment.update(PYTHONPATH="/desktop python", QT_PLUGIN_PATH="/a:/b c", QS_ICON_THEME="Papirus",
                                FONTCONFIG_FILE="", GIO_MODULE_DIR="$(false) `false` \"quoted\"", SSL_CERT_FILE="/own.crt")
        self.check_started_programs()

    def test_a_call_by_the_launcher_itself_keeps_the_values_of_the_desktop(self):
        again = f'exec "{self.bundle}/AppRun"'
        write_executable(self.program / "bin/quickshell-launcher",
                         f'#!/bin/sh\n[ -n "${{AGAIN:-}}" ] || {{ AGAIN=1; export AGAIN; {again}; }}\n'
                         'unset AGAIN\nexec python3 -c "$CODE"\n')
        self.environment["QML_IMPORT_PATH"] = "/desktop/qml"
        self.check_started_programs()

    def test_every_change_of_apprun_is_undone(self):
        """A variable that AppRun or serve.sh sets has to be in the list that hostenv.py works through."""
        text = "".join((PROJECT / "packaging" / name).read_text() for name in ("AppRun", "serve.sh"))
        listed = set(" ".join(re.findall(r'ours="(?:\$ours )?([A-Z0-9_ ]+)"', text)).split())
        listed |= set(re.search(r'CHANGED="\$ours ([A-Z0-9_ ]+)"', text)[1].split())
        changed = set()
        for line in re.findall(r"\b(?:export|unset) ([^;\n]*)", text):
            changed |= set(re.findall(r"(?:^|\s)([A-Z][A-Z0-9_]+)(?==|\s|$)", re.sub(r'"[^"]*"', "", line)))
        self.assertGreater(len(changed), 8)
        self.assertEqual(changed - listed, {"QUICKSHELL_LAUNCHER_CHANGED"} & changed)


class InstanceTest(BundleTestCase):
    def test_calls_of_different_mounts_reach_one_instance(self):
        other = self.build("another mount")
        self.succeed("toggle")
        self.assertEqual((self.fake / "instance").read_text(), "open")
        self.succeed("toggle", program=other / "AppRun")
        self.assertEqual((self.fake / "instance").read_text(), "closed")
        self.assertEqual(self.configurations(), {str(self.served / "quickshell/launcher/shell.qml")})
        self.assertTrue((self.served / "backend/helper.py").is_file())

    def test_a_start_replaces_the_files_of_an_older_version(self):
        self.succeed("start")
        self.succeed("stop")
        write_text(self.served / "backend/left_over.py", "")
        self.succeed("start")
        self.assertFalse((self.served / "backend/left_over.py").exists())

    def test_a_start_does_not_touch_directories_of_others(self):
        elsewhere = self.root / "elsewhere"
        write_text(elsewhere, MARKER)
        marker = self.served / ".quickshell-launcher"
        for name, make in (("none", lambda: None), ("symlink", lambda: marker.symlink_to(elsewhere)),
                           ("other text", lambda: marker.write_text("of somebody else"))):
            with self.subTest(marker=name):
                write_text(self.served / "file", "of somebody else")
                make()
                status, _, errors = self.run_bundle("start")
                self.assertTrue((self.served / "file").exists())
                self.assertEqual(status, 1)
                self.assertIn("belongs to something else", errors)
            shutil.rmtree(self.served)

    def test_a_start_removes_only_its_own_leftovers(self):
        write_text(self.runtime / "quickshell-launcher-app.new/file", "of somebody else")
        write_text(self.runtime / "quickshell-launcher-app.abcdef/file", "of somebody else")
        write_text(self.runtime / "quickshell-launcher-app.uvwxyz/.quickshell-launcher", MARKER)
        self.succeed("start")
        self.assertEqual({path.name for path in self.runtime.glob("quickshell-launcher-app*")},
                         {f"quickshell-launcher-app{end}" for end in ("", ".new", ".abcdef")})

    def test_a_start_that_cannot_copy_keeps_the_files_that_are_there(self):
        self.succeed("start")
        self.succeed("stop")
        shutil.rmtree(self.bundle / "usr/share/quickshell-launcher/quickshell")
        status, _, errors = self.run_bundle("start")
        self.assertEqual(status, 1)
        self.assertIn("could not be copied", errors)
        self.assertTrue((self.served / "quickshell/launcher/shell.qml").is_file())
        self.assertEqual([path.name for path in self.runtime.glob("quickshell-launcher-app*")], [self.served.name])

    def test_stop_and_status_before_the_first_start(self):
        self.assertEqual(self.run_bundle("status"), (1, "stopped\n", ""))
        self.succeed("stop")
        self.assertFalse(self.served.exists())

    def test_an_unpacked_call_starts_nothing_that_would_lose_its_files(self):
        unpacked = self.build("appimage_extracted_0123456789abcdef")
        status, output, errors = self.run_bundle("toggle", program=unpacked / "AppRun")
        self.assertEqual((status, output), (1, ""))
        self.assertIn("--appimage-extract-and-run --install", errors)
        self.assertFalse(self.served.exists())
        # An instance of the installed command can be reached that way all the same.
        self.succeed("start")
        self.succeed("toggle", program=unpacked / "AppRun")

    def test_the_icon_theme_of_the_desktop_is_found(self):
        write_executable(self.bundle / "usr/bin/qs", '#!/bin/sh\necho "${QS_ICON_THEME-unset}" >> "$FAKE_QS/themes"\nexit 1\n')
        config = self.home / ".config"
        cases = (({}, None, "unset"), ({}, ("gtk-3.0/settings.ini", "gtk-icon-theme-name=Papirus Dark"), "Papirus Dark"),
                 ({"QT_QPA_PLATFORMTHEME": "qt6ct"}, ("qt6ct/qt6ct.conf", "icon_theme=breeze"), "breeze"),
                 ({"QS_ICON_THEME": "own"}, None, "own"), ({"QT_QPA_PLATFORMTHEME": "kde"}, None, "unset"))
        for variables, file, expected in cases:
            with self.subTest(expected, **variables):
                if file:
                    write_text(config / file[0], f"[Settings]\n{file[1]}\n")
                self.run_bundle("start", **variables)
                self.assertEqual((self.fake / "themes").read_text().splitlines()[-1], expected)


class InstallTest(BundleTestCase):
    def test_install_use_and_uninstall(self):
        self.assertIn(__version__, self.succeed("--install"))
        shutil.rmtree(self.bundle)  # From here on only the unpacked copy can answer.
        self.assertEqual(self.succeed("--version", program=self.command), f"{__version__}\n")
        self.succeed("toggle", program=self.command)
        self.assertEqual((self.fake / "instance").read_text(), "open")
        write_text(self.home / ".local/state/quickshell-launcher/history", "kept")
        self.succeed("--uninstall", program=self.command)
        self.assertFalse((self.fake / "instance").exists())
        self.assertFalse(self.command.exists() or self.data.exists())
        self.assertTrue((self.home / ".local/state/quickshell-launcher/history").exists())
        self.assertEqual(self.run_bundle("--uninstall", program=self.build("again") / "AppRun")[0], 1)

    def test_an_update_replaces_the_files_and_restarts_a_running_launcher(self):
        self.succeed("--install")
        write_text(self.data / "app/left-over", "")
        self.assertNotIn("started again", self.succeed("--install"))
        self.assertFalse((self.data / "app/left-over").exists())
        self.succeed("start", program=self.command)
        self.assertIn("started again", self.succeed("--install"))
        self.assertEqual((self.fake / "instance").read_text(), "closed")
        self.assertEqual([path.name for path in self.data.iterdir()], ["app"])

    def test_what_an_interrupted_update_left_is_removed(self):
        write_text(self.data / ".app-old/.quickshell-launcher", MARKER)
        write_text(self.data / ".app-old/new/file", "")
        write_text(self.data / ".app-foreign/file", "")
        self.succeed("--install")
        self.assertEqual({path.name for path in self.data.iterdir()}, {"app", ".app-foreign"})

    def install_with(self, problem):
        """Run an update that meets this problem."""
        program = self.bundle / "usr/share/quickshell-launcher"
        return subprocess.run([sys.executable, "-B", "-c", INSTALL_WITH.format(problem=problem)], cwd=self.root,
                              env={**self.environment, "PROGRAM": str(program), "APPDIR": str(self.bundle),
                                   "QUICKSHELL_LAUNCHER_SERVED": str(self.served)},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40)

    def play_instance(self):
        """Run a process with the marks of a launcher, which the fake qs knows nothing of."""
        instance = subprocess.Popen(["sleep", "60"], env={"PATH": "/usr/bin:/bin", "QUICKSHELL_LAUNCHER_START": "1",
                                                           "QUICKSHELL_LAUNCHER_SERVED": str(self.served)})
        self.addCleanup(instance.wait, 10)
        self.addCleanup(instance.kill)
        wait_until(lambda: b"SERVED" in Path(f"/proc/{instance.pid}/environ").read_bytes(), message="no instance")
        return instance

    def installed_before(self):
        self.succeed("--install")
        write_text(self.data / "app/before", "")

    def assert_old_installation(self):
        self.assertTrue((self.data / "app/before").exists())
        self.assertEqual([path.name for path in self.data.iterdir()], ["app"])
        self.assertEqual(self.succeed("--version", program=self.command), f"{__version__}\n")

    def test_a_failed_update_keeps_the_old_installation(self):
        self.installed_before()
        done = self.install_with("atomic = False; at_swap = lambda: fail()")
        self.assertIn("no such luck", done.stderr)
        self.assert_old_installation()

    def test_an_old_installation_that_only_staging_holds_is_recovered(self):
        self.installed_before()
        self.assertEqual(self.install_with("atomic = False; at_swap = lambda: os._exit(9)").returncode, 9)
        self.assertFalse((self.data / "app").exists())
        # The next update fails too, so what is there afterwards is the recovered copy.
        self.install_with("atomic = False; at_swap = lambda: fail()")
        self.assert_old_installation()

    def test_removal_after_an_interrupted_update_leaves_nothing(self):
        self.installed_before()
        self.assertEqual(self.install_with("atomic = False; at_swap = lambda: os._exit(9)").returncode, 9)
        self.succeed("--uninstall")
        self.assertFalse(self.command.exists() or self.data.exists())

    def test_an_update_that_fails_after_the_swap_is_undone(self):
        self.installed_before()
        self.succeed("start", program=self.command)
        for atomic in (True, False):
            with self.subTest(atomic=atomic):
                done = self.install_with(f"atomic = {atomic}; before_command = lambda: fail()")
                self.assertIn("no such luck", done.stderr)
                self.assertIn("what was there before is back. ", done.stderr)
                self.assert_old_installation()
                self.assertEqual((self.fake / "instance").read_text(), "closed")  # Started again.

    def test_an_update_whose_launcher_does_not_start_is_undone(self):
        self.installed_before()
        self.succeed("start", program=self.command)
        shutil.rmtree(self.bundle / "usr/share/quickshell-launcher/quickshell")
        status, _, errors = self.run_bundle("--install")
        self.assertEqual(status, 1)
        self.assertIn("The new version did not start", errors)
        self.assertNotIn("does not run now", errors)
        self.assert_old_installation()
        self.assertEqual((self.fake / "instance").read_text(), "closed")

    def test_a_first_installation_that_fails_leaves_nothing(self):
        self.assertIn("no such luck", self.install_with("before_command = lambda: fail()").stderr)
        self.assertFalse(self.command.exists() or self.data.exists())

    def test_the_command_works_after_an_update_that_was_cut_off(self):
        self.installed_before()
        for when in ("at_swap", "before_command"):
            with self.subTest(when):
                self.assertEqual(self.install_with(f"{when} = lambda: os._exit(9)").returncode, 9)
                self.assertEqual(self.succeed("--version", program=self.command), f"{__version__}\n")
        self.succeed("--install")
        self.assertEqual([path.name for path in self.data.iterdir()], ["app"])

    def test_an_undo_that_is_cut_off_keeps_a_working_command(self):
        self.installed_before()
        # The first swap is the update, the second one its undoing.
        for swap in (1, 2):
            with self.subTest(swap=swap):
                self.install_with(f"""before_command = lambda: fail()
swap, count = install.exchange, [0]
def swap_and_end(first, second):
    done = swap(first, second)
    count[0] += 1
    if count[0] == {swap}:
        os._exit(9)
    return done
install.exchange = swap_and_end""")
                self.assertEqual(self.succeed("--version", program=self.command), f"{__version__}\n")
        self.succeed("--install")
        self.assertEqual([path.name for path in self.data.iterdir()], ["app"])

    def test_a_closed_terminal_undoes_the_update(self):
        self.installed_before()
        for atomic in (True, False):
            for name in ("SIGHUP", "SIGTERM", "SIGINT"):
                with self.subTest(name, atomic=atomic):
                    done = self.install_with(f"import signal; atomic = {atomic}; "
                                             f"before_command = lambda: os.kill(os.getpid(), signal.{name})")
                    self.assertIn("It was interrupted", done.stderr)
                    self.assert_old_installation()

    CONTROL = """
real_control, starts = install.control, []
def control(app, command, lock):
    answer = real_control(app, command, lock)
    if command == "start":
        starts.append(app)
        if len(starts) == 1:
            {then}
    return answer
install.control = control"""

    def test_a_signal_during_the_restart_does_not_mix_two_versions(self):
        self.installed_before()
        self.succeed("start", program=self.command)
        done = self.install_with("import signal" + self.CONTROL.format(then="os.kill(os.getpid(), signal.SIGTERM)"))
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertFalse((self.data / "app/before").exists())
        self.assertEqual([path.name for path in self.data.iterdir()], ["app"])
        self.succeed("status", program=self.command)

    def test_a_new_launcher_that_runs_is_stopped_before_the_update_is_undone(self):
        self.installed_before()
        self.succeed("start", program=self.command)
        done = self.install_with(self.CONTROL.format(then='return 1, "", "odd"'))
        self.assertIn("The new version did not start. odd", done.stderr)
        self.assert_old_installation()
        calls = [json.loads(line)["arguments"] for line in (self.fake / "calls").read_text().splitlines()]
        kinds = [next(kind for kind in ("kill", "ipc", "-n") if kind in call) for call in calls]
        last = [kind for kind in kinds if kind != "ipc"]
        self.assertEqual(last[-3:], ["kill", "kill", "-n"])  # The second one found no instance any more.
        self.succeed("status", program=self.command)

    def test_a_new_launcher_that_does_not_stop_keeps_its_files(self):
        self.installed_before()
        self.succeed("start", program=self.command)
        # The process comes with the new launcher, because the old one has to stop before.
        then = 'subprocess.Popen(["sleep", "30"], env=marks, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); (install.Path(os.environ["FAKE_QS"]) / "odd").write_text("1 qs says no"); return 1, "", "odd"'
        marks = ("import subprocess; marks = {'PATH': '/usr/bin:/bin', 'QUICKSHELL_LAUNCHER_START': '1', "
                 "'QUICKSHELL_LAUNCHER_SERVED': os.environ['QUICKSHELL_LAUNCHER_SERVED']}")
        self.assertIn("could not be undone", self.install_with(marks + self.CONTROL.format(then=then)).stderr)
        self.assertFalse((self.data / "app/before").exists())
        self.assertEqual([path.name for path in self.data.iterdir()], ["app"])

    def test_a_first_installation_that_was_cut_off_stays_usable(self):
        cut = "write = install.write_command; install.write_command = lambda text: (write(text), os._exit(9))"
        self.assertEqual(self.install_with(cut).returncode, 9)
        self.succeed("--version", program=self.command)
        self.assertIn("no such luck", self.install_with("before_command = lambda: fail()").stderr)
        self.succeed("--version", program=self.command)
        self.assertEqual([path.name for path in self.data.iterdir()], ["app"])

    def test_the_old_copy_stays_until_the_new_one_has_proven_itself(self):
        self.installed_before()
        self.assertEqual(self.install_with("before_command = lambda: os._exit(9)").returncode, 9)
        self.assertFalse((self.data / "app/before").exists())
        self.install_with("before_command = lambda: fail()")
        self.assert_old_installation()

    def test_the_command_finds_the_old_copy_between_two_renames(self):
        self.installed_before()
        self.succeed("start", program=self.command)
        self.assertEqual(self.install_with("atomic = False; at_swap = lambda: os._exit(9)").returncode, 9)
        self.assertFalse((self.data / "app").exists())
        self.assertEqual(self.succeed("--version", program=self.command), f"{__version__}\n")
        self.succeed("start", program=self.command)
        self.succeed("--uninstall", program=self.command)
        self.assertFalse(self.command.exists() or self.data.exists() or (self.fake / "instance").exists())

    def test_a_command_without_any_copy_says_so(self):
        self.succeed("--install")
        shutil.rmtree(self.data / "app")
        self.assertEqual(self.run_bundle("toggle", program=self.command)[0], 1)
        self.assertIn("install the AppImage again", self.run_bundle("toggle", program=self.command)[2])

    def test_a_process_that_qs_has_forgotten_prevents_changes(self):
        self.installed_before()
        self.succeed("start", program=self.command)
        self.play_instance()
        for option in ("--install", "--uninstall"):
            with self.subTest(option):
                status, _, errors = self.run_bundle(option)
                self.assertEqual(status, 1)
                self.assertIn("process of the running launcher does not end", errors)
                self.assertTrue((self.data / "app/before").exists() and self.command.exists())

    def test_no_launcher_starts_during_the_swap(self):
        self.installed_before()
        problem = ("import subprocess; before_command = lambda: print(subprocess.run(['flock', '-n', "
                   "os.environ['XDG_RUNTIME_DIR'] + '/quickshell-launcher.lock', 'true']).returncode)")
        done = self.install_with(problem)
        self.assertEqual((done.returncode, done.stdout.splitlines()[0]), (0, "1"), done.stderr)

    def test_the_launcher_takes_the_lock_over_at_any_number(self):
        path = self.runtime / "quickshell-launcher.lock"
        for number in (4, 9, 10, 12):
            with self.subTest(number):
                script = f'exec {number}>"$1"; flock -n {number} || exit 3; QUICKSHELL_LAUNCHER_LOCK={number} exec "$2" "$3"'
                for command in ("start", "stop"):
                    done = subprocess.run(["bash", "-c", script, "-", path, self.bundle / "AppRun", command], cwd=self.root,
                                          env=self.environment, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40)
                    self.assertEqual((done.returncode, done.stderr), (0, ""), command)
        # What is no open lock file is ignored.
        for wrong in ("77", "1", "x"):
            self.succeed("start", QUICKSHELL_LAUNCHER_LOCK=wrong)

    def test_the_installed_copy_stops_its_own_launcher(self):
        self.succeed("--install")
        self.succeed("start", program=self.command)
        write_executable(self.bundle / "usr/bin/qs", "#!/bin/sh\nexit 127\n")
        status, _, errors = self.run_bundle("--install")
        # The new copy cannot start, so the old one is back and runs.
        self.assertEqual(status, 1)
        self.assertIn("The new version did not start", errors)
        self.assertEqual((self.fake / "instance").read_text(), "closed")
        self.succeed("status", program=self.command)

    def test_a_launcher_that_no_qs_can_reach_prevents_changes(self):
        self.installed_before()
        self.succeed("start", program=self.command)
        self.play_instance()
        for bundle in (self.bundle, self.data / "app"):
            write_executable(bundle / "usr/bin/qs", "#!/bin/sh\nexit 127\n")
        for option in ("--install", "--uninstall"):
            for variables in ({}, {"XDG_RUNTIME_DIR": ""}):
                with self.subTest(option, **variables):
                    status, _, errors = self.run_bundle(option, **variables)
                    self.assertEqual(status, 1)
                    self.assertIn("cannot be stopped from here", errors)
                    self.assertTrue((self.data / "app/before").exists() and self.command.exists())

    def test_two_installations_do_not_disturb_each_other(self):
        program = self.bundle / "usr/share/quickshell-launcher/install.py"
        program.write_text(re.sub(r"(?m)^LOCK_SECONDS = \d+", "LOCK_SECONDS = 1", program.read_text()))
        write_text(self.data / ".app-busy/.quickshell-launcher", MARKER)
        write_text(self.data / ".app-busy/new/file", "")
        other = os.open(self.data, os.O_RDONLY)
        try:
            fcntl.flock(other, fcntl.LOCK_EX)
            for option in ("--install", "--uninstall"):
                with self.subTest(option):
                    status, _, errors = self.run_bundle(option)
                    self.assertEqual(status, 1)
                    self.assertIn("another installation or removal does not end", errors)
                    self.assertTrue((self.data / ".app-busy/new/file").exists())
        finally:
            os.close(other)
        self.succeed("--install")
        self.assertEqual([path.name for path in self.data.iterdir()], ["app"])

    def test_installations_at_the_same_time_all_succeed(self):
        calls = [subprocess.Popen([self.bundle / "AppRun", "--install"], env=self.environment, cwd=self.root,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                 for _ in range(4)]
        for call in calls:
            errors = call.communicate(timeout=60)[1]
            self.assertEqual((call.returncode, errors), (0, ""))
        self.assertEqual([path.name for path in self.data.iterdir()], ["app"])

    def test_a_marker_that_proves_nothing_protects_a_directory(self):
        elsewhere = self.root / "elsewhere"
        write_text(elsewhere, MARKER)
        for folder in (self.data / "app", self.data / ".app-foreign"):
            marker = folder / ".quickshell-launcher"
            for name, make in (("symlink", lambda: marker.symlink_to(elsewhere)),
                               ("other text", lambda: marker.write_text("of somebody else"))):
                with self.subTest(folder.name, marker=name):
                    write_text(folder / "file", "of somebody else")
                    make()
                    for option in ("--install", "--uninstall"):
                        self.run_bundle(option)
                        self.assertTrue((folder / "file").exists(), option)
                shutil.rmtree(self.data, ignore_errors=True)

    def test_a_command_that_is_a_symlink_is_not_ours(self):
        target = self.root / "elsewhere"
        write_text(target, "#!/bin/sh\n" + MARKER)
        self.command.parent.mkdir(parents=True)
        self.command.symlink_to(target)
        for option in ("--install", "--uninstall"):
            self.assertIn("belongs to something else", self.run_bundle(option)[2])
        self.assertTrue(self.command.is_symlink() and target.exists())

    def test_files_of_others_are_not_touched(self):
        for path in (self.command, self.data / "app/file"):
            with self.subTest(path.name):
                write_text(path, "of somebody else")
                for option in ("--install", "--uninstall"):
                    status, _, errors = self.run_bundle(option)
                    self.assertEqual(status, 1)
                    self.assertIn("belongs to something else", errors)
                self.assertEqual(path.read_text(), "of somebody else")
                path.unlink()

    def test_a_launcher_that_does_not_stop_prevents_the_update(self):
        self.succeed("--install")
        self.succeed("start", program=self.command)
        self.play_instance()
        write_text(self.data / "app/old", "")
        write_text(self.fake / "odd", "1 qs says no")
        status, _, errors = self.run_bundle("--install")
        self.assertEqual(status, 1)
        self.assertIn("Nothing was changed", errors)
        self.assertTrue((self.data / "app/old").exists())
        self.assertEqual([path.name for path in self.data.iterdir()], ["app"])

    def test_a_launcher_that_does_not_answer_is_ended_first(self):
        self.succeed("--install")
        self.succeed("start", program=self.command)
        write_text(self.fake / "hang", "")
        self.assertIn("started again", self.succeed("--install"))
        write_text(self.fake / "hang", "")
        self.succeed("--uninstall")
        self.assertFalse((self.fake / "instance").exists())

    def test_a_launcher_that_neither_answers_nor_stops_prevents_changes(self):
        self.succeed("--install")
        self.succeed("start", program=self.command)
        self.play_instance()
        write_text(self.data / "app/old", "")
        for name in ("hang", "frozen"):
            write_text(self.fake / name, "")
        for option in ("--install", "--uninstall"):
            with self.subTest(option):
                status, _, errors = self.run_bundle(option)
                self.assertEqual(status, 1)
                self.assertIn("Nothing was changed", errors)
                self.assertTrue((self.data / "app/old").exists() and self.command.exists())

    def test_a_launcher_that_still_loads_is_ended_first(self):
        self.succeed("--install")
        self.succeed("start", program=self.command)
        write_text(self.fake / "loading", "")
        self.succeed("--uninstall")
        self.assertFalse((self.fake / "loading").exists())

    def test_a_new_qs_that_always_fails_brings_the_old_launcher_back(self):
        self.installed_before()
        self.succeed("start", program=self.command)
        for status in (1, 126, 139):
            with self.subTest(status):
                write_executable(self.bundle / "usr/bin/qs", f"#!/bin/sh\nexit {status}\n")
                self.assertIn("The new version did not start", self.run_bundle("--install")[2])
                self.assert_old_installation()
                self.succeed("status", program=self.command)

    def test_a_launcher_that_ends_without_a_confirmation_counts_as_running(self):
        self.installed_before()
        self.succeed("start", program=self.command)  # `stop` does nothing before the first start.
        write_executable(self.bundle / "usr/bin/qs", "#!/bin/sh\nexit 126\n")
        old = self.data / "app/usr/bin/qs"
        works = old.read_text()
        # Seen by its qs, or only by its process; both end when they are told to, but qs reports an error.
        for seen in ("running", "stopped"):
            with self.subTest(status=seen):
                instance = self.play_instance()
                write_executable(old, f'''#!/bin/sh
case "$*" in
    *kill*) kill {instance.pid} 2>/dev/null; echo "an error"; exit 1 ;;
    *ipc*) [ {seen} = running ] && kill -0 {instance.pid} 2>/dev/null && echo closed; exit 0 ;;
esac
touch "$FAKE_QS/started"
exit 1
''')
                reaper = threading.Thread(target=instance.wait)
                reaper.start()
                status, output, errors = self.run_bundle("--install")
                reaper.join(10)
                self.assertEqual((status, output), (1, ""))
                self.assertIn("The new version did not start", errors)
                self.assertTrue((self.data / "app/before").exists())
                self.assertTrue((self.fake / "started").exists())  # The old one was asked to start again.
                (self.fake / "started").unlink()
        write_executable(old, works)
        self.assert_old_installation()

    def test_an_installation_whose_qs_always_fails_is_removable(self):
        write_executable(self.bundle / "usr/bin/qs", "#!/bin/sh\nexit 126\n")
        self.succeed("--install")
        self.assertEqual(self.run_bundle("start", program=self.command)[0], 1)
        self.succeed("--uninstall")
        self.assertFalse(self.command.exists() or self.data.exists())

    def test_an_installation_whose_qs_cannot_run_is_removable(self):
        write_executable(self.bundle / "usr/bin/qs", "#!/bin/sh\nexit 127\n")
        self.succeed("--install")
        self.assertEqual(self.run_bundle("start", program=self.command)[0], 1)
        self.succeed("--uninstall")
        self.assertFalse(self.command.exists() or self.data.exists())


class RuntimeSourcesTest(unittest.TestCase):
    """The sources of what is linked into the AppImage runtime, with a made-up library and a private aports."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="sources-test-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        folders = [self.root / name for name in ("app", "output", "work", "cache", "qt")]
        spec = importlib.util.spec_from_file_location("collect_notices", PROJECT / "packaging/collect-notices.py")
        self.collect = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "argv", ["collect-notices.py", *map(str, folders)]):
            spec.loader.exec_module(self.collect)
        self.collect.sources.mkdir(parents=True)

        archive = self.root / "cache/runtime-libraries/libone-1.tar.gz"
        archive.parent.mkdir(parents=True)
        with tarfile.open(archive, "w:gz") as tar:
            for name in ("libone-1/LICENSE", "libone-1/LGPL2.txt", "libone-1/one.c", "libone-1/tests/COPYING"):
                tar.addfile(tarfile.TarInfo(name), io.BytesIO(b""))
        self.checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.recipe = self.root / "recipe"
        self.write_recipe("-lone", self.checksum)

        aports = self.root / "aports"
        write_text(aports / "main/one/APKBUILD", "pkgver=1\n")
        write_text(aports / "main/one/fix.patch", "")
        write_text(aports / "main/other/APKBUILD", "")
        for command in (["init"], ["add", "."],
                        ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                         "commit", "-m", "One"]):
            subprocess.run(["git", "-C", aports, *command], check=True, capture_output=True, timeout=10)
        revision = subprocess.check_output(["git", "-C", aports, "rev-parse", "HEAD"], text=True, timeout=10).strip()
        for name, value in (("APORTS", f"file://{aports}"), ("ALPINE_PACKAGES", {"main/one": revision}),
                            ("RUNTIME_LIBRARIES", ["one"]),
                            ("RUNTIME_SOURCES", {archive.name: ("https://example.invalid/", self.checksum)})):
            setattr(self.collect, name, value)

    def write_recipe(self, libraries, checksum):
        write_text(self.recipe / "src/runtime/Makefile", f"CC = clang\nLIBS          = {libraries}\n")
        write_text(self.recipe / "scripts/common/install-dependencies.sh", f'echo "{checksum}  one.tar.gz" | sha256sum -c -\n')

    def test_sources_build_instructions_and_licenses_are_saved(self):
        self.collect.runtime_libraries(self.recipe)

        def files(folder):
            return {str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file()}
        self.assertEqual(files(self.collect.sources / "type2-runtime-libraries"),
                         {"libone-1.tar.gz", "aports/main/one/APKBUILD", "aports/main/one/fix.patch", "aports/one-revision.txt"})
        self.assertEqual(files(self.collect.notices / "AppImage-runtime"), {"libone-1/LICENSE", "libone-1/LGPL2.txt"})

    def test_a_runtime_with_other_parts_stops_the_build(self):
        for libraries, checksum in (("-lone -ltwo", self.checksum), ("-lone", "0" * 64), ("-lone", "")):
            with self.subTest(libraries, checksum=checksum):
                self.write_recipe(libraries, checksum)
                with self.assertRaisesRegex(RuntimeError, "The AppImage runtime"):
                    self.collect.runtime_libraries(self.recipe)


class ReleaseFilesTest(unittest.TestCase):
    def test_the_documentation_names_the_current_version(self):
        name = f"Quickshell_Launcher-{__version__}-x86_64.AppImage"
        for file in ("README.md", f"releases/v{__version__}.md"):
            with self.subTest(file):
                text = (PROJECT / file).read_text()
                self.assertTrue(name in text, f"{file} does not name {name}")
                self.assertEqual(set(re.findall(r"Quickshell_Launcher-[\d.]+-x86_64\.AppImage", text)), {name})

    def test_the_workflow_starts_by_hand_and_uses_fixed_actions(self):
        text = (PROJECT / ".github/workflows/appimage.yml").read_text()
        self.assertEqual(re.findall(r"^  (\w+):$", text[:text.index("\npermissions:")], re.MULTILINE), ["workflow_dispatch"])
        uses = re.findall(r"uses: (\S+)", text)
        self.assertTrue(uses)
        for action in uses:
            self.assertRegex(action, r"@[0-9a-f]{40}$")

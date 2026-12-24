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
import signal
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

from backend.version import __version__
from tests.support import PROJECT, desktop_entry, wait_until, write_executable, write_text
from tests.test_wrapper import FAKE_QS

# The bundled Python gets PYTHONHOME, which the Python of this computer must not follow.
PYTHON = f'#!/bin/sh\nexec "{sys.executable}" -B -E "$@"\n'
MARKER = "# Managed by Quickshell Launcher\n"
# Here the instance is a process too, because that is what install.py and serve.sh look for. It has the environment of the
# qs that started it. A zombie has no command line.
PROCESS = """
process = root / "process"
if arguments == ["--version"]:
    sys.exit()
def lives():
    try:
        return bool(pathlib.Path("/proc", process.read_text(), "cmdline").read_bytes())
    except OSError:
        return False
if not lives():
    (root / "instance").unlink(missing_ok=True)
if "kill" in arguments and lives() and not (root / "odd").exists() and not (root / "frozen").exists():
    os.kill(int(process.read_text()), signal.SIGTERM)
if "ipc" not in arguments and "kill" not in arguments:
    import subprocess
    code = "import signal, time; " + "signal.signal(signal.SIGTERM, signal.SIG_IGN); " * (root / "stubborn").exists() + "time.sleep(60)"
    process.write_text(str(subprocess.Popen([sys.executable, "-E", "-c", code], start_new_session=True, cwd="/",
                                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).pid))
"""
# Runs install.py with a problem: `at` maps the name of a function in it to what happens instead of calling it.
INSTALL_WITH = """
import os, signal, sys
sys.path.insert(0, os.environ["PROGRAM"])
import install
def fail(*_, **__):
    raise OSError("no such luck")
def end(*_, **__):
    os._exit(9)
def tell(number):
    return lambda *_, **__: os.kill(os.getpid(), number)
{problem}
sys.exit(install.main(["--install"]))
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
        self.addCleanup(self.end_process)

    def process(self):
        """Return the process of the instance that was started last."""
        return int((self.fake / "process").read_text())

    def end_process(self):
        if (self.fake / "process").exists() and self.lives(self.process()):
            os.kill(self.process(), signal.SIGKILL)

    @staticmethod
    def lives(process):
        try:
            return bool(Path(f"/proc/{process}/cmdline").read_bytes())
        except OSError:
            return False

    @staticmethod
    def variable(process, name):
        entries = Path(f"/proc/{process}/environ").read_bytes().decode().split("\0")
        return dict(entry.split("=", 1) for entry in entries if entry)[name]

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
        write_executable(bundle / "usr/bin/qs", FAKE_QS.replace(" -B\n", " -BE\n", 1).replace("with open", PROCESS + "with open", 1))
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

    def test_a_start_ends_an_instance_that_answers_nobody_before_it_takes_its_files(self):
        self.succeed("start")
        first = self.process()
        (self.fake / "instance").unlink()  # From here on qs knows nothing of it.
        self.succeed("start", program=self.build("another mount") / "AppRun")
        self.assertFalse(self.lives(first))
        self.assertTrue(self.lives(self.process()))

    def test_every_display_has_an_instance_of_its_own(self):
        self.succeed("start", WAYLAND_DISPLAY="wayland-1")
        first = self.process()
        (self.fake / "instance").unlink()  # The real qs finds none for another display.
        self.succeed("start", WAYLAND_DISPLAY=str(self.runtime / "wayland-2"))
        self.addCleanup(os.kill, first, signal.SIGKILL)
        self.assertTrue(self.lives(first) and self.lives(self.process()))
        self.assertEqual({path.name for path in self.runtime.glob("quickshell-launcher-app*")},
                         {"quickshell-launcher-app-wayland-1", "quickshell-launcher-app-wayland-2"})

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
    def installed(self):
        """Return the directories of the copies and the one that is installed."""
        names = sorted(path.name for path in self.data.iterdir() if path.name != "app") if self.data.exists() else []
        return names, os.readlink(self.data / "app") if (self.data / "app").is_symlink() else None

    def assert_only(self, copy=None):
        """Check that one copy is there, this one if it is given, that it is installed and that the command works."""
        names, current = self.installed()
        self.assertEqual(names, [copy or current])
        self.assertEqual(current, copy or current)
        self.assertEqual(self.succeed("--version", program=self.command), f"{__version__}\n")

    def install_first(self, start=True):
        """Install, start the launcher, and return the name of the copy."""
        self.succeed("--install")
        if start:
            self.succeed("start", program=self.command)
        return self.installed()[1]

    def assert_runs_from(self, copy):
        self.assertTrue(self.lives(self.process()))
        self.assertEqual(self.variable(self.process(), "APPDIR"), str(self.data / copy))
        self.succeed("status", program=self.command)

    def install_with(self, problem):
        """Run an installation that meets this problem."""
        program = self.bundle / "usr/share/quickshell-launcher"
        done = subprocess.run([sys.executable, "-B", "-c", INSTALL_WITH.format(problem=problem)], cwd=self.root,
                              env={**self.environment, "PROGRAM": str(program), "APPDIR": str(self.bundle),
                                   "QUICKSHELL_LAUNCHER_SERVED": str(self.served)},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        return done.returncode, done.stderr

    def refuse(self, *arguments, **options):
        status, output, errors = self.run_bundle(*arguments, **options)
        self.assertEqual((status, output), (1, ""), errors)
        return errors

    def test_install_use_and_uninstall(self):
        self.assertIn(__version__, self.succeed("--install"))
        shutil.rmtree(self.bundle)  # From here on only the unpacked copy can answer.
        self.assert_only()
        self.succeed("toggle", program=self.command)
        self.assertEqual((self.fake / "instance").read_text(), "open")
        write_text(self.home / ".local/state/quickshell-launcher/history", "kept")
        self.succeed("--uninstall", program=self.command)
        self.assertFalse(self.lives(self.process()))
        self.assertFalse(self.command.exists() or self.data.exists())
        self.assertTrue((self.home / ".local/state/quickshell-launcher/history").exists())
        self.assertIn("no installation", self.refuse("--uninstall", program=self.build("again") / "AppRun"))

    def test_an_update_restarts_only_a_running_launcher(self):
        first = self.install_first(start=False)
        self.assertNotIn("started again", self.succeed("--install"))
        second = self.installed()[1]
        self.assertNotEqual(second, first)
        self.assert_only(second)
        self.succeed("start", program=self.command)
        old = self.process()
        self.assertIn("started again", self.succeed("--install"))
        self.assert_only()
        self.assertFalse(self.lives(old))
        self.assert_runs_from(self.installed()[1])

    def test_the_installed_copy_installs_itself_again(self):
        first = self.install_first()
        for damaged in ("", "root='\napp=", "root=\napp="):
            self.command.write_text("#!/bin/sh\n" + MARKER + damaged)
            self.succeed("--install", program=self.data / "app/AppRun")
            self.assert_only(first)
        self.assert_runs_from(first)

    def test_an_update_that_fails_or_is_cut_off_changes_nothing(self):
        first = self.install_first()
        for step in ("shutil.copytree", "control", "start_from", "write_command", "os.sync", "switch"):
            for what in ("fail", "end"):
                with self.subTest(step, what=what):
                    status, errors = self.install_with(f"install.{step} = {what}")
                    self.assertEqual(status, 9 if what == "end" else 1, errors)
                    self.assertEqual("no such luck" in errors, what == "fail", errors)
                    self.assertEqual(self.installed()[1], first)
                    self.succeed("start", program=self.command)
                    if what == "fail":
                        self.assert_only(first)
                        self.assert_runs_from(first)
        self.succeed("--install")
        self.assert_only()

    def test_a_first_installation_that_fails_leaves_nothing(self):
        for step in ("shutil.copytree", "write_command", "switch"):
            with self.subTest(step):
                self.assertIn("no such luck", self.install_with(f"install.{step} = fail")[1])
                self.assertFalse(self.command.exists() or self.data.exists())

    def test_a_first_installation_that_was_cut_off_can_be_repeated_and_removed(self):
        for step in ("shutil.copytree", "write_command", "switch", "remove_unused"):
            for option in ("--install", "--uninstall"):
                with self.subTest(step, option=option):
                    self.assertEqual(self.install_with(f"install.{step} = end")[0], 9)
                    self.succeed(option)
                    if option == "--install":
                        self.assert_only()
                        self.succeed("--uninstall")
                    self.assertFalse(self.command.exists() or self.data.exists())

    def test_a_removal_that_was_cut_off_can_be_finished(self):
        self.install_first(start=False)
        copy = self.data / self.installed()[1]
        self.command.unlink()
        (self.data / "app").unlink()
        copy.rename(self.data / copy.name.replace("unpacked-", "removed-"))
        self.succeed("--uninstall")
        self.assertFalse(self.data.exists())

    def test_a_closed_terminal_changes_nothing(self):
        first = self.install_first()
        old = self.process()
        for name in ("SIGHUP", "SIGTERM", "SIGINT"):
            with self.subTest(name):
                status, errors = self.install_with(f"install.shutil.copytree = tell(signal.{name})")
                self.assertNotEqual(status, 0)
                self.assert_only(first)
                self.assertTrue(self.lives(old), errors)

    def test_a_closed_terminal_during_the_restart_does_not_stop_the_update(self):
        first = self.install_first()
        for name in ("SIGHUP", "SIGTERM", "SIGINT"):
            with self.subTest(name):
                self.assertEqual(self.install_with(f"""real = install.start_from
def start_from(copy):
    tell(signal.{name})()
    real(copy)
install.start_from = start_from"""), (0, ""))
                self.assert_only()
                self.assertNotEqual(self.installed()[1], first)
                self.assert_runs_from(self.installed()[1])

    def test_a_new_version_that_does_not_run_here_replaces_nothing(self):
        first = self.install_first()
        old = self.process()
        good = (self.bundle / "usr/bin/qs").read_text()
        for status in (1, 126, 127, 139):
            with self.subTest(qs=status):
                write_executable(self.bundle / "usr/bin/qs", f"#!/bin/sh\nexit {status}\n")
                self.assertIn("does not work here", self.refuse("--install"))
        write_executable(self.bundle / "usr/bin/qs", good)
        write_text(self.bundle / "usr/share/quickshell-launcher/backend/helper.py", "import no_such_module\n")
        self.assertIn("no_such_module", self.refuse("--install"))
        self.assert_only(first)
        self.assertTrue(self.lives(old))  # It was not even interrupted.

    def test_a_new_version_that_does_not_start_brings_the_old_launcher_back(self):
        first = self.install_first()
        launcher = self.bundle / "usr/share/quickshell-launcher/bin/quickshell-launcher"
        launcher.write_text(re.sub(r"(?m)^HELPER_SECONDS=\d+", "HELPER_SECONDS=2", launcher.read_text()))
        serve = self.bundle / "usr/share/quickshell-launcher/serve.sh"
        works = serve.read_text()
        # Without an instance, with one whose helper never answers, and with one that ignores the end signal.
        for name, extra in (("nothing", "fail 'no such luck'\n"), ("helpless", 'touch "$FAKE_QS/helpless"\n'),
                            ("stubborn", 'touch "$FAKE_QS/helpless" "$FAKE_QS/stubborn"\n')):
            with self.subTest(name):
                serve.write_text(extra + works)
                # The old version has none of these problems.
                old = self.data / first / "usr/share/quickshell-launcher/serve.sh"
                old.write_text('rm -f "$FAKE_QS/helpless" "$FAKE_QS/stubborn"\n' + works)
                errors = self.refuse("--install")
                self.assertIn("The new version did not start", errors)
                self.assertNotIn("does not run now", errors)
                self.assert_only(first)
                self.assert_runs_from(first)

    def test_an_old_launcher_that_starts_in_between_is_replaced(self):
        self.install_first()
        status, errors = self.install_with("""import subprocess
real, calls = install.control, []
def control(copy, command, *seconds):
    if command == "start" and not calls:
        calls.append(real(install.data_folder() / "app", "start"))
    return real(copy, command, *seconds)
install.control = control""")
        self.assertEqual((status, errors), (0, ""))
        self.assert_only()
        self.assert_runs_from(self.installed()[1])

    def test_a_copy_stays_while_a_launcher_runs_from_it(self):
        first = self.install_first()
        old = self.process()
        other = self.root / "other session"
        other.mkdir()
        # The update belongs to another session and leaves the launcher of this one alone.
        self.assertNotIn("started again", self.succeed("--install", XDG_RUNTIME_DIR=str(other)))
        self.assertTrue(self.lives(old))
        names, current = self.installed()
        self.assertEqual(set(names), {first, current})
        self.assertNotEqual(current, first)
        self.assertTrue((self.data / first / "AppRun").exists())
        self.assertIn("still runs the old version", self.succeed("--install", XDG_RUNTIME_DIR=str(other)))
        # Without a session it is the same.
        self.succeed("--install", XDG_RUNTIME_DIR="")
        self.assertIn(first, self.installed()[0])
        self.assertIn("started again", self.succeed("--install"))
        self.assert_only()

    def test_a_removal_ends_the_launchers_of_all_sessions(self):
        for runtime in ("other", ""):
            with self.subTest(runtime):
                self.install_first()
                other = self.root / runtime if runtime else ""
                if other:
                    other.mkdir()
                self.succeed("--uninstall", XDG_RUNTIME_DIR=str(other))
                self.assertFalse(self.lives(self.process()) or self.data.exists() or self.command.exists())

    def check_a_launcher_that(self, problem):
        """Replace and remove a launcher that qs cannot end or that ignores the signal to end."""
        for option in ("--install", "--uninstall"):
            with self.subTest(option):
                if problem == "stubborn":
                    write_text(self.fake / problem, "")
                self.install_first()
                old = self.process()
                write_text(self.fake / problem, "1 qs says no")
                self.succeed(option)
                self.assertFalse(self.lives(old))
                (self.fake / problem).unlink(missing_ok=True)

    def test_a_launcher_that_qs_cannot_end(self):
        self.check_a_launcher_that("frozen")

    def test_a_launcher_that_qs_gives_an_odd_answer_about(self):
        self.check_a_launcher_that("odd")

    def test_a_launcher_that_ignores_the_signal_to_end(self):
        self.check_a_launcher_that("stubborn")

    def check_damage(self, damage):
        """Repair and remove an installation whose copy was damaged while the launcher ran."""
        for option in ("--install", "--uninstall"):
            with self.subTest(option):
                damage(self.data / self.install_first())
                (self.fake / "instance").unlink()  # So the command has to start it.
                self.refuse("toggle", program=self.command)
                self.succeed(option)
                if option == "--install":
                    self.assert_only()
        self.assertFalse(self.data.exists() or self.command.exists())

    def test_an_apprun_that_is_not_executable(self):
        self.check_damage(lambda copy: (copy / "AppRun").chmod(0o644))

    def test_a_qs_that_does_not_run(self):
        self.check_damage(lambda copy: write_executable(copy / "usr/bin/qs", "#!/bin/sh\nexit 126\n"))

    def test_a_copy_that_was_restored_only_in_part(self):
        def damage(copy):
            (copy / "AppRun").unlink()
            (copy / ".quickshell-launcher").unlink()

        self.install_first()
        first = self.data / self.installed()[1]
        damage(first)
        self.succeed("--install")
        self.assertNotEqual(self.installed()[1], first.name)
        self.succeed("--version", program=self.command)
        self.assertTrue(first.exists())  # Nothing says any more that all of it is ours.

    def test_a_copy_that_is_gone(self):
        self.check_damage(shutil.rmtree)

    def test_a_command_without_its_copy_says_so(self):
        shutil.rmtree(self.data / self.install_first(start=False))
        self.assertIn("install the AppImage again", self.refuse("toggle", program=self.command))

    def test_a_launcher_that_cannot_be_ended_prevents_changes(self):
        first = self.install_first()
        for option, call in (("--install", "main"), ("--uninstall", "main")):
            with self.subTest(option):
                status, errors = self.install_with(f"""install.END_SECONDS = 0.2
install.os.kill = lambda *_: None
main = install.main
install.main = lambda _: main(["{option}"])
_ = install.InstallError
try:
    install.main([])
except install.InstallError as error:
    sys.exit(str(error))""")
                self.assertEqual(status, 1)
                self.assertIn("Nothing was changed. The running launcher does not end", errors)
                self.assert_only(first)
                self.assert_runs_from(first)

    def test_a_check_that_hangs_ends_with_all_its_processes(self):
        write_executable(self.bundle / "usr/bin/qs", '#!/bin/sh\ntrap "" TERM\necho $$ > "$FAKE_QS/hanging"\nsleep 50\n')
        errors = self.install_with("install.CHECK_SECONDS = 2")[1]
        self.assertIn("did not end within 2 s", errors)
        wait_until(lambda: not self.lives((self.fake / "hanging").read_text().strip()), message="qs still runs")
        self.assertFalse(self.data.exists())

    def test_two_installations_do_not_disturb_each_other(self):
        program = self.bundle / "usr/share/quickshell-launcher/install.py"
        program.write_text(re.sub(r"(?m)^LOCK_SECONDS = \d+", "LOCK_SECONDS = 1", program.read_text()))
        write_text(self.data / "unpacked-appimage-busy/.quickshell-launcher", MARKER)
        other = os.open(self.data, os.O_RDONLY)
        try:
            fcntl.flock(other, fcntl.LOCK_EX)
            for option in ("--install", "--uninstall"):
                with self.subTest(option):
                    self.assertIn("another installation or removal does not end", self.refuse(option))
                    self.assertTrue((self.data / "unpacked-appimage-busy").exists())
        finally:
            os.close(other)
        self.succeed("--install")
        self.assert_only()

    def test_installations_at_the_same_time_all_succeed(self):
        calls = [subprocess.Popen([self.bundle / "AppRun", "--install"], env=self.environment, cwd=self.root,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                 for _ in range(4)]
        for call in calls:
            errors = call.communicate(timeout=60)[1]
            self.assertEqual((call.returncode, errors), (0, ""))
        self.assert_only()

    def test_a_marker_that_proves_nothing_protects_a_directory(self):
        elsewhere = self.root / "elsewhere"
        write_text(elsewhere, MARKER)
        for folder in (self.data / "app", self.data / "unpacked-appimage-foreign", self.data / "removed-appimage-foreign"):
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

    def test_files_of_others_are_not_touched(self):
        for path in (self.command, self.data / "app/file"):
            with self.subTest(path.name):
                write_text(path, "of somebody else")
                for option in ("--install", "--uninstall"):
                    self.assertIn("belongs to something else", self.refuse(option))
                self.assertEqual(path.read_text(), "of somebody else")
                path.unlink()

    def test_the_command_says_where_the_installation_is(self):
        first = self.install_first()
        other = str(self.root / "other data")
        self.succeed("--install", XDG_DATA_HOME=other)
        self.assertNotEqual(self.installed()[1], first)
        self.assert_only()
        self.assertFalse(Path(other).exists())
        self.succeed("--uninstall", program=self.command, XDG_DATA_HOME=other)
        self.assertFalse(self.data.exists() or self.command.exists())
        # And the other way round, with characters that the shell and Python have to agree about.
        odd = self.root / "it's $HOME"
        self.succeed("--install", XDG_DATA_HOME=str(odd))
        self.succeed("--uninstall", program=self.command)
        self.assertFalse((odd / "quickshell-launcher").exists() or self.command.exists())

    def test_a_data_directory_that_is_a_dangling_symlink_is_made(self):
        self.data.parent.mkdir(parents=True)
        self.data.symlink_to(self.root / "elsewhere")
        self.succeed("--install")
        self.assert_only()

    def test_a_data_directory_behind_a_symlink_stays(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.data.parent.mkdir(parents=True)
        self.data.symlink_to(elsewhere)
        self.assertIn("no installation", self.refuse("--uninstall"))
        self.assertTrue(elsewhere.is_dir())
        self.install_first()
        self.succeed("--uninstall", program=self.command)
        self.assertTrue(self.data.is_symlink())
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_an_empty_directory_that_was_there_stays(self):
        self.data.mkdir(parents=True)
        self.refuse("--uninstall")
        self.assertTrue(self.data.exists())

    def test_a_symlink_to_a_directory_of_others_is_not_ours(self):
        for name in ("app-development", "app-frontend"):
            with self.subTest(name):
                write_text(self.data / name / "file", "of somebody else")
                (self.data / "app").symlink_to(name)
                for option in ("--install", "--uninstall"):
                    self.assertIn("belongs to something else", self.refuse(option))
                self.assertEqual(os.readlink(self.data / "app"), name)
                (self.data / "app").unlink()

    def test_symlinks_of_others_are_not_touched(self):
        target = self.root / "elsewhere"
        write_text(target, "#!/bin/sh\n" + MARKER)
        for link in (self.command, self.data / "app"):
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(target)
            with self.subTest(link.name):
                for option in ("--install", "--uninstall"):
                    self.assertIn("belongs to something else", self.refuse(option))
                self.assertTrue(link.is_symlink() and target.exists())
            link.unlink()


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

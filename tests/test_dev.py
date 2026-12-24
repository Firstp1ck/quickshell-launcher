"""The steps of dev.sh on a computer that lacks their tools."""

import os
import shutil
import subprocess

from tests.support import PROJECT, LauncherTestCase, write_executable, write_text

QT = "qt=/usr/lib/qt6/bin\n"


class MissingToolTests(LauncherTestCase):
    def setUp(self):
        super().setUp()
        self.qt = self.root / "qt"
        self.tools = self.root / "tools"
        self.tools.mkdir()
        for name in ("bash", "dirname", "mktemp", "rm"):
            (self.tools / name).symlink_to(shutil.which(name))
        # Answers for the Python tests and for the list of tools the nested sessions lack.
        self.provide("python3")
        source = (PROJECT / "dev.sh").read_text()
        self.assertIn(QT, source)
        self.script = write_executable(self.root / "project/dev.sh", source.replace(QT, f"qt='{self.qt}'\n"))
        write_text(self.root / "project/tests/test_nothing.py", "")
        os.environ["PATH"] = str(self.tools)

    def provide(self, *names, status=0):
        for name in names:
            write_executable(self.tools / name, f"#!/bin/sh\nexit {status}\n")

    def run_step(self, *arguments):
        result = subprocess.run([self.script, *arguments], capture_output=True, text=True, timeout=30)
        return result.returncode, result.stdout, result.stderr

    def test_a_step_without_its_tools_is_skipped_and_names_them(self):
        for step, tools in ((("lint",), "qmllint of Qt 6, shellcheck"),
                            (("qml-test",), "qmltestrunner of Qt 6"),
                            (("render", str(self.root / "views")), "qmltestrunner of Qt 6")):
            with self.subTest(step=step[0]):
                self.assertEqual(self.run_step(*step), (77, f"skipped: missing {tools}\n", ""))

    def test_lint_needs_both_tools(self):
        self.provide("qmllint")
        self.assertEqual(self.run_step("lint"), (77, "skipped: missing shellcheck\n", ""))
        self.provide("shellcheck")
        self.assertEqual(self.run_step("lint"), (0, "", ""))

    def test_a_tool_that_finds_a_problem_still_fails_the_step(self):
        self.provide("qmllint", "shellcheck", "qmltestrunner")
        for step, tool in (("lint", "qmllint"), ("lint", "shellcheck"), ("qml-test", "qmltestrunner")):
            with self.subTest(tool):
                self.provide(tool, status=3)
                self.assertEqual(self.run_step(step), (3, "", ""))
                self.provide(tool)

    def test_check_names_the_skipped_steps_and_passes_only_if_that_is_allowed(self):
        for arguments, expected in ((("check",), 1), (("check", "--allow-skips"), 0)):
            with self.subTest(arguments):
                status, _, errors = self.run_step(*arguments)
                self.assertEqual((status, errors), (expected, "\ncheck: passed, but did not run: lint qml-test\n"))

"""scripts/release.sh and packaging/publish-release.sh against a private Git remote and a fake gh."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        self.remote = self.root / "remote.git"
        self.env = dict(os.environ, GIT_CONFIG_COUNT="4", GIT_CONFIG_KEY_0="user.name",
                        GIT_CONFIG_VALUE_0="Release Test", GIT_CONFIG_KEY_1="user.email",
                        GIT_CONFIG_VALUE_1="release@example.invalid", GIT_CONFIG_KEY_2="commit.gpgsign",
                        GIT_CONFIG_VALUE_2="false", GIT_CONFIG_KEY_3="tag.gpgsign",
                        GIT_CONFIG_VALUE_3="false")
        self.git("init", "--bare", str(self.remote))
        self.git("init", "-b", "main")
        for directory in ("scripts", "backend", "releases", "bin"):
            (self.checkout / directory).mkdir(parents=True)
        shutil.copyfile(REPO / "scripts/release.sh", self.checkout / "scripts/release.sh")
        (self.checkout / "backend/version.py").write_text('__version__ = "0.1.0"\n')
        (self.checkout / "releases/v0.1.0.md").write_text("Release notes\n")
        fake = self.checkout / "bin/gh"
        fake.write_text('''#!/bin/sh
set -eu
case "$1" in
    api)
        test "${RELEASE_API_FAIL:-0}" = 0
        case "$*" in
            */actions/workflows/appimage.yml/runs*)
                test "${RUNS_FAIL:-0}" = 0
                test -z "${ACTIVE_RUN:-}" || printf '%s\\n' "$ACTIVE_RUN" ;;
            *) printf '%s\\n' "${RELEASE_STATE:-}" ;;
        esac ;;
    workflow) printf '%s\\n' "$*" > "$RELEASE_DISPATCH" ;;
    *) exit 2 ;;
esac
''')
        fake.chmod(0o755)
        self.env.update(PATH=str(fake.parent) + os.pathsep + self.env["PATH"],
                        PYTHONDONTWRITEBYTECODE="1", RELEASE_DISPATCH=str(self.root / "dispatch"))
        self.git("add", ".")
        self.git("commit", "-m", "Initial release")
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "origin", "main")
        self.git("tag", "-a", "v0.1.0", "-m", "Initial tag")
        self.git("push", "origin", "v0.1.0")
        self.original_tag = self.git("rev-parse", "refs/tags/v0.1.0").stdout.strip()
        (self.checkout / "releases/v0.1.0.md").write_text("Updated release notes\n")
        self.git("commit", "-am", "Update notes")
        self.git("push", "origin", "main")

    def git(self, *arguments):
        return subprocess.run(["git", *arguments], cwd=self.checkout, env=self.env,
                              check=True, capture_output=True, text=True, timeout=10)

    def release(self, state, *arguments, **environment):
        return subprocess.run(["bash", "scripts/release.sh", "v0.1.0", *arguments],
                              cwd=self.checkout,
                              env=dict(self.env, RELEASE_STATE=state, **environment),
                              capture_output=True, text=True, timeout=10)

    def remote_tag(self):
        return self.git("ls-remote", "origin", "refs/tags/v0.1.0").stdout.split()[0]

    def test_explicit_draft_retry_dispatches_main(self):
        result = self.release("true", "--replace-unpublished-tag")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(self.remote_tag(), self.original_tag)
        self.assertEqual(self.git("rev-parse", "v0.1.0^{commit}").stdout,
                         self.git("rev-parse", "HEAD").stdout)
        self.assertEqual((self.root / "dispatch").read_text(),
                         "workflow run appimage.yml --ref main -f release_tag=v0.1.0\n")

    def test_published_release_cannot_move_tag(self):
        result = self.release("false", "--replace-unpublished-tag")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.remote_tag(), self.original_tag)
        self.assertFalse((self.root / "dispatch").exists())

    def test_retry_before_draft_exists(self):
        result = self.release("", "--replace-unpublished-tag")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(self.remote_tag(), self.original_tag)
        self.assertTrue((self.root / "dispatch").exists())

    def test_draft_requires_explicit_retry(self):
        result = self.release("true")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.remote_tag(), self.original_tag)
        self.assertFalse((self.root / "dispatch").exists())

    def test_a_run_that_has_not_ended_keeps_the_tag(self):
        for problem in ({"ACTIVE_RUN": "https://example.invalid/runs/1"}, {"RUNS_FAIL": "1"}):
            with self.subTest(**problem):
                result = self.release("true", "--replace-unpublished-tag", **problem)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(problem.get("ACTIVE_RUN", "could not be read"), result.stderr)
                self.assertEqual(self.remote_tag(), self.original_tag)
                self.assertFalse((self.root / "dispatch").exists())

    def test_api_failure_cannot_move_tag(self):
        result = self.release("", "--replace-unpublished-tag", RELEASE_API_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.remote_tag(), self.original_tag)
        self.assertFalse((self.root / "dispatch").exists())


class PublishTest(unittest.TestCase):
    FILES = [f"Quickshell_Launcher-{name}{end}" for name in ("0.1.0-x86_64.AppImage", "corresponding-sources.tar") for end in ("", ".sha256")]

    COMMIT, OTHER = "a" * 40, "b" * 40

    def publish(self, state, tag=COMMIT, tag_after_upload=None, annotated=True):
        """Run the script against a gh that keeps what was uploaded. Return its result, those names and whether the
        release is public. The tag leads to these commits, and an empty one cannot be read."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for directory in ("packaging", "backend", "releases", "bin", "dist"):
                (root / directory).mkdir(parents=True)
            shutil.copyfile(REPO / "packaging/publish-release.sh", root / "packaging/publish-release.sh")
            (root / "backend/version.py").write_text('__version__ = "0.1.0"\n')
            (root / "releases/v0.1.0.md").write_text("Release notes\n")
            for name in self.FILES[::2]:
                (root / "dist" / name).write_text(name)
                with (root / "dist" / f"{name}.sha256").open("w") as checksum:
                    subprocess.run(["sha256sum", name], cwd=root / "dist", stdout=checksum, check=True, timeout=10)
            fake = root / "bin/gh"
            fake.write_text('''#!/bin/bash
set -eu
case "$1 $2" in
    "api repos/{owner}/{repo}/git/ref/tags/v0.1.0") test -s "$TAG"; if test -n "$ANNOTATED"; then echo "tag 0123"; else echo "commit $(cat "$TAG")"; fi ;;
    "api repos/{owner}/{repo}/git/tags/0123") cat "$TAG" ;;
    "api "*) printf '%s\\n' "$RELEASE_STATE" ;;
    "release create"|"release upload") for each in "${@:4}"; do case $each in Quickshell_*) [[ $each == *' '* ]] || { test -f "$each"; echo "$each"; } ;; esac; done > "$UPLOADED"
        printf '%s' "$TAG_AFTER_UPLOAD" > "$TAG" ;;
    "release view") cat "$UPLOADED" ;;
    "release edit") [[ " $* " != *" v0.1.0 --draft=false "* ]] || touch "$PUBLIC" ;;
    *) exit 2 ;;
esac
''')
            fake.chmod(0o755)
            uploaded, public = root / "uploaded", root / "public"
            (root / "tag").write_text(tag)
            result = subprocess.run(["bash", "packaging/publish-release.sh", "v0.1.0", "dist"], cwd=root, capture_output=True, text=True, timeout=10,
                                    env=dict(os.environ, PATH=str(fake.parent) + os.pathsep + os.environ["PATH"], PYTHONDONTWRITEBYTECODE="1",
                                             RELEASE_STATE=state, UPLOADED=str(uploaded), PUBLIC=str(public), TAG=str(root / "tag"),
                                             TAG_AFTER_UPLOAD=tag if tag_after_upload is None else tag_after_upload,
                                             ANNOTATED="1" if annotated else "", GITHUB_SHA=self.COMMIT))
            return result, uploaded.read_text().split() if uploaded.exists() else [], public.exists()

    def test_the_appimage_and_the_sources_are_separate_downloads(self):
        for state in ("", "true"):
            with self.subTest(draft=state):
                result, uploaded, public = self.publish(state)
                self.assertEqual((result.returncode, uploaded, public), (0, self.FILES, True), result.stderr)

    def test_a_tag_without_a_message_is_read_too(self):
        self.assertEqual(self.publish("", annotated=False)[2], True)
        self.assertEqual(self.publish("", tag=self.OTHER, annotated=False)[1:], ([], False))

    def test_a_tag_that_moved_or_cannot_be_read_prevents_the_upload(self):
        for tag in (self.OTHER, ""):
            for state in ("", "true"):
                with self.subTest(tag=tag, draft=state):
                    result, uploaded, public = self.publish(state, tag=tag)
                    self.assertEqual((result.returncode, uploaded, public), (1, [], False))
                    self.assertIn("v0.1.0", result.stderr)

    def test_a_tag_that_moves_during_the_upload_keeps_the_draft_private(self):
        for tag in (self.OTHER, ""):
            with self.subTest(tag=tag):
                result, uploaded, public = self.publish("", tag_after_upload=tag)
                self.assertEqual((result.returncode, uploaded, public), (1, self.FILES, False))

    def test_a_published_release_is_not_replaced(self):
        result, uploaded, public = self.publish("false")
        self.assertEqual((result.returncode, uploaded, public), (1, [], False))

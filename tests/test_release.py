"""scripts/release.sh and packaging/publish-release.sh against a private Git remote and a fake gh."""
import json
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
            *rulesets/7*) printf '%s' "$RULESET" | jq -r "$4" ;;
            *rulesets*)
                test "${RULESETS_FAIL:-0}" = 0
                printf '[{"id": 7, "target": "tag", "enforcement": "%s"}]' "$ENFORCEMENT" | jq -r "$5" ;;
            *) printf '%s\\n' "${RELEASE_STATE:-}" ;;
        esac ;;
    workflow) printf '%s\\n' "$*" > "$RELEASE_DISPATCH" ;;
    *) exit 2 ;;
esac
''')
        fake.chmod(0o755)
        self.env.update(PATH=str(fake.parent) + os.pathsep + self.env["PATH"],
                        PYTHONDONTWRITEBYTECODE="1", RELEASE_DISPATCH=str(self.root / "dispatch"),
                        ENFORCEMENT="active", RULESET=self.ruleset())
        self.git("add", ".")
        self.git("commit", "-m", "Initial release")
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "origin", "main")

    @staticmethod
    def ruleset(rules=("update", "deletion"), include=("refs/tags/v*",), exclude=(), bypass=()):
        return json.dumps({"id": 7, "conditions": {"ref_name": {"include": include, "exclude": exclude}},
                           "bypass_actors": bypass, "rules": [{"type": name} for name in rules]})

    def git(self, *arguments):
        return subprocess.run(["git", *arguments], cwd=self.checkout, env=self.env,
                              check=True, capture_output=True, text=True, timeout=10)

    def release(self, state, *arguments, **environment):
        return subprocess.run(["bash", "scripts/release.sh", "v0.1.0", *arguments],
                              cwd=self.checkout,
                              env=dict(self.env, RELEASE_STATE=state, **environment),
                              capture_output=True, text=True, timeout=10)

    def remote_tag(self):
        found = self.git("ls-remote", "origin", "refs/tags/v0.1.0").stdout.split()
        return found[0] if found else None

    def assert_nothing_happens(self, message, tag=None, state="", **environment):
        result = self.release(state, **environment)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(message, result.stderr)
        self.assertEqual(self.remote_tag(), tag)
        self.assertFalse((self.root / "dispatch").exists())

    def test_a_release_tags_main_and_dispatches(self):
        for state in ("", "true"):
            with self.subTest(draft=state):
                result = self.release(state)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.git("rev-parse", "v0.1.0^{commit}").stdout, self.git("rev-parse", "HEAD").stdout)
                self.assertEqual(self.git("rev-parse", "v0.1.0").stdout.strip(), self.remote_tag())
                self.assertEqual((self.root / "dispatch").read_text(),
                                 "workflow run appimage.yml --ref main -f release_tag=v0.1.0\n")
                self.git("push", "origin", ":refs/tags/v0.1.0")
                self.git("tag", "-d", "v0.1.0")

    def test_a_tag_is_never_moved(self):
        self.git("tag", "-a", "v0.1.0", "-m", "Initial tag")
        self.git("push", "origin", "v0.1.0")
        tag = self.remote_tag()
        self.git("commit", "--allow-empty", "-m", "Fix")
        self.git("push", "origin", "main")
        self.git("tag", "-d", "v0.1.0")
        self.assert_nothing_happens("v0.1.0 exists", tag, state="true")

    def test_a_published_release_is_not_repeated(self):
        self.assert_nothing_happens("published already", state="false")

    def test_an_unreadable_answer_prevents_the_release(self):
        self.assert_nothing_happens("the releases could not be read", RELEASE_API_FAIL="1")
        self.assert_nothing_happens("the rulesets could not be read", RULESETS_FAIL="1")

    def test_the_tags_must_be_protected(self):
        self.assert_nothing_happens("no active ruleset", ENFORCEMENT="disabled")
        for problem in ({"rules": ["update"]}, {"rules": ["deletion"]}, {"include": ["refs/tags/w*"]},
                        {"exclude": ["refs/tags/v0*"]}, {"bypass": [{"actor_type": "RepositoryRole"}]}):
            with self.subTest(**problem):
                self.assert_nothing_happens("no active ruleset", RULESET=self.ruleset(**problem))


class PublishTest(unittest.TestCase):
    FILES = [f"Quickshell_Launcher-{name}{end}" for name in ("0.1.0-x86_64.AppImage", "corresponding-sources.tar") for end in ("", ".sha256")]

    COMMIT, OTHER = "a" * 40, "b" * 40

    def publish(self, state, tag=COMMIT, tag_after_upload=None, annotated=True, left=""):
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
    "release view") cat "$UPLOADED"; printf '%s' "$LEFT_IN_DRAFT" ;;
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
                                             ANNOTATED="1" if annotated else "", LEFT_IN_DRAFT=left, GITHUB_SHA=self.COMMIT))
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

    def test_a_draft_with_other_files_stays_private(self):
        result, uploaded, public = self.publish("true", left="Quickshell_Launcher-0.0.9-x86_64.AppImage\n")
        self.assertEqual((result.returncode, uploaded, public), (1, self.FILES, False))
        self.assertIn("0.0.9", result.stderr)

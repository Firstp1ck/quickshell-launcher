# Releases

A release has the version in `backend/version.py`, a matching tag `vX.Y.Z` and notes in `releases/vX.Y.Z.md`. Pushes, pull requests and tags never start a build. The only trigger is a manual start of the workflow `appimage.yml` on `main`, with the tag as input.

## Build and test on your computer

This is optional before a release, because GitHub runs the same build and tests. It helps when you change the packaging or look for the cause of a failed build.

You need Docker. The build runs in an Ubuntu 24.04 container and writes to `build/dist/`. With `RUN_TESTS=1` it also runs the Python tests with the bundled programs and the QML tests without a window. The nested Hyprland tests do not run there. They are part of `./dev.sh check`, which is a separate step before a release. The first build downloads about 1 GB.

```bash
mkdir -p build/dist
docker run --rm --memory=8g --cpus=4 -e RUN_TESTS=1 -v "$PWD:/repo:ro" -v "$PWD/build:/build" \
    ubuntu:24.04 bash /repo/packaging/build-appimage.sh /build/dist
```

Then test the AppImage in a second container that has no Python, no Quickshell and none of the other bundled programs:

```bash
docker run --rm --memory=3g --cpus=2 --device /dev/fuse --cap-add SYS_ADMIN --security-opt apparmor=unconfined \
    -v "$PWD/build/dist:/artifacts:ro" -v "$PWD:/repo:ro" ubuntu:24.04 \
    bash /repo/packaging/verify-clean-runtime.sh /artifacts/Quickshell_Launcher-X.Y.Z-x86_64.AppImage
```

This installs the AppImage, uses it with a keyboard under the compositor Sway without a display, checks that started programs get the environment of the desktop, and removes it again. The options for FUSE allow the container to mount the AppImage. Without them that part is left out.

`build/work/` and `build/cache/` make the next build faster. The container writes them as root.

## Publish a release

You need the [GitHub CLI](https://cli.github.com/) `gh`, logged in to an account that may push tags, start workflows and publish releases in this repository.

Release tags must never move, because the files of a release belong to the commit of its tag. The release script refuses to work until a ruleset protects them. An administrator of the repository sets it up once:

```bash
gh api --method POST 'repos/{owner}/{repo}/rulesets' --input - <<'EOF'
{"name": "Release tags", "target": "tag", "enforcement": "active", "bypass_actors": [],
 "conditions": {"ref_name": {"include": ["refs/tags/v*"], "exclude": []}},
 "rules": [{"type": "update"}, {"type": "deletion"}]}
EOF
```

1. Update the version, the documentation and the release notes. Update the file names in the README and the notes, and name what was not tested on a real desktop.
2. Run `./dev.sh check` on your computer. It includes the nested Hyprland tests, which GitHub does not run.
3. Merge the candidate into `main` and push it.
4. Run the workflow once without a release: `gh workflow run appimage.yml --ref main`. It builds and tests the AppImage on GitHub and publishes nothing. Continue only when this run has passed. A problem found here costs no version number. Download the build artifact of the run, and review `ubuntu-packages.json` and the notices in its AppImage. Review `packaging/THIRD_PARTY.md` too when something new is bundled.
5. From a clean checkout of that commit, run:

   ```bash
   bash scripts/release.sh vX.Y.Z
   ```

   The script checks the version, the notes and that the checkout is the current `origin/main`, and that the ruleset is active. It then pushes an annotated tag and starts the workflow.
6. Follow the workflow to its end. It checks that the tag points to the commit, builds the AppImage, runs the Python and QML tests and the test in the clean container, uploads a draft and then publishes it. It reads the tag again before the upload and before the draft becomes public, and stops if the tag leads to another commit by then.
7. Download the AppImage and its `.sha256` file from the release and check them. The release also has the sources of the bundled software in `Quickshell_Launcher-corresponding-sources.tar`, with a checksum too.

## When a release fails

Read the log of the failed job and fix the cause.

- If `main` did not change, start the workflow again with the same tag. A draft that exists is filled again. There are three ways:
  - "Run workflow" on GitHub is a new run. It uses the current commit of `main`, so it fails early if the tag points to an older one.
  - "Re-run all jobs" repeats the run with its original commit. It builds everything again and replaces the build artifact of the run.
  - "Re-run failed jobs" keeps the finished build if only the publishing failed.
- If the fix is a new commit on `main`, publish it as the next version. The tag of the failed one stays where it is. Delete its draft if there is one.
- A published release is never replaced. Publish a new version instead.

## Change a bundled version

`packaging/build-appimage.sh` names the versions of everything that does not come from Ubuntu. `packaging/collect-notices.py` names the matching sources, so change both together.

Downloads are checked against checksums or commits in these files, with one exception. The program that downloads Qt is pinned with its dependencies in `packaging/requirements.txt`, and the source archive of Qt has a checksum in `collect-notices.py`. The binary archives of Qt have none here. The downloader gets their checksums from the servers of Qt during the build. The Ubuntu packages are those that Ubuntu 24.04 has at the time of the build.

linuxdeploy and the AppImage runtime are rolling releases without a version. When their files change, the build stops at the checksum. Take the new checksum and the commit it was built from.

The runtime is a static program, so the release also needs the sources of the libraries inside it. The build stops when the recipe of the runtime names other libraries than `collect-notices.py`. Alpine's packages have no version in that recipe, so look up which versions Alpine had when the runtime was published, and update `packaging/THIRD_PARTY.md` too.

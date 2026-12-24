# Releases

A release has the version in `backend/version.py`, a matching tag `vX.Y.Z` and notes in `releases/vX.Y.Z.md`. Pushes, pull requests and tags never start a build. The only trigger is a manual start of the workflow `appimage.yml` on `main`, with the tag as input.

## Build and test on your computer

You need Docker. The build runs in an Ubuntu 24.04 container, runs the tests of the source with the bundled programs, and writes to `build/dist/`. The first build downloads about 1 GB.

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

This installs the AppImage, uses it with a keyboard under a compositor without a display, checks that started programs get the environment of the desktop, and removes it again. The options for FUSE allow the container to mount the AppImage. Without them that part is left out.

`build/work/` and `build/cache/` make the next build faster. The container writes them as root.

## Publish a release

1. Update the version, the documentation and the release notes. Update the file names in the README and the notes, and name what was not tested on a real desktop.
2. Run `./dev.sh check`, then build and test the AppImage as described above. Review `ubuntu-packages.json` and the notices in the AppImage, and `packaging/THIRD_PARTY.md` when something new is bundled.
3. Merge the candidate into `main` and push it.
4. From a clean checkout of that commit, run:

   ```bash
   bash scripts/release.sh vX.Y.Z
   ```

   The script checks the version, the notes and that the checkout is the current `origin/main`. It then pushes an annotated tag and starts the workflow.
5. Follow the workflow to its end. It checks that the tag points to the commit, builds the AppImage, runs the tests and the test in the clean container, uploads a draft and then publishes it.
6. Download the AppImage and its `.sha256` file from the release and check them. The release also has the sources of the bundled software in `Quickshell_Launcher-corresponding-sources.tar`, with a checksum too.

## When a release fails

Read the log of the failed job and fix the cause.

- If `main` did not change, start the workflow again with the same tag. A draft that exists is filled again.
- If the fix is a new commit on `main`, run `bash scripts/release.sh vX.Y.Z --replace-unpublished-tag`. This moves the tag and starts the workflow. It refuses when the release was published.
- A published release is never replaced. Publish a new version instead.

## Change a bundled version

`packaging/build-appimage.sh` names every version and checksum that does not come from Ubuntu. `packaging/collect-notices.py` names the matching sources, so change both together. `packaging/requirements.txt` pins the program that downloads Qt.

linuxdeploy and the AppImage runtime are rolling releases without a version. When their files change, the build stops at the checksum. Take the new checksum and the commit it was built from.

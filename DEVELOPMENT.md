# Development guide

This guide is for contributors who change the launcher. To use it, start with the [README](README.md) or the [technical reference](TECHNICAL.md).

The launcher has two processes. The Quickshell interface draws the window and handles the keys, and a long-lived Python helper searches and runs actions. There is no build step.

## Repository layout

| Path | Content |
| --- | --- |
| `bin/quickshell-launcher` | The command that starts, stops and calls the one running instance |
| `quickshell/launcher/` | The interface. `shell.qml` holds the layer-shell window and the IPC calls, `App.qml` the behavior |
| `backend/` | The helper. `helper.py` serves the protocol, `engine.py` searches and calculates, `actions.py` starts programs, `openers.py` finds the user's terminal and editor, `quick_actions.py` resolves desktop actions, `apps.py` handles desktop entries, `hostenv.py` restores the desktop environment, `paths.py` names every file |
| `bench/` | The benchmark harness |
| `packaging/` | The AppImage. `build-appimage.sh` builds it, `AppRun`, `serve.sh` and `install.py` run in it, `smoke.py` and `verify-clean-runtime.sh` test it, `THIRD_PARTY.md` documents bundled licenses |
| `scripts/release.sh`, `releases/` | The start of a release and the release notes, described in [RELEASING.md](RELEASING.md) |
| `tests/` | Python tests, `tests/qml/` for the interface, `tests/nested/` for a real Hyprland, `tests/support/` for shared helpers, `tests/render_views.py` for offscreen UI renders |
| `hypr/launcher.lua` | The optional Hyprland configuration, described in [docs/integration.md](docs/integration.md) |
| `docs/` | The protocol, the integration guide, offscreen renders in `docs/images/` and the list of user workflows to check by hand |

## Protocol

The interface starts the helper and exchanges one JSON object per line with it over standard input and output. The interface owns the text field, the selection and the current mode, while the helper decides what a query returns and what an action does. [docs/protocol.md](docs/protocol.md) is the contract, so change it first and both sides after.

## Checks

Every step is a command of `./dev.sh`. The script looks for `qmllint` and `qmltestrunner` of Qt 6 in `/usr/lib/qt6/bin` first, then in `PATH`, so Qt 5 tools on `PATH` do not take precedence.

| Command | What it does | What it needs |
| --- | --- | --- |
| `lint` | Checks the QML files, the two shell scripts `dev.sh` and `bin/quickshell-launcher`, and the Python syntax | Both `qmllint` of Qt 6 and `shellcheck`. Skipped as a whole when either is missing |
| `test` | Runs all Python tests except the nested ones | `bash`, Python 3.12+ with PyGObject, `fzf` 0.68.0+, `jq` and `fd` or `fdfind`. Fails without them and never ends with status 77. Tests that need `qalc`, `lua`, `qs` or `/usr/share/applications/btop.desktop` skip individually when missing |
| `qml-test` | Tests the interface without a window | `qmltestrunner` of Qt 6 |
| `render <folder>` | Draws the interface in every state to PNG files | `qmltestrunner` of Qt 6 |
| `nested-smoke` | Checks that the nested session itself works | The tools of the nested session. Fails, and is not skipped, when `/dev/dri` has no render node |
| `nested-live` | Tests the running launcher in nested sessions. `LAUNCHER_EVIDENCE=<folder>` saves their screenshots | The tools of the nested session, `fd` or `fdfind`, and `fzf` |
| `check [--allow-skips]` | Runs `lint`, `test`, `qml-test`, `nested-smoke` and `nested-live`, stopping at the first failure | All of the above |
| `bench` | Measures times and memory. Not part of `check` | `fd` or `fdfind`, `fzf`, `qalc`, and nested session tools for the window level. See [Benchmark](#benchmark) |

A step that skips because its tools are missing prints `skipped: missing …` and ends with status 77. `check` counts a skipped step as a failure unless you pass `--allow-skips`.

To run one Python test module, use `python3 -B -m unittest tests.test_protocol`.

Do not keep the checkout below a directory named `tmp` or another name excluded by `REPO_EXCLUDES` in `backend/engine.py`. Repository scan tests in `tests/test_engine.py`, `tests/test_helper.py` and `tests/nested/test_live.py` skip there, and `tests/test_bench.py` with `qalc` installed and `./dev.sh bench` fail because they create temporary repositories inside the checkout and expect the scan to find them.

The screenshots under `docs/images/` are offscreen renders produced by `./dev.sh render` from fictional protocol fixtures in `tests/fixtures/protocol/`.

## Nested session

The nested tests run the real launcher under a real Hyprland that cannot reach your desktop. Hyprland runs inside a virtual KWin, and both run in a bubblewrap sandbox with their own home, session bus and runtime directory and without a network. The sandbox can write only to its session directory and to private temporary directories.

It needs `bwrap`, `dbus-run-session`, `kwin_wayland`, `Hyprland`, `hyprctl`, `grim`, `wtype`, `qs` and a render node in `/dev/dri`.

You can also start a session by hand:

```bash
session=$(./dev.sh nested start)
./dev.sh nested run "$session" -- hyprctl version
./dev.sh nested stop "$session" --remove
```

A session you forget ends by itself after four hours.

To use the launcher by hand in such a session, `tests/nested/review.py` adds a home with made-up data and starts the launcher with recorded actions, so nothing you activate runs:

```bash
session=$(python3 -B tests/nested/review.py start --dir <folder>)
python3 -B tests/nested/review.py launcher "$session" toggle
python3 -B tests/nested/review.py type "$session" "qxal"
python3 -B tests/nested/review.py key "$session" Down Return
python3 -B tests/nested/review.py look "$session"
python3 -B tests/nested/review.py shot "$session" picture.png
python3 -B tests/nested/review.py stop "$session"
```

`look` prints what the window shows and every action the launcher would have run. The folder must not lie below one called `tmp`, because the repository search skips those.

Two things cannot be tested there. No pointer device exists, so hovering, clicking and scrolling are covered only by the interface tests. Rendering happens in software, so neither smoothness nor times carry over to a real desktop.

## Test adapters

Environment variables replace the parts that would change your system or need a network. `LAUNCHER_ACTIONS=record:<file>` writes down every action instead of running it, `LAUNCHER_OFFLINE=1` makes downloads fail, and `LAUNCHER_TRACE=<file>` records times without any query text. The [protocol](docs/protocol.md#test-adapters) lists them all.

Point `HOME` and the `XDG_*` directories at a temporary directory as well. The adapters alone do not keep the launcher away from your own histories and caches.

## AppImage

[RELEASING.md](RELEASING.md) describes how to build and test the AppImage on your computer and how to publish it.

In the AppImage the launcher runs with bundled programs, and `packaging/AppRun` sets the variables they need. Programs that the launcher starts for the user must not get these. `backend/hostenv.py` restores the environment of the desktop, so start such programs only through `start_detached` or `launch_application`.

The AppImage has another path every time it is mounted, but Quickshell finds a running instance by the path of its configuration. `packaging/serve.sh` therefore copies the interface and the helper to `$XDG_RUNTIME_DIR/quickshell-launcher-app-$WAYLAND_DISPLAY` at every start and runs them from there.

`packaging/install.py` never changes files that a launcher may use. Every version gets a new directory, and moving the symlink `app` is the only step that installs it. Keep it that way, because then an update that fails or is cut off needs no repair. The installer finds running launchers by their environment, so it does not depend on a `qs` that may be broken.

## Benchmark

```bash
./dev.sh bench --quick
./dev.sh bench --out /tmp/before.json
./dev.sh bench compare /tmp/before.json /tmp/after.json
```

The harness generates its data with a fixed seed: 760,000 paths, 1,000 clipboard entries, 146 repositories and 176 applications. Your own files are not read, except that the Flatpak applications installed on the computer are listed as well. Actions are recorded and never run. Generated data and the default JSON report go below `TMPDIR`, except the generated repositories are created in a temporary folder inside the checkout so the repository scan does not skip `tmp`. All generated data is removed at the end, also after a failure, and only the JSON file with the results stays.

A quick run took about a minute on the computer the launcher was developed on and is good for checking that the harness works. Use full runs for comparisons.

The helper level needs Python with PyGObject, `fd` or `fdfind`, `fzf` 0.68.0+ and `qalc`, and skips with status 77 when `fd`, `fzf` or `qalc` is missing. The window level needs the tools of the nested session too. Without them the helper is still measured, and the run ends with status 77.

### What is measured

| Measures | From | To |
| --- | --- | --- |
| `helper.start` | The helper process is started | It reports that it is ready |
| Other `helper.*` | The helper receives a request | It sends the rows |
| `window.cold` | `toggle` is called and no instance runs | The first rows are on screen |
| `window.warm.toggle-*` | `toggle` is called and an instance runs | The first frame, or the new rows on screen |
| `window.warm.shown-*` | The interface receives the call | The same, without the time of the command |
| `window.query.*` | The helper receives a query | Its rows are on screen |
| `window.key.*` | A key is sent | Its rows are on screen, including the pause in which the interface waits for more keys |
| `memory.*` | | Resident memory after ten openings |

"On screen" means that Qt has handed the frame to the compositor. In the helper measures, `cold` is the first query after an opening and `warm` a repeated one. Neither means that the files were missing from the disk cache of the system.

### What the numbers mean

Use them to compare two commits on the same computer, with this harness and with little else running. They do not say how fast the launcher is on your desktop. The nested session renders in software and has no real display, and the data is generated.

`compare` marks a change only if both runs have at least five values, each median lies outside the 10th to 90th percentile of the other run, and the medians differ by at least 10 %. Everything unmarked can be noise. A mark can still come from other load on the computer, so repeat both runs before you rely on a small one. The report shows the load before and after the run.

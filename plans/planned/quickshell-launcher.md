# Plan: Quickshell launcher

Status: executing. Orchestrator: Claude Fable 5.2. Created 2026-12-24.

## Problem and result

Super + Space opens a launcher whose frontend is GTK styled through Wofi CSS. It does not look like Waybar, Quickshell Music or Quickshell Calendar, and it pays a full process start on every press.

The result is a standalone Quickshell launcher in this repository with the same features (inventory in `docs/baseline.md`), the visual language of those apps, and a documented switch the user applies to Hyprland later and can undo. Nothing in `~/.dotfiles` changes during this work.

## Council result

Three independent read-only proposals: GPT Astra (Codex, high), Claude Opus 5.6 (Claude, high), Gemini 4 Neon (Antigravity, high). One round, three inference providers, no substitution. Planning proposals carry no score.

All three agree on:

- Keep the proven Python engine. Copy it into this repository and run it as one long-lived helper that talks JSON lines to QML. A QML/JavaScript rewrite would redo about 1,000 lines of parsing, `Decimal` arithmetic, SQLite and XML handling and still call `fzf` and `qalc`. A Rust daemon adds a toolchain while the measured costs sit in `fzf`, `qalc` and SQLite. Importing the engine from the dotfiles path would let an unrelated dotfiles change break the launcher.
- One persistent Quickshell instance, toggled over Quickshell IPC, with a cold start when none runs.
- A layer-shell `PanelWindow` on the overlay layer with exclusive keyboard focus, shown on the monitor under the pointer.
- The legacy `wofi-wifi-menu` config stays out of scope: nothing invokes it, and Waybar's network click opens the KDE picker. No user decision is needed for parity.

Where they differed, and what this plan does:

| Question | Proposals | Decision and reason |
| --- | --- | --- |
| State and caches | Opus, Neon: share `~/.cache/wofi` and `~/.local/state/wofi`. Astra: own directories and a one-time import. | **Own directories with a one-time import.** A defect in the new writer then cannot damage the data of the launcher the user falls back to, each file has one writer, and no later migration is needed when Wofi is retired. On btrfs the 85 MB index copies as a reflink. Cost: use recorded in one launcher after the import does not show up in the other. |
| Desktop entries | Neon: pure-Python parser. Astra, Opus: Gio without GTK. | **Gio.** It already implements visibility, localisation and `Exec` field codes, which the existing terminal tests pin. |
| Layer namespace | Astra: reuse `wofi`. Opus, Neon: own namespace. | **`quickshell-launcher`** with its own dim rule in the opt-in snippet, so both launchers can be told apart. |
| Monitor under the pointer | Astra, Neon: the binding passes `hl.get_monitor_at_cursor().name`. Opus: ask Hyprland's socket. | **The binding passes the name.** No polling and no extra process. Without a name the compositor picks the focused monitor. |
| Installation | Opus: copy into `~/.local/share`. Astra, Neon: run from the checkout. | **Run from the checkout** through `bin/quickshell-launcher`, optionally symlinked into `~/.local/bin`. |
| Live native test route | Neon: headless Hyprland. Astra, Opus: Hyprland nested in `kwin_wayland --virtual` inside a sandbox. | **KWin virtual parent in bubblewrap.** Proven by a spike on 2026-12-24: private runtime directory, no `/dev/input`, render nodes only, no system bus; `hyprctl monitors` answered and `grim` captured 1280×720. |
| Speed-ups found while planning (clipboard cache, in-process unit conversion, per-mode debounce) | Opus, Neon proposed them up front. | **Left to the measured performance phase**, which keeps only what its numbers justify. The first implementation keeps the engine's behavior. |

Measured on this machine by the council (existing engine, real data): file search over 762,371 paths 40–88 ms; clipboard any query 206–233 ms; `10 kg` with all targets 165–209 ms; `10 CHF` 11 ms; calculate 21–38 ms; repositories 2–3 ms; engine import 40 ms; Gio listing of 175 apps 40–50 ms.

## Decisions to confirm with the user

Made by the orchestrator so the run does not wait; none is irreversible.

1. Own state directories with a one-time import (table above). Sharing would be a small change in `backend/paths.py`.
2. One-press shutdown, restart and logout stay as they are today, with only the existing three-second delay of `power_action.sh`.
3. A click outside the launcher does not close it, as today.
4. The persistent instance costs idle memory (the sibling apps use about 115 MB each) in exchange for a warm open.

## Architecture

```
Hyprland binding ── bin/quickshell-launcher toggle <monitor>
                        │ qs ipc call launcher toggle   (or cold start)
                        ▼
quickshell/launcher/shell.qml      PanelWindow, IpcHandler, helper Process
        │ loads
        ▼
quickshell/launcher/App.qml        plain QtQuick: state, keys, views (testable offscreen)
        │ JSON lines (docs/protocol.md)
        ▼
backend/helper.py                  request loop, cancellation, background jobs
backend/engine.py                  vendored search, conversions, histories, caches
backend/apps.py  actions.py  paths.py  migrate.py  cli.py
```

- **`docs/protocol.md` is the contract** between QML and the helper. QML owns mode, history stack, text, selection and scrolling. The helper owns results, activation, files and programs. The orchestrator owns the file.
- **Data locations** (`backend/paths.py`, resolved from `HOME` and `XDG_*` when the helper starts, never frozen at import):
  - cache `$XDG_CACHE_HOME/quickshell-launcher/`: `exchange-rates.json`, `files.index`, `files-roots.json`, `files.lock`, `repositories.json`
  - state `$XDG_STATE_HOME/quickshell-launcher/`: `submenu-usage.json`, `path-history.json`, `import.json`
  - config `$XDG_CONFIG_HOME/quickshell-launcher/search-roots`; if absent, `$XDG_CONFIG_HOME/wofi/search-roots` is read; if both are absent, the home directory
  - read only, owned by others: `~/.clipboard.sqlite`, `$XDG_DATA_HOME/recently-used.xbel`
- **One-time import** (`backend/migrate.py`): when `import.json` is absent, each Wofi file is validated and copied to its new place if that place is empty; the index and its roots file are copied together while holding the Wofi index lock. Then `import.json` records what was copied. Wofi's files are never written. An interrupted import leaves no half-written destination and runs again.
- **Writes** use a temporary file and atomic replace, with mode `0600`, as the engine does today. The two history files are read, changed and written under a lock file so the helper and `refresh-data` cannot lose each other's update.
- **Actions** go through one adapter in `backend/actions.py`. The live adapter starts programs detached (`start_new_session`, no inherited descriptors). With `LAUNCHER_ACTIONS=record:<file>` the recording adapter writes the intent and runs nothing.
- **Window**: `PanelWindow`, no anchors, `WlrLayer.Overlay`, `ExclusionMode.Ignore`, keyboard focus exclusive while visible, namespace `quickshell-launcher`, 600 × 500 clamped to the screen. `IpcHandler` target `launcher` with `toggle(monitor: string)`, `open(monitor: string)`, `close()` and `state(): string`.
- **Each opening** starts at the main menu with empty text, first row selected, list at the top, and paints the last known main rows before the helper answers.
- **`bin/quickshell-launcher`**: `toggle [monitor]`, `start`, `stop`, `status`, `refresh-data`, `import-wofi`. `toggle` calls `qs ipc`; when no instance answers it starts one under a lock and opens it. It adds the Flatpak export directories to `XDG_DATA_DIRS` when they are missing.

## Verification routes

| Route | Command | Proves | Does not prove |
| --- | --- | --- | --- |
| Backend tests | `python3 -B -m unittest discover -s tests -v` | Data rules, protocol, cancellation, import, recorded intents, with real `fzf`, `qalc`, SQLite and a real helper process in a temporary home | Anything visual |
| QML tests | `QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software /usr/lib/qt6/bin/qmltestrunner -input tests/qml` | Keys, clicks, selection, scrolling rule, stale-row handling, helper restart, through Qt's event system | Layer shell, compositor focus, real icons |
| Rendered views | `tests/render_views.py <folder>` | Layout, states, long text, sizes and scale factors as PNG | Dimming, compositor behavior |
| Nested live session | `./dev.sh nested …` | The real `shell.qml` under a real Hyprland: layer and namespace, exclusive keyboard focus, dim rule, monitor choice, IPC toggle, cold and warm start, real key delivery with `wtype`, screenshots with `grim`, timing | Pointer clicks through the compositor (no virtual pointer tool is installed), physical monitors and GPU, real effects of actions |

The nested session runs in bubblewrap with its own runtime directory and home, without `/dev/input`, the system bus or the network, and with recorded actions. It cannot reach the user's desktop. `ydotool` is never used: it writes to the real input devices.

Manual checks left for the user after opting in: dimming and focus over a fullscreen application, input with fcitx5, one real screenshot, one real application start of each kind, the look on the physical monitors.

## Requirements and acceptance ledger

State: `open`, `built`, `verified`, `limited`. Evidence is filled in during the run.

### Parity

| # | Requirement | Wave | Evidence | State |
| --- | --- | --- | --- | --- |
| 1 | Toggle opens; a second toggle closes; rapid toggles never leave two windows or two instances. | 3 | | open |
| 2 | 600 × 500, centred on the monitor named by the binding, dimmed around by the layer rule. | 3 | | open |
| 3 | Typing works immediately after opening, without a click. | 3 | | open |
| 4 | Applications that `should_show()`, sorted by case-folded name, with icon and description. | 1 | | open |
| 5 | Flatpak applications appear, also when the instance started without their data directories. | 1, 3 | | open |
| 6 | Typing in the main menu hides the seven menus and fuzzy-filters applications by name in `fzf` order. A query of only spaces shows all applications without menus. | 1 | | open |
| 7 | Terminal applications start in `$TERMINAL` or Kitty, keeping arguments, `Path`, `%k`, escaped `%` and ignoring `DBusActivatable`; the eight cases of `test_wofi_terminal.py` pass against the new code. | 1 | | open |
| 8 | Seven menus above the applications when the text is empty. | 1 | | open |
| 9 | Menus and categories sort by most recent use across restarts. Opening a category also counts for its parent. Going back does not count. | 1 | | open |
| 10 | Up and Down wrap around and skip message rows. | 2 | | open |
| 11 | The list stays still until the selection passes the middle, then follows it; wrapping reveals the row. | 2 | | open |
| 12 | Tab opens menus, sources and fetch rows; otherwise it fills the row's completion; rows without completion do nothing. | 1, 2 | | open |
| 13 | Escape or Back restores the earlier mode and its text. Escape in the main menu closes. | 2 | | open |
| 14 | Enter and click never activate a result of an earlier input. | 1, 2 | | open |
| 15 | File search: at most 20 fuzzy matches, hidden paths included, caches, dependencies, trash and Git metadata excluded, roots from `search-roots`. | 1 | | open |
| 16 | Empty file query: up to 100 existing recent paths, launcher history merged with desktop recents, newest first, no duplicates. | 1 | | open |
| 17 | Folders open in Dolphin, files with `xdg-open`; the use is recorded. | 1 | | open |
| 18 | A path that has disappeared shows an error and the launcher stays open. | 1, 2 | | open |
| 19 | Missing index or changed roots: "Building file suggestions…" and the list updates by itself when the index is ready. | 1, 3 | | open |
| 20 | Web search opens DuckDuckGo with the URL-encoded query; empty text shows a hint. | 1 | | open |
| 21 | `6*10`, `2^10`, `sqrt(81)`, `sin(pi/2)` give 60, 1024, 9, 1; a leading `=` is ignored; Enter copies the value only. | 1 | | open |
| 22 | Incomplete or invalid expressions show a message and copy nothing. | 1 | | open |
| 23 | Nine conversion categories and 154 currencies. | 1 | | open |
| 24 | Conversion search matches names, codes and aliases (`franc`, `pounds`, `kg`). | 1 | | open |
| 25 | Selecting a source fills `1 CHF to `, or keeps a typed amount. | 1 | | open |
| 26 | `10 CHF` and `10 kg` list every target, without a cap. | 1 | | open |
| 27 | Copied conversion results include their unit or currency. | 1 | | open |
| 28 | Currency rows show source, date and cache status, with two decimals. | 1 | | open |
| 29 | A missing rate offers a fetch row; Enter or Tab fetches in the background and the result updates in place. Typing never uses the network. | 1 | | open |
| 30 | Offline, cached rates still convert and are labelled as offline cache. | 1 | | open |
| 31 | `10 CHR to EUR` suggests `CHF`. | 1 | | open |
| 32 | Clipboard: newest first, duplicates merged, non-UTF-8 entries skipped, one-line preview of at most 180 characters. | 1 | | open |
| 33 | Copying a clipboard entry gives the stored text byte for byte, including line breaks. | 1 | | open |
| 34 | The clipboard database is opened read-only; the helper never writes it. | 1 | | open |
| 35 | Repositories: cached rows at once, one scan per opening in the background, rows update when it ends. | 1 | | open |
| 36 | `REPOS_WOFI_MAX_DEPTH`, the exclusions and worktrees are honoured; labels are the path after `/github/` or relative to home. | 1 | | open |
| 37 | A repository opens with `kitty --working-directory <path> -e nvim .` and is recorded in recent paths. | 1 | | open |
| 38 | Quick actions: four categories, fourteen actions; the parent menu searches all of them. | 1 | | open |
| 39 | Each action issues exactly the command of the current launcher. | 1 | | open |
| 40 | An action starts only after the window is hidden and 0.2 s have passed. | 1, 3 | | open |
| 41 | Power actions go through `power_action.sh` unchanged, keeping its three-second delay. | 1 | | open |
| 42 | On opening, the index refreshes when older than five minutes or built for other roots, and rates when older than one hour or incomplete. `refresh-data` refreshes both in parallel. | 1 | | open |
| 43 | Typing stays responsive while index, rate and repository jobs run; superseded results never replace current ones. | 1, 3 | | open |

### Beyond parity

| # | Requirement | Wave | Evidence | State |
| --- | --- | --- | --- | --- |
| 44 | Theme tokens equal the calendar's: surface `#11111b`, accent `#96d8ff`, text `#cdd6f4`, muted `#a6adc8`, hover `#122646`, selection 12 % and lines 22 % of the accent, warning `#f9e2af`, error `#ff7b92`, JetBrainsMono Nerd Font, 10 px radius, 6 px unit, 16 px inset, 14 px body. | 2 | | open |
| 45 | Rows: 32 px icon for applications, title, muted detail, plain text only, elided with the full text available; keyboard selection and mouse hover look different; hover alone does not move the selection. | 2 | | open |
| 46 | Empty, loading, error and offline states are visible and never selectable; cached rows stay visible during a refresh. | 2 | | open |
| 47 | The window fits screens smaller than 600 × 500 and renders correctly at scale 1, 1.25, 1.5 and 2. | 2 | | open |
| 48 | One-time import from the Wofi launcher: histories, rates, repository cache and file index arrive validated; Wofi's files are unchanged; an interrupted import can be repeated; an existing destination is never overwritten. | 1 | | open |
| 49 | Every state-changing action can be recorded instead of executed; automated tests and the nested session run only in that mode. | 1, 0 | | open |
| 50 | A helper that dies is restarted and reported in the status line; programs it started keep running and hold none of its pipes. | 1, 3 | | open |
| 51 | Clipboard previews are dropped when the launcher closes; no clipboard content is written to logs, traces or state. | 1 | | open |
| 52 | The nested live session starts, drives and stops without touching the user's desktop and leaves no process behind. | 0 | `tests.nested.test_smoke` (2 tests) at `fe9003b`, re-run by the orchestrator; no `kwin_wayland --virtual` process and no session directory afterwards. The isolation check refuses to start when `/dev/input`, `/dev/uinput`, the system bus, X11 sockets or a foreign runtime directory are visible. | verified |
| 53 | Trace points and a benchmark harness time cold start to first frame, warm toggle to first frame, and key to rendered rows per mode, repeatably, on generated data of real size. | 4 | | open |
| 54 | The opt-in and the rollback are documented step by step, with a ready Hyprland snippet; no step was applied to `~/.dotfiles` by this work. | 4 | | open |
| 55 | `./dev.sh check` runs lint, backend tests, QML tests and the nested smoke test from a fresh clone. | 3, 4 | | open |
| 56 | `README.md` and `DEVELOPMENT.md` describe use, layout, tests and known limits; `docs/gui-workflows.md` holds the workflow catalog. | 4, review | | open |

## Waves

Workers are Claude Opus 5.6 at medium effort. Task branch `feat/launcher` in the primary checkout; parallel workers get their own worktree and branch and the orchestrator merges them. The orchestrator owns `docs/protocol.md`, this plan and merges.

| Wave | Content | Owned paths | Focused checks | Review class |
| --- | --- | --- | --- | --- |
| 0 | Nested live session harness from the proven spike; `dev.sh` skeleton. | `tests/nested/`, `dev.sh` | `./dev.sh nested-smoke` | simple: one module, no stored data |
| 1a | Vendored engine with resolved paths, import, Gio application listing and start, action adapters, command-line tool. | `backend/{__init__,engine,paths,migrate,apps,actions,cli}.py`, `tests/test_{engine,paths,migrate,apps,actions,cli}.py`, `tests/support/` | named `unittest` modules | complex: stored data, migration, external commands |
| 1b | Helper: protocol loop, cancellation, background jobs, tracing. | `backend/{helper,protocol,trace}.py`, `tests/test_{helper,protocol}.py` | named `unittest` modules | complex: concurrency, contract |
| 2 | Interface on fixtures: theme, views, keys, scrolling rule, states, rendered views. | `quickshell/launcher/*.qml` except `shell.qml`, `quickshell/launcher/*.js`, `tests/qml/`, `tests/fixtures/protocol/`, `tests/render_views.py` | `qmllint`, offscreen `qmltestrunner`, inspect PNGs | complex: several modules, interaction rules |
| 3 | Shell and lifecycle: `shell.qml`, wrapper, fixture data for the nested session, live tests, protocol fixture validation, `dev.sh check`. | `quickshell/launcher/shell.qml`, `bin/`, `tests/nested/test_live.py`, `tests/test_protocol_fixtures.py`, `dev.sh` | `./dev.sh nested-live`, named modules | complex: lifecycle, IPC, several modules |
| 4 | Trace points in QML, benchmark harness, opt-in snippet and documentation. | `bench/`, `hypr/`, `docs/integration.md`, `README.md`, `DEVELOPMENT.md` | `./dev.sh bench --quick`, doc commands | simple |

Order: 0, 1a and 2 in parallel → 1b → 3 → 4.

Progress: wave 0 merged into `feat/launcher` at `fe9003b` (2026-12-24).

## Review and later phases

1. Before implementation, Neon reads this plan and the engine for edge cases; accepted ones join the ledger.
2. Review units, two rounds at most each: backend (1a + 1b) by GPT Astra, high; interface and lifecycle (2 + 3) by Claude Fable, high. Neon searches the same diffs for edge cases.
3. `review-extended` by GPT Sol in the nested session with recorded actions: normal use, keyboard, mistakes and recovery, workflow catalog, bounded repair loop (fixes by Opus, recheck by the finder).
4. `performance-boost` by Neon on the stabilised tree: reproducible baseline and final numbers for cold and warm workflows, unchanged outputs, only changes the numbers justify.
5. Fresh Sol review of the final candidate: benchmark evidence, behavior, regressions.
6. Final gates once on the final tree (`./dev.sh check`), ledger evidence, merge `feat/launcher` into local `main`, move this plan to `plans/archive/`.

Deviations from the `implement` skill, with reasons: no push and no pull request (local repository without a remote; needs separate authorization); the GUI breaker step is replaced by the `review-extended` run the user asked for; the final whole-change review is the Sol review the user asked for.

## Problems

None yet.

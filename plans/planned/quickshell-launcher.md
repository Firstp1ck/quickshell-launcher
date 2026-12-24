# Plan: Quickshell launcher

Status: executing. Orchestrator: Claude Fable 5.2. Created 2026-12-24.

## State

2026-12-24: every step of this plan has run and the final check passed (row 55). The plan stays in `plans/planned/` until the user has answered what is open:

- The exploratory GUI review ended INCOMPLETE: three fresh rounds, six failures, all repaired and rechecked, but no fresh round after the last repair. A fourth round needs the user's word.
- The final review ended "not acceptable yet" over one point that the orchestrator declined (a launcher reopened within 0.2 s of a quick action); see the review record.
- The decisions below, and the questions of the reviewers that the review record lists as answered without a change.

2026-12-24, after the report: the user asked for the launcher to replace Wofi and for the MIT license. Both are done:

- `LICENSE` is in the repository.
- `~/.dotfiles` (branch `EndeavourOS_Hyprland`, commit `ccb5ffa9`, not pushed) loads `hypr/launcher.lua` from `sources_lua/keybindings.lua` with Super + Space, and binds Wofi to that key only if the file cannot be loaded. The Waybar menu button and its "drun" entry call `quickshell-launcher toggle`. Wofi's scripts, its dimming rule and its refresh at login are unchanged.
- `hypr/launcher.lua` takes key and checkout from `QUICKSHELL_LAUNCHER`, so the checkout stays as committed.
- Checked on the real desktop: `hyprctl configerrors` is empty, Super + Space has one binding, the launcher runs in the background, the data of the Wofi launcher was imported, `refresh-data` succeeded, and Waybar runs with the new command. Not checked: opening the window, which would have taken the focus from the user's work.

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

State: `open`, `built`, `verified`, `limited` (a named part has no automated or live proof). Evidence names the tests that hold the row: engine = `tests/test_engine.py`, helper = `tests/test_helper.py`, migrate = `tests/test_migrate.py`, actions = `tests/test_actions.py`, apps = `tests/test_apps.py`, QML = `tests/qml`, live = `tests/nested/test_live.py`, wrapper = `tests/test_wrapper.py`, cli = `tests/test_cli.py`. They passed in the final `./dev.sh check`, run in a fresh clone of `902acd5`: 341 Python tests, 180 offscreen interface tests, 2 smoke tests and 28 live tests.

### Parity

| # | Requirement | Wave | Evidence | State |
| --- | --- | --- | --- | --- |
| 1 | Toggle opens; a second toggle closes; rapid toggles never leave two windows or two instances. | 3 | live: `test_toggle_starts_one_instance_and_hides_it_again`, `test_two_cold_toggles_start_one_instance`, `test_ten_toggles_at_once_end_closed_and_leave_one_instance`; wrapper: `test_concurrent_cold_toggles_start_once`. | verified |
| 2 | 600 × 500, centred on the monitor named by the binding, dimmed around by the layer rule. | 3 | live: `test_size_place_and_dimming` (pixel values around the window), `test_the_named_monitor_shows_it_and_open_moves_it_with_its_text`; snippet: `test_only_the_launcher_is_dimmed`. On the real desktop the dimming is a manual check. | verified |
| 3 | Typing works immediately after opening, without a click. | 3 | live: `test_typing_starts_an_application_and_the_next_opening_is_fresh` types right after the toggle; the session has no pointer at all. | verified |
| 4 | Applications that `should_show()`, sorted by case-folded name, with icon and description. | 1 | apps: `test_visible_entries_with_name_description_and_icon`; engine: `test_seven_menus_come_before_the_sorted_applications`; QML: `test_icons`; live: `test_flatpak_application_and_icons`. | verified |
| 5 | Flatpak applications appear, also when the instance started without their data directories. | 1, 3 | apps: `test_flatpak_exports_are_searched_without_being_configured`, `test_flatpak_directories_are_added_once_and_before_the_defaults`; wrapper: `test_flatpak_directories`; live: `test_flatpak_application_and_icons`. | verified |
| 6 | Typing in the main menu hides the seven menus and fuzzy-filters applications by name in `fzf` order. A query of only spaces shows all applications without menus. | 1 | engine: `test_typing_filters_applications_by_name_in_fzf_order`, `test_only_spaces_show_all_applications_without_menus`. | verified |
| 7 | Terminal applications start in `$TERMINAL` or Kitty, keeping arguments, `Path`, `%k`, escaped `%` and ignoring `DBusActivatable`; the eight cases of `test_wofi_terminal.py` pass against the new code. | 1 | apps: `TerminalLaunchTests`, ten cases; eight carry the names of `test_wofi_terminal.py`, two cover D-Bus activation. No real application was started: a manual check. | verified |
| 8 | Seven menus above the applications when the text is empty. | 1 | engine: `test_seven_menus_come_before_the_sorted_applications`; helper: `test_open_answers_with_the_menus_and_then_the_applications`. | verified |
| 9 | Menus and categories sort by most recent use across restarts. Opening a category also counts for its parent. Going back does not count. | 1 | engine: `test_last_used_menu_comes_first_also_for_a_new_engine`, `test_category_use_counts_for_its_parent`, `test_use_counts_only_when_another_menu_than_main_opens`. | verified |
| 10 | Up and Down wrap around and skip message rows. | 2 | QML: `test_selection_skips_messages_and_wraps`, `test_first_selection_behind_a_message`, `test_only_messages`; live: `test_keyboard_through_the_menus`. | verified |
| 11 | The list stays still until the selection passes the middle, then follows it; wrapping reveals the row. | 2 | QML: `tst_scroll.qml`, `test_list_follows_the_selection_from_the_middle`, `test_list_stays_until_the_middle_after_turning`, `test_wrapping_reveals_the_row`. | verified |
| 12 | Tab opens menus, sources and fetch rows; otherwise it fills the row's completion; rows without completion do nothing. | 1, 2 | engine: `test_menus_and_sources_open_with_both_keys`, `test_completions_with_both_keys`, `test_message_rows_do_nothing`; helper: `test_completions_only_fill_the_field`; QML: `test_enter_and_tab_activate`, `test_text_effect`. | verified |
| 13 | Escape or Back restores the earlier mode and its text. Escape in the main menu closes. | 2 | QML: `test_mode_effect_and_back`, `test_escape_goes_back_one_level_at_a_time`, `test_three_levels`; live: `test_keyboard_through_the_menus`, `test_a_held_escape_goes_back_only_once`. | verified |
| 14 | Enter and click never activate a result of an earlier input. | 1, 2 | helper: `test_everything_but_a_shown_row_of_the_newest_generation_gives_none`, `test_rows_that_could_not_be_written_cannot_be_activated`; QML: `test_pending_query_blocks_activation`, `test_pause_blocks_activation`, `test_old_rows_are_ignored`, `test_effect_of_an_earlier_input`, `test_click_after_a_mode_change`. Clicks only offscreen: the nested session has no pointer. | limited |
| 15 | File search: at most 20 fuzzy matches, hidden paths included, caches, dependencies, trash and Git metadata excluded, roots from `search-roots`. | 1 | engine: `test_index_covers_hidden_paths_and_leaves_out_the_excluded_ones`, `test_search_returns_at_most_twenty_matches`, `test_roots_come_from_the_own_file_then_wofi_then_home`. | verified |
| 16 | Empty file query: up to 100 existing recent paths, launcher history merged with desktop recents, newest first, no duplicates. | 1 | engine: `test_recent_paths_merge_both_sources_newest_first`, `test_recent_paths_stop_at_one_hundred`. | verified |
| 17 | Folders open in Dolphin, files with `xdg-open`; the use is recorded. | 1 | actions: `test_paths_web_and_repositories`; helper: `test_rows_with_an_action`; engine: `test_actions_reach_the_adapter`; live: `test_files`. Dolphin and `xdg-open` were replaced by stand-ins: a manual check. | verified |
| 18 | A path that has disappeared shows an error and the launcher stays open. | 1, 2 | engine: `test_vanished_targets_give_an_error_and_record_nothing`; helper: `test_vanished_targets_keep_the_window_open_and_record_nothing`; QML: `test_close_error_and_none_effects`. | verified |
| 19 | Missing index or changed roots: "Building file suggestions…" and the list updates by itself when the index is ready. | 1, 3 | engine: `test_missing_index_lists_recent_paths_before_the_building_message`, `test_index_for_other_roots_counts_as_building`; helper: `IndexTests` (seven cases); live: `test_missing_index_updates_by_itself_and_never_blocks_typing`. | verified |
| 20 | Web search opens DuckDuckGo with the URL-encoded query; empty text shows a hint. | 1 | engine: `WebTests.test_query_and_hint`; actions: `test_paths_web_and_repositories`. | verified |
| 21 | `6*10`, `2^10`, `sqrt(81)`, `sin(pi/2)` give 60, 1024, 9 and 1 (shown as `1.00000000000`, as today); a leading `=` is ignored; Enter copies the value only. | 1 | engine: `CalculatorTests.test_results`, `test_sine_is_one_with_the_precision_qalc_prints`; helper: `test_rows_with_an_action`. | verified |
| 22 | Incomplete or invalid expressions show a message and copy nothing. | 1 | engine: `test_incomplete_invalid_and_rejected_input_only_gives_a_message`, `test_length_limit_is_256_characters`. | verified |
| 23 | Nine conversion categories and 154 currencies. | 1 | engine: `ConversionTests.test_catalog_sizes`. | verified |
| 24 | Conversion search matches names, codes and aliases (`franc`, `pounds`, `kg`). | 1 | engine: `test_search_by_name_code_and_alias`. | verified |
| 25 | Selecting a source fills `1 CHF to `, or keeps a typed amount. | 1 | engine: `test_source_selection_keeps_a_typed_amount`, `test_amount_alone_is_carried_into_the_categories`. | verified |
| 26 | `10 CHF` and `10 kg` list every target, without a cap. | 1 | engine: `test_amount_and_source_list_every_target`. | verified |
| 27 | Copied conversion results include their unit or currency. | 1 | engine: `test_unit_values_carry_their_unit`, `test_currency_value_and_detail`. | verified |
| 28 | Currency rows show source, date and cache status, with two decimals. | 1 | engine: `test_currency_value_and_detail`. | verified |
| 29 | A missing rate offers a fetch row; Enter or Tab fetches in the background and the result updates in place. Typing never uses the network. | 1 | engine: `test_missing_rate_offers_a_fetch_row_and_typing_downloads_nothing`, `test_fetched_rates_update_the_same_engine`; helper: `test_fetch_row_downloads_and_the_repeated_query_converts`, `test_typing_opening_and_ending_do_not_wait_for_a_download`. Downloads read local files; no real rate service was asked. | verified |
| 30 | Offline, cached rates still convert and are labelled as offline cache. | 1 | engine: `test_offline_keeps_converting_with_the_labelled_cache`; helper: `test_offline_fetch_keeps_the_labelled_cached_rows`. | verified |
| 31 | `10 CHR to EUR` suggests `CHF`. | 1 | engine: `test_misspelled_currency_offers_corrections`. | verified |
| 32 | Clipboard: newest first, duplicates merged, non-UTF-8 entries skipped, one-line preview of at most 180 characters. | 1 | engine: `test_newest_first_with_duplicates_merged_and_binary_data_skipped`, `test_preview_is_one_line_of_at_most_180_characters`. | verified |
| 33 | Copying a clipboard entry gives the stored text byte for byte, including line breaks. | 1 | engine: `test_text_is_returned_byte_for_byte`; actions: `test_copy_sends_the_exact_bytes_on_standard_input`. | verified |
| 34 | The clipboard database is opened read-only; the helper never writes it. | 1 | engine: `test_database_is_read_only_unchanged_and_never_stale`. | verified |
| 35 | Repositories: cached rows at once, one scan per opening in the background, rows update when it ends. | 1 | engine: `test_cached_repositories_and_labels`, `test_messages_during_and_after_a_scan`; helper: `test_one_scan_per_session_updates_the_cached_rows`, `test_closing_ends_the_scan_and_the_next_session_gets_its_own`; live: `test_repositories`. | verified |
| 36 | `REPOS_WOFI_MAX_DEPTH`, the exclusions and worktrees are honoured; labels are the path after `/github/` or relative to home. | 1 | engine: `test_scan_honours_depth_exclusions_and_worktrees`, `test_cached_repositories_and_labels`. | verified |
| 37 | A repository opens with `kitty --working-directory <path> -e nvim .` and is recorded in recent paths. | 1 | actions: `test_paths_web_and_repositories`; helper: `test_repository`. | verified |
| 38 | Quick actions: four categories, fourteen actions; the parent menu searches all of them. | 1 | engine: `QuickActionTests` (three cases). | verified |
| 39 | Each action issues exactly the command of the current launcher. | 1 | actions: `test_all_fourteen_commands_through_the_recording_adapter`, `test_live_action_runs_detached_after_the_delay`. | verified |
| 40 | A quick action's command starts only after the interface reported the window hidden, and at least 0.2 s after that. Without the report within 2 s the action is dropped with a notification. Recorded intents carry a monotonic time so the live test can compare it with the hide. | 1, 3 | actions: `test_both_recorded_steps_are_at_least_the_delay_apart`; helper: `test_quick_action_closes_first_and_runs_later`, `test_quick_action_waits_until_the_window_is_hidden`, `test_quick_action_does_not_wait_for_a_session_that_has_ended`, `test_quick_action_is_dropped_with_a_notification_if_the_window_stays`, `test_exit_ends_the_wait_for_the_window`, `test_quick_action_whose_close_cannot_be_written_does_not_run`; live: `test_quick_action_runs_after_the_window_is_gone` (an answer of the compositor from before the command shows the layer gone). Changed after the final review, finding 5. A launcher that the user opens again within the 0.2 s is not covered (see the review record). | verified |
| 41 | Power actions go through `power_action.sh` unchanged, keeping its three-second delay. | 1 | actions: `test_live_power_action_calls_the_script_with_the_action_name`, with a stand-in for the script; the script itself is not part of this repository and was not run. | verified |
| 42 | On opening, the index refreshes when older than five minutes or built for other roots, and rates when older than one hour or incomplete. `refresh-data` refreshes both in parallel. | 1 | engine: `test_index_is_refreshed_after_five_minutes_or_for_other_roots`, `test_download_only_when_old_incomplete_or_forced`; cli: `RefreshDataTests` (six cases). | verified |
| 43 | Typing stays responsive while index, rate and repository jobs run; superseded results never replace current ones. | 1, 3 | helper: `test_typing_is_not_delayed_by_an_index_build`, `test_typing_opening_and_ending_do_not_wait_for_a_download`, `test_superseded_query_is_never_answered_and_its_child_ends`; QML: `test_old_rows_are_ignored`; live: `test_missing_index_updates_by_itself_and_never_blocks_typing`. | verified |

### Beyond parity

| # | Requirement | Wave | Evidence | State |
| --- | --- | --- | --- | --- |
| 44 | Theme tokens equal the calendar's: surface `#11111b`, accent `#96d8ff`, text `#cdd6f4`, muted `#a6adc8`, hover `#122646`, selection 12 % and lines 22 % of the accent, warning `#f9e2af`, error `#ff7b92`, JetBrainsMono Nerd Font, 10 px radius, 6 px unit, 16 px inset, 14 px body. | 2 | QML: `tst_theme.qml` (`test_colors`, `test_measures`). | verified |
| 45 | Rows: 32 px icon for applications, title, muted detail, plain text only, elided with the full text available; keyboard selection and mouse hover look different; hover alone does not move the selection. | 2 | QML: `test_plain_text_and_full_text_on_hover`, `test_hover_does_not_select`, `test_icons`, `test_tip_covers_neither_its_row_nor_the_status_line`; rendered views. Hover only offscreen: the nested session has no pointer. | limited |
| 46 | Empty, loading, error and offline states are visible and never selectable; cached rows stay visible during a refresh. | 2 | QML: `test_only_messages`, `test_status`, `test_long_wait_is_mentioned`, `test_changed_is_quiet_and_inactive`, `test_changed`; rendered views. | verified |
| 47 | The window fits screens smaller than 600 × 500 and renders correctly at scale 1, 1.25, 1.5 and 2. | 2 | QML: `tst_size.qml`, `test_small_window`; live: `test_a_small_monitor_gets_a_smaller_window`; `./dev.sh render` draws the views, some at 480 × 360 and the main menu at scale 1, 1.25, 1.5 and 2; Sol looked at all of them in its first interface review. | verified |
| 48 | One-time import from the Wofi launcher: histories, rates, repository cache and file index arrive validated; Wofi's files are unchanged; an interrupted import can be repeated; an existing destination is never overwritten. | 1 | migrate: 34 cases; cli: `ImportCommandTests`; engine: `test_history_in_the_directory_of_the_wofi_launcher_is_never_changed`, `test_caches_in_the_directory_of_the_wofi_launcher_are_never_changed`. The import has not run on the real home. | verified |
| 49 | Every state-changing action can be recorded instead of executed; automated tests and the nested session run only in that mode. | 1, 0 | actions: `RecordingTests` (three cases); helper: `test_malformed_action_adapter_ends_the_start`; cli: `test_malformed_adapter_stops_the_command`; the test support and the nested session set the recording adapter. | verified |
| 50 | A helper that dies is restarted and reported in the status line; programs it started keep running and hold none of its pipes. | 1, 3 | QML: `test_helper_stops_and_starts`, `test_three_exits_in_a_row`, `test_helper_dies_during_an_activation`; live: `HelperLossTest` (four cases); helper: `IsolationTests` (five cases). | verified |
| 51 | Clipboard previews are dropped when the launcher closes; no clipboard content is written to logs, traces or state. | 1 | helper: `PrivacyTests` (two cases), `test_one_line_per_message_without_any_text`; QML: `test_hide_empties_rows_and_text`; live: `test_clipboard_text_leaves_no_trace`. | verified |
| 52 | The nested live session starts, drives and stops without touching the user's desktop and leaves no process behind. | 0 | `tests.nested.test_smoke` (2 tests) at `fe9003b`, re-run by the orchestrator; no `kwin_wayland --virtual` process and no session directory afterwards. The isolation check refuses to start when `/dev/input`, `/dev/uinput`, the system bus, X11 sockets or a foreign runtime directory are visible. | verified |
| 53 | Trace points and a benchmark harness time the cold start and the warm toggle to the first rows on screen, and key to rendered rows per mode, repeatably, on generated data of real size. | 4 | `bench/`, `./dev.sh bench` and `bench compare`; `tests/test_bench.py`; helper: `test_points_leave_nothing_without_a_trace`. Two full runs each on `5396ea3` and on `dce73f6` without a marked difference within a pair (see the measured performance phase in the review record). Painting is measured in the software-rendered nested session, not on the real GPU. | verified |
| 54 | The opt-in and the rollback are documented step by step, with a ready Hyprland snippet; no step was applied to `~/.dotfiles` by this work. | 4 | `docs/integration.md`, `hypr/launcher.lua`; `tests/test_snippet.py` loads the snippet in Lua with a stand-in for `hl` (three cases). By design no step ran on the real desktop: opting in and going back are the user's manual check. | limited |
| 55 | `./dev.sh check` runs lint, backend tests, QML tests and the nested smoke test from a fresh clone. | 3, 4 | Run by the orchestrator in a fresh clone of `902acd5` (`/mnt/SSD_NVME_4TB/Development/quickshell-launcher-fresh-clone`, removed afterwards): lint, 341 Python tests, 180 interface tests, 2 smoke tests and 28 live tests, `check: passed`, no step skipped. A clone below a folder named `tmp` fails the repository tests, because the repository search skips such folders. | verified |
| 56 | `README.md` and `DEVELOPMENT.md` describe use, layout, tests and known limits; `docs/gui-workflows.md` holds the workflow catalog. | 4, review | Read by the orchestrator against the final tree; the catalog holds 51 workflows, 48 of them tested. The README's limits name the rule for quick actions and a launcher reopened right after one; a `wl-copy` whose start hangs at the exit is described only in the code. | verified |

## Edge cases

Found by Gemini 4 Neon (high) on the plan, the protocol and the current launcher before implementation, 17 findings, self-reported confidence 88/100. Each was checked by the orchestrator. "Protocol" means `docs/protocol.md` now says it.

| # | Finding | Decision | Handled in |
| --- | --- | --- | --- |
| E1 | `Gio.DesktopAppInfo.launch()` hands the helper's standard output and error to the started application. Confirmed by the orchestrator: the child's descriptor 1 was the caller's pipe. Output of an application would corrupt the protocol, and a long-lived application would keep the pipe open after the helper dies. | Accepted. Applications start through `launch_uris_as_manager` with output and error to `/dev/null` (confirmed to work), and the helper moves the protocol stream to a close-on-exec descriptor. A test starts a fake desktop entry that prints and sleeps, kills the helper and expects immediate end-of-file and JSON-only output. | Protocol; waves 1a, 1b |
| E2 | A row of an earlier input could be activated while the newer query is debounced or running. | Accepted. QML takes the next generation at once on a text or mode change; the helper accepts an activation only for the newest generation it received and has answered. | Protocol; waves 1b, 2 |
| E3 | The vendored engine would look for `screenshot.py` next to itself. | Already in the wave 1a brief: scripts are resolved from the config directory, and all fourteen commands are asserted. | Wave 1a |
| E4 | "After the window is hidden and 0.2 s" was not testable and its order was open. | Accepted. The close effect is written first, then the delayed child starts; intents carry a monotonic time; row 40 reworded. | Protocol; waves 1a, 1b, 3 |
| E5 | Tests and the nested session could scan `/`, reach the network, raise a desktop notification or use the real session bus. | Accepted. `LAUNCHER_REPO_ROOT`; notifications go through the action adapter; the test support removes `DBUS_SESSION_BUS_ADDRESS`, `WAYLAND_DISPLAY` and `DISPLAY` and forces offline mode. The nested sandbox already clears the environment and has no network. | Protocol; waves 1a, 1b, 3 |
| E6 | The import could create or truncate Wofi's lock file, wait up to 180 s for it, race a second importer, or overwrite a destination written meanwhile. | Accepted. Wofi's lock is opened read-only and only if it exists, with a bounded wait (`skipped: busy`, the launcher then builds its own index); an import lock in the launcher's state directory; the final step is a link that fails when the destination exists. | Wave 1a |
| E7 | Going back needs the earlier placeholder and Back label, not only mode and text. | Accepted. QML stacks `(mode, text, placeholder, back)`; the two default hints are fixed texts in QML. | Protocol; wave 2 |
| E8 | One shared worker pool lets a 180 s index build or a 60 s repository scan delay typing; child processes could outlive a cancelled query or the helper. | Accepted. Separate workers for queries and for background jobs; cancelled and shut-down children are terminated, waited for and killed if needed; a test types during slow jobs and checks that no process is left after exit. | Wave 1b |
| E9 | GLib reads `XDG_DATA_DIRS` once; new desktop entries appear in `get_all()` with a delay of up to two seconds; `qs ipc` without `-p` can address a sibling Quickshell app; two cold toggles can race. | Accepted. Flatpak directories are added before GLib is first used and by the wrapper before `qs` starts; tests wait for a new entry instead of expecting it at once; the wrapper passes the canonical config path to `qs` and `qs ipc`, and checks again for a running instance after it holds the start lock. | Waves 1a, 3 |
| E10 | The persistent helper would keep an old scan error, an old offline label and old rates across openings; a rate update would not refresh the `conversions` menu. | Accepted, except one part. Per-opening state starts fresh, changed cache files are read again on `open`, and the modes per kind of change are listed. **Rejected:** limiting rate status messages to conversion modes. The current launcher shows them in every mode, and this work keeps its behavior. | Protocol; wave 1b |
| E11 | A `text` effect equal to the current text would not query again, so a fetch row would do nothing visible; what Tab does per row kind was not written down. | Accepted. The table of row kind and key is in the protocol; QML queries on every `text` effect. | Protocol; waves 1b, 2 |
| E12 | With a leading message row (`10 CHR to EUR`) the selection must start on the first selectable row; a refresh must not blank cached rows. | Accepted. | Protocol; wave 2 |
| E13 | Clipboard text could stay in QML's model while hidden, in the warm-open cache or in a trace. | Accepted. QML empties model and text on hide and caches only the empty main menu; trace lines hold no text. A canary string is searched in traces, logs, intents and state files. | Protocol; waves 1b, 2, 3 |
| E14 | No route proved a successful rate download, the choice between two monitors, the clamp on a small screen, or that started programs do not hold the helper's pipes. | Accepted. `LAUNCHER_RATE_URLS` and `LAUNCHER_ECB_URL` (local files in tests); the live test adds a second output and checks dimming by pixel values; the size clamp is a plain function with a unit test; the pipe test of E1. | Protocol; waves 1a, 1b, 3 |
| E15 | Behaviors of the current launcher that no ledger row names: sixteen popular currencies first; `10` alone carried into categories; free `qalc` units and the `to`, `in`, `->` forms; `%`, `π`, `tau`, `e` and the limits of the calculator; recent paths above a trailing "Building file suggestions…"; "File: " and "Directory: " titles; "Whitespace" for blank clipboard entries; the empty quick-actions menu shows only the four categories; spaces-only input in the main menu. | Accepted as test cases in `tests/test_engine.py`. They hold by construction while the engine is vendored unchanged; the tests keep them through the performance phase. | Wave 1a |
| E16 | Restart details: a reused generation, reopening during the three-second wait, a helper that dies at once forever. | Accepted. Generations are never reused; no `open` for a closed session; never two helpers; restarts stop after three failures in a row until the next opening. | Protocol; waves 2, 3 |
| E17 | A read-only SQLite open of a WAL database fails in a read-only directory; `immutable=1` would hide new clipboard entries. | Accepted as a constraint: keep `mode=ro`, never `immutable=1`; the test proves an unchanged file by content and modification time, and that an entry added by another connection becomes visible. | Wave 1a |

Candidates for the measured performance phase, from the same search, none applied yet: unit conversions in-process or in one `qalc` call (`10 kg` takes 165–209 ms); a per-opening clipboard cache (206–233 ms per key); a debounce per mode instead of 100 ms everywhere; caching the parsed desktop recents and stopping after 100 existing paths; listing applications only when a directory changed; one reusable temporary directory for `qalc` and one freshness check per file query.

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

Progress: wave 0 merged into `feat/launcher` at `fe9003b` (2026-12-24). Waves 1a and 2 started before the edge-case search ended; its accepted findings were sent to both workers as a follow-up. Wave 2 merged at `ef35d54` (`qmllint` clean, 122 offscreen tests, re-run by the orchestrator). Wave 1a merged at `bb8b559` (130 tests, re-run by the orchestrator; the worker also compared the old and the new engine on 1,020 queries across all modes without a difference).

Decided during wave 1a, both in favour of today's behavior: `sin(pi/2)` keeps its display `1.00000000000`; the calculator rejects numbers of 1e100 or more only when typed, not as results (E15 named this limit imprecisely). The interface sends main-menu queries without the 100 ms pause; the measured phase treats that as part of its baseline. Wave 1b merged at `5384976` (53 tests, re-run by the orchestrator; every protocol example and fixture step validates). Wave 3 and the fixes of the first backend review started from there; the fixes of the helper review started from `2bfc4ef`.

Wave 4 merged at `30cfd2f` (re-run by the orchestrator on the merged tree: 253 unit tests, 127 offscreen interface tests, lint clean, `./dev.sh bench --quick` exit 0 in 44 s). The interface reports its timing points through the helper (`trace` request), because QML has neither a monotonic clock nor a way to append to a file. Baseline candidate of the full benchmark, taken on `2dd3e71`: `/mnt/SSD_NVME_4TB/Development/quickshell-launcher-bench/full-2.json`; the measured phase takes a new baseline on the stabilised tree. Open points from wave 4 for the final report: the software-rendered nested session measures about 199 MiB for Quickshell and 42 MiB for the helper, above the figure decision 4 quotes; the repository has no license; the snippet and the steps of `docs/integration.md` were not run on the real desktop.

## Review and later phases

1. Before implementation, Neon reads this plan and the engine for edge cases; accepted ones join the ledger.
2. Review units, two rounds at most each, all by GPT Sol, high: backend (1a + 1b) and interface with lifecycle (2 + 3). Neon searches the same diffs for edge cases. (Until 2026-12-24 the orchestrator had assigned GPT Astra and Claude Fable here; the user asked for Sol as the only reviewer.)
3. `review-extended` by GPT Sol in the nested session with recorded actions: normal use, keyboard, mistakes and recovery, workflow catalog, bounded repair loop (fixes by Opus, recheck by the finder).
4. `performance-boost` by Neon on the stabilised tree: reproducible baseline and final numbers for cold and warm workflows, unchanged outputs, only changes the numbers justify.
5. Fresh Sol review of the final candidate: benchmark evidence, behavior, regressions.
6. Final gates once on the final tree (`./dev.sh check`), ledger evidence, merge `feat/launcher` into local `main`, move this plan to `plans/archive/`.

Deviations from the `implement` skill, with reasons: no push and no pull request (local repository without a remote; needs separate authorization); the GUI breaker step is replaced by the `review-extended` run the user asked for; the final whole-change review is the Sol review the user asked for.

## Review record

Reviewer: the user asked for GPT Sol and corrected the orchestrator on 2026-12-24, after it had used GPT Astra for the backend (three finished reviews below) and started Astra and Claude Fable on two more. Those two were cancelled without a result. The findings of the finished Astra reviews were each checked against the code and fixed, so the fixes stay; Sol now reviews the whole backend at `013cd92` afresh, with the Astra record as claims to verify, and reviews the interface and lifecycle. Every later review is Sol's.

### Backend, round 1: GPT Sol, high, on `013cd92`

Verdict: acceptable after fixes, confidence 98/100. Sol rechecked the earlier fixes by switching each off in a scratch copy and running its test: H1 and H3–H10 resolved, H2 partly (see S1), B1–B7 resolved. 47 focused tests and 15 such checks ran. Seven new findings; the fixes wait until wave 4 is merged, because both touch the helper.

| # | Finding | Decision |
| --- | --- | --- |
| S1 | The end of input is not noticed while the helper still starts (reproduced with a held import lock: still running after 2.2 s). | Accepted: the input is read from the very start. |
| S2 | An activation that is still being carried out when the two-second exit limit ends is lost without a word (reproduced with a full event pipe, and with a held history lock). | Partly accepted. The limit stays, and a quick action must not run before the window was told to close, so such an activation is still dropped; the helper now says so on standard error, and the protocol states it. |
| S3 | An index finished by another process between a file query and the helper's own first check is not announced; the list keeps "Building file suggestions…" until the next key. | Accepted: the helper compares the index file with what it saw at the opening. Reach is small (the reviewer had to pause the worker). |
| S4 | Replacing the launcher's cache directory by a link to the old launcher's during the import lets the cleanup remove a `*.import` file there. | Rejected: it needs someone swapping directories during a one-time import of a fraction of a second, and the only file at risk is one with a name the old launcher never creates. Pinning every step to directory descriptors is a rewrite with more risk than this. |
| S5 | A `wl-copy` that hangs can outlive the helper, which exits before the copy's three-second limit. | Accepted: the running copy is ended at shutdown. |
| S6 | A test of the application list reads a pipe without a time limit. | Accepted. |
| S7 | An activation waiting in the queue keeps the clipboard preview after the window closed. | Accepted: the queue holds the entry's number, not its preview. |

Fixes merged at `f93e8ea` (worker commits `37c9fc0`..`e7a4a30`; scope checked, diff read and all 266 unit tests re-run by the orchestrator). S3 uses the signature of `files-roots.json`, which a build writes last. Activations get 1.5 s of the 1.7 s exit limit; the rest is kept for ending a copy. Round 2 by GPT Sol runs on this diff.

### Backend, round 2 (last): GPT Sol, high, on the fix diff `622bdf8..e7a4a30`

Verdict: acceptable after fixes, confidence 97/100. S6 and S7 resolved; S1, S2, S3 and S5 partly, see below. Sol switched each fix off and saw its test fail, and reproduced the new findings with nine probes.

| # | Finding | Decision |
| --- | --- | --- |
| T1 | A rebuild that replaces the index first and the roots file later can leave stale rows: the signature saw only the roots file. | Accepted: the signature covers both files. |
| T2 | With a full event pipe, a `close` written just as the exit limit ends can arrive although its quick action was dropped. Also inherited: a quick action still runs when the `close` could not be written at all. | Partly accepted: a quick action runs only after its `close` was written. A write that can be cancelled at the limit is rejected: it needs the window to stop reading and then read again within the last tenth of a second of a helper that is being ended, the window is closing anyway, and the helper names the dropped action. The protocol now says so. |
| T3 | A process start of `wl-copy` that stalls holds the lock the shutdown needs, so the exit can pass two seconds. | Accepted: the process is created outside the lock; one that appears after the shutdown began is ended. |
| T4 | With the trace written to a pipe nobody reads, an activation can vanish unnamed, and the start does not notice the end of input. | Rejected: the trace is a test adapter that writes to a file. The protocol now requires a regular file. |

This unit has had its two rounds. The fixes for T1–T3 are checked in the final Sol review of the whole candidate.

### Interface and lifecycle (waves 2 and 3), round 1: GPT Sol, high, on `feat/launcher` at `b85437d`

Verdict: acceptable after fixes, confidence 96/100. Sol ran the 122 offscreen checks, the 13 wrapper tests and lint, and rendered and looked at all 30 views; it ran no live test because the host was busy. Nine findings, all accepted; the fixes wait until wave 4 is merged, because both touch `App.qml` and the fixtures.

| # | Finding | Decision |
| --- | --- | --- |
| I1 | A refresh in the background keeps the selected position, not the selected row; if a row above disappears, Enter starts the neighbour. | Accepted: the selection follows the same row to its new place, or goes to the first selectable row when that row is gone. |
| I2 | After a change of mode the rows of the earlier mode stay until the new ones arrive (clipboard previews under "Search applications…"). | Accepted: the list is emptied at a change of mode, as the GTK frontend does; rows stay only for a refresh within one mode. |
| I3 | The live tests send keys before they know the interface has applied the rows; a key can be dropped. A likely cause of the unexplained failure. | Accepted: keys wait for the interface's own timing point of that generation (wave 4), and for focus after showing or moving. |
| I4 | Four live assertions can pass with the behavior broken (wrong generation, any changed pixel as "status updated", layer checked after the command, helper never seen alive before the kill). | Accepted. |
| I5 | Live setup and assertions depend on files and timing outside the test (session files read while a compositor replaces them, icons assumed in the last viewport, a log read before it exists, helpers counted before ready). | Accepted. The orchestrator's `clear_home()` fix covers the shader cache part. |
| I6 | Two recorded sequences hold what the helper cannot send (`none` for Enter on an application; `open` replayed before `ready`). | Accepted. |
| I7 | Undo (Ctrl+Z) after reopening brings back text deleted in the earlier opening. | Accepted: the field's edit history ends with the opening; tested with real key edits. |
| I8 | A start that times out can leave a detached instance that is not registered yet; a retry then starts a second one. | Accepted: a failed start ends what it started before the lock is released. |
| I9 | A long tooltip near the bottom covers its own row and the status line (reproduced in the 480 × 360 render). | Accepted. |

Fixes merged at `770e651` (worker commits `348c9f8`..`cc879ef`; scope checked and diff read by the orchestrator; on the merged tree 269 unit tests, 146 offscreen interface tests, lint and three live runs in a row pass; the worker ran ten live runs without a failure). Deviations: I6 uses Tab on a web-search row, because the helper gives every application a completion; the live tests read a new IPC function `snapshot`, which answers only with `LAUNCHER_TRACE` set and gives the typed text only as a hash (now in the protocol). Side effects to settle in the next fix batch: entering a submenu shows an empty list during the 100 ms typing pause; in a 480 × 360 window a very long tooltip above the last row covers the search field (accepted: its own row and the status line stay readable). The worker ran `git checkout` and `git reset` once each on its own uncommitted edits, against the rules; nothing was lost.

### Interface and lifecycle, edge-case search: Gemini Neon, high, on `db267bb`

Advisory, self-reported confidence 92/100; N1–N6 reproduced by Neon offscreen or against the wrapper with a fake or isolated `qs`, the rest inferred. Each was checked against the code by the orchestrator.

| # | Finding | Decision |
| --- | --- | --- |
| N1 | A right-click in the search field opens Qt's own context menu (unstyled), which takes the keyboard; after hide and reopen typing is dead until a click. | Accepted: the field has no context menu. |
| N2 | `stop` cannot end an instance that hangs or is still loading: it asks for the state first and gives up. | Accepted: `stop` always asks `qs` to end the instance and then waits for it to be gone. |
| N3 | A monitor name that starts with `-` is read by `qs ipc call` as an option. | Accepted: `--` before the arguments. |
| N4 | An activation still running from an earlier mode blocks Enter in the new mode, and its late error replaces the new mode's status line. | Accepted. |
| N5 | `show()` while shown keeps the "Updating suggestions…" state and timing points of the earlier session. | Accepted. |
| N6 | A pasted text with line breaks keeps them in the one-line field; searches and calculations then fail. | Accepted: line breaks become spaces. |
| N7 | Holding Escape repeats through the menus and closes the launcher. | Accepted: a repeated Escape is ignored, as for Enter and Tab. |
| N8 | A completion by click does not start the click guard, so a slow double-click activates the row that replaces it. | Accepted. |
| N9 | The benchmark does not wait for background jobs (application listing per opening, repository scan), so some measures depend on order and load, and a late `changed` event can be mistaken for a key's query. | Accepted: fixed before the measured phase. |
| N10 | A bare `dofile()` in `hyprland.lua` stops the whole configuration when the checkout is missing; the snippet does not escape quotes and matches the namespace unanchored. | Accepted: `pcall`, quoting, anchored match. |
| N11 | A helper line that is valid JSON but no object throws in `receive`; a `ready` read after the process ended would mark a dead helper as running. | Accepted as a guard at the boundary. |

Performance candidates Neon named for the measured phase, none applied: query at once on mode changes, Back and completions (applied in the fix batch for a different reason: the empty list after a mode change); no or a shorter typing pause in fast modes; `Theme` as a singleton, cached icon paths and reused row delegates; `step()` without building two arrays per key; fewer processes in the wrapper's warm path and a finer poll at start.

Fixes merged: T1–T3 and N9 at `edb0e25` (worker commits `6201353`..`13470eb`), N1–N8, N10 and N11 at `f390a5d` (worker commits `48d51d1`..`bb7709f`). Scope checked and diffs read by the orchestrator; on the merged tree 286 unit tests, 163 offscreen interface tests, lint, three live runs in a row and `./dev.sh bench --quick` pass. Notes: a late `close` of an activation whose mode was left still closes the window, because its action has started; `stop` repeats `qs kill` until `qs` reports no instance, and cannot end an instance that is frozen completely; the guard for a `ready` after the helper's end has no test, because Quickshell never delivered such a line in five tries; the worker found and fixed a second cause of the `test_files` failures (the word "budget" fuzzy-matched every path when the random session name held a "g"). The query after a mode change, Back and a completion is now sent at once.

### Interface and lifecycle, round 2 (last): GPT Sol, high, on the fix diffs `622bdf8..cc879ef` and `f4b2cc1..bb7709f`

Verdict: acceptable after fixes, confidence 97/100. I2, I6, I7 and I9 resolved; I1, I3, I4, I5 and I8 partly; N1, N3, N5, N7, N10, N11 and the immediate query correct; N2, N4, N6 and N8 partly. Sol switched fixes off and saw their tests fail, ran 163 offscreen checks, 34 Python checks, lint and three nested runs, and confirmed in a live run that Quickshell 0.3.2 removes the start mark from the helper's environment.

| # | Finding | Decision |
| --- | --- | --- |
| U1 | A completion by keyboard starts the click guard, so a deliberate click right after it is lost. | Accepted: the guard starts only after a completion by click. |
| U2 | With the second of two identical rows selected, a refresh that keeps one copy selects that copy. | Accepted: the same occurrence or the first selectable row. |
| U3 | A paste that fills the field to its limit loses the space that replaces a line break. | Accepted. |
| U4 | The quick-action live test passes while the compositor still shows the window. | Accepted: the layer must be gone when the command's record appears. |
| U5 | Warm openings in the live tests go on without the `painted` point of the current rows. | Accepted. |
| U6 | The missing-index live test fails when the random session name contains its search word. | Accepted. |
| U7 | `stop` can run past its limit when `qs kill` ignores SIGTERM, and takes any output with "No running instances" for success. | Accepted. |
| U8 | A `close` for a generation that was never activated hides the window. | Accepted: only the `close` of an activation the user left is taken. |
| U9 | The cleanup after a failed start signals process numbers after checking them; a number reused in between could be hit. | Rejected: a failure path, same user only, a window of microseconds, and bash has no process handles. |
| U10 | The helper-restart live test starts its clock late and can fail on a slow host. | Accepted. |

Protocol notes Sol asked for are in `docs/protocol.md` now: when a query is sent, what stays on screen, how the selection follows a refresh, which effects are applied, the click guard, and an opening while no helper runs. This unit has had its two rounds; the fixes are checked in the final Sol review of the whole candidate.

Fixes for U1–U8 and U10 merged at `41eb8e0` (worker commits `136a9ca`..`5b46cfd`; scope checked and diff read by the orchestrator; on the merged tree 289 unit tests, 171 offscreen interface tests, lint and three live runs in a row pass). Notes: the window remembers the generations of activations the user left by going back, and takes a late `close` only for those; a `close` that arrives just after its helper died therefore no longer hides the window, unless the user had gone back. `stop` takes only status 255 together with the whole line `No running instances for "<path>"` as "gone", and ends a `qs kill` that ignores SIGTERM after half a second more. The worker's first version asked for that line to be the last one; real `qs` adds a list of ended instances after it, which five failing live runs showed.

### Exploratory GUI review (`review-extended`), round 1: GPT Sol, high, on `3c71ab1`

Outcome: FAIL, one finding, confidence 94/100. Sol used the launcher in one nested session through `tests/nested/review.py` (keys through the compositor, made-up data, recorded actions) and looked at its screenshots. Ledger of the round: 99 passes, 3 failures (three repeats of the one finding), 6 blocked, 2 not run. Report, screenshots and saved states: `/mnt/SSD_NVME_4TB/Development/quickshell-launcher-review/round-1/`. The checkout moved to `559553d` during the round; only this plan changed.

| # | Finding | Decision |
| --- | --- | --- |
| GUI-01 | A file deleted after it was listed gives "This path no longer exists; reopen to refresh suggestions". After a reopening the same row is offered again and fails again (3 of 3), because an index younger than five minutes is not rebuilt. | Accepted: the launcher's own message promises what does not happen. Checked against the code: `perform()` raises the message, `index_needs_refresh()` keeps an index for 300 s. The Wofi launcher has the same rule. |

Repair of GUI-01 by Claude Opus 5.6 (medium), a different agent than the finder, merged at `f56fb57` (worker commits `e3a0303`, `f5ee540`; scope checked and diff read by the orchestrator; on the merged tree 296 unit tests, 172 offscreen interface tests, lint and two live runs pass). The worker first reproduced the failure with three helper tests and two live tests on the unchanged code. Fix: the error now reads "This path no longer exists and is no longer suggested"; the helper sends `changed` for `files` after it, so the row leaves the list at once; from then on, until the helper ends, file queries leave out matches that no longer exist (up to 1000 matches are looked through to fill the 20 rows). Leaving out vanished paths in every query was tried and dropped: the benchmark and one engine test search an index of invented paths. A forced rebuild was rejected: on a real home it takes seconds to minutes, and the dead row stays until it ends. The click guard now also starts after an error caused by a click, because another row moves under the pointer. Repositories needed no change: the scan of the next opening removes a deleted one. Open: a deleted file that nobody tried to open is still offered once; two separate quick presses of Enter on a deleted file open the next match.

Recheck by the original finder (the same Sol thread, a new nested session) on `4cd6aa4`: GUI-01 PASS in 3 of 3 tries of the original steps, confidence 97/100. Also passed: typing the same text again, replacing the query, reopening, Escape through the main menu, a new helper on the same young index (offers the deleted row once, as accepted), a deleted folder with 15 files, a file created again, recent paths, Tab, and a held Enter. Blocked: the click guard after an error (no pointer). From the error to another opened file: 3 actions in the same opening, 5 after a reopening. Evidence: `/mnt/SSD_NVME_4TB/Development/quickshell-launcher-review/round-1-recheck/`.

Blocked in the session, and not replaced by other checks: clicks, the click guard, hover and tooltips, the wheel and the choice of the monitor under the pointer (no pointer), a successful rate download (no network), the "Building file suggestions…" row and a close during a running job (the made-up data is indexed and scanned too fast to see them). Not run: real programs, the real clipboard, real screenshots, dimming and focus on the real desktop, input methods.

Questions Sol raised, answered by the orchestrator without a change, for the user to overrule: rates from a fresh cache are labelled "cached" and only after a failed download "offline cache" (the label says what the launcher knows); in Weight, `2.5 kg to s` offers Stone by fuzzy match while `second` gives no row (behavior of the current launcher, kept); going back restores mode and text, not the selected row (as the protocol says).

### Exploratory GUI review, round 2: a fresh GPT Sol reviewer, high, on `f2bc162`

Outcome: FAIL, one finding, confidence 94/100. The reviewer got no verdicts of round 1. It covered every keyboard route of the catalog with a normal pass and at least two passes with mistakes or interruptions of its own (116 passes), changed data under the open launcher (files, repositories, applications, clipboard entries, the rate cache, the index), held keys, paused the helper, and used outputs of 480 × 360 and of scale 1.25, 1.5 and 2. Report and evidence: `/mnt/SSD_NVME_4TB/Development/quickshell-launcher-review/round-2/`.

| # | Finding | Decision |
| --- | --- | --- |
| R2-01 | When the file index disappears while the launcher is open, a file query shows "Building file suggestions… The background file index will appear shortly" for good (3 of 3, still so after 20 s); only a reopening builds it. | Accepted, although the reach is small (somebody removes the cache during an opening, or edits the search roots): the message promises a build that nobody started. The freshness check runs once per opening. |

Repair of R2-01 by Claude Opus 5.6 (medium), merged at `69e189e` (worker commits `a0cbdf3`, `8c762d1`; scope checked and diff read by the orchestrator). The worker first reproduced the failure: nine helper tests and one live test failed on the unchanged code. Fix: before the helper sends the "Building file suggestions…" row, it starts a build if none runs; when that build ends, also by failing, it sends `changed` for `files`. A query starts at most one build per opening on top of the opening's own check, and none after a failed one; then the row reads "File suggestions unavailable" with "Reopen to try again" and the reason. Cost with a current index: one comparison per query. Rejected: checking the index in the helper before every file query (repeats the file reads), a callback from the engine (it does not know the session), and only another text (the user would still have to reopen). Open: after an invalid search root was corrected during an opening the old reason stays until the reopening; the reason of a failed `fd` run is the raw command text.

Recheck by the original finder (the same Sol thread, a new nested session) on `2cc5beb`: R2-01 PASS in 3 of 3 tries of the original steps, confidence 97/100; from the message to the opened file one action instead of five. Also passed: a second loss of the index in one opening (truthful "unavailable" row, a reopening recovers), search roots changed to another folder and to a missing one, typing and reopening during a build, and the ordinary search, the index missing before the opening, the deleted-file recovery, Tab and recent paths. Evidence: `/mnt/SSD_NVME_4TB/Development/quickshell-launcher-review/round-2-recheck/`.

Blocked or not run, as in round 1: everything with the pointer, a successful rate download, a build or scan seen in flight, real effects, input methods. Questions the reviewer raised, answered by the orchestrator without a change, for the user to overrule: applications removed during an opening stay listed until the next one (the list is read per opening; a real start of a removed entry reports an error); a clipboard database that disappears has no wording of its own; `1,5 kg to g` with a decimal comma gives no result in the session's English locale; an index rebuilt by another program during an opening is not announced unless the helper waits for it.

### Exploratory GUI review, round 3: a fresh GPT Sol reviewer, high, on `924806f`

Outcome: FAIL, four findings, confidence 93/100. This was the last fresh round of the budget of three. The reviewer got no verdicts of the earlier rounds. Of the 42 workflows of the catalog 35 passed in every pass, five held one failed pass each, two need the pointer. New routes that passed: a search after the output of the open launcher disappeared, a rebuilt index of 4,096 files with a deep Unicode path, leaving during an index build or a repository scan and coming back (both seen in flight with a four-second `fd` delay), a local file in place of the rate provider (fetch, failed fetch, retry), and 36 warm searches in a row with one resident instance. Report and evidence: `/mnt/SSD_NVME_4TB/Development/quickshell-launcher-review/round-3/`.

The orchestrator read the code for each finding before deciding.

| # | Finding | Decision |
| --- | --- | --- |
| F1 | Two folders whose names differ only in the number of spaces: Tab on the one with two spaces fills its exact path, the new list then selects the other folder first, and Enter opens that one (3 of 3). | Accepted. Tab puts the path into the field and the field is searched again; `fzf` reads spaces as separators of words, so both folders match and the shorter one ranks first. The help line says "Tab completes, Enter opens". |
| F2 | A clipboard row still shows `meeting at ten`; the tracker has meanwhile stored another text under the same number; Enter copies the other text and closes (3 of 3, also with a replaced database). | Accepted. The row carries only the number of the entry and `clipboard_text()` reads whatever stands under it now. SQLite gives the number of a deleted newest entry to the next one, so a tracker need not rewrite rows for this to happen. |
| F3 | A rate cache without CHF: `10 GBP to EUR` offers only a fetch although both rates are cached; without USD instead, CHF to EUR works with the offline label (3 of 3). | Accepted. `validate_rates()` demands CHF, and `read_rate_cache()` drops the whole cache without it. The check is meant for a download that came in cut short; for a cache it makes one missing currency behave unlike every other. No provider leaves CHF out today, so the reach is small. |
| F4 | After the error for a deleted file the file comes back at its path; the next search lists, selects and opens it while the status line still says "This path no longer exists and is no longer suggested" (3 of 3). | Accepted. The notice of a failed activation stays until the mode changes; the repair of GUI-01 kept it on purpose through the refresh of the list, but nothing ends it when the user types on. |

Repair of F1 to F4 by Claude Opus 5.6 (medium), merged as one commit at `792e69f` (squashed from the worker branch `t3/launcher-review-fixes`, `579e445`..`9a8532c`, because its first four commits do not parse on their own; scope checked and diff read by the orchestrator). The worker reproduced each failure first: 13 engine, helper, migration, interface and live tests failed on the unchanged code.

- F1: `file_results()` gets the text as typed; a text that is an absolute path and stands in the index is listed first. If `fzf` did not return it (it reads `!`, `|` and `$` as syntax too), `index_contains()` looks for the exact entry, in blocks of 1 MiB. Only such a text reads the index a second time: 6 to 14 ms on 760,000 paths, measured by the worker. Rejected: escaping the path for `fzf` (covers only spaces) and `grep -zFx` (splits patterns at line breaks).
- F2: a clipboard row's value is its number and a BLAKE2b digest of its bytes, keyed with 32 random bytes of the helper process; `clipboard_text()` copies only when the digest still fits, else "This clipboard entry has changed; search again". The value is not part of the `rows` message. Rejected: a store of listed texts per session (has to be cleared, would hold clipboard text longer). "This is not a text clipboard entry" can no longer occur: such an entry counts as changed.
- F3: `validate_rates()` no longer demands CHF; the new `validate_download()` does, for both download paths. The import of the old launcher's cache follows the rule for a cache that is read.
- F4: the notice of a failed activation is marked as passing and ends with the next change of the text, also by Tab; notices of `status` and of the protocol's `error` event stay while the user types.

Open after the repair: a recent path that the index does not hold is not put first after Tab; a tracker that stores the same text under a new number and deletes the old one gives "expired", as before; a cache with very few currencies is read (the opening still tries to refresh it); an error that arrives after the user typed on stays until the next edit.

Gates after the merge, run by the orchestrator on `792e69f` with the protocol changes: 320 Python tests, 178 interface tests, lint, and two runs of the 28 live tests, all passed.

Recheck by the original finder (the same Sol thread, a new nested session) on `cd9e9ac`: F1 to F4 PASS, each in 3 of 3 tries of the original steps, confidence 97/100. F1: six actions to the opened folder instead of seven with the detour. F2: Enter on the replaced entry gives the message and copies nothing; three more actions copy the new text on purpose. F3: `12.50 EUR` with the offline label, six actions; before, the same six ended at a failed download. F4: the notice survives the refresh of the list and ends with the first edit. Nine neighbouring passes also passed: an ordinary search with Tab, a name with `!` and `$`, an existing path that the index does not hold (not offered), an unchanged and an expired clipboard entry, CHF to EUR with the full cache and with CHF missing (fetch row), the offline warning while typing, the deletion error through refresh and Tab. Evidence: `/mnt/SSD_NVME_4TB/Development/quickshell-launcher-review/round-3-recheck/`.

Outcome of the exploratory GUI review: INCOMPLETE. Three fresh rounds were the budget; each found failures (one, one, four), all six were repaired by another agent and passed the recheck of their finder, but no fresh round ran after the last repair. A fourth fresh round needs the user's word.

Questions the reviewer raised, answered by the orchestrator without a change, for the user to overrule: a file name with a line break shows in the field without the break and with a cut-off title, while the opened path is exact (the field has one line); a missing clipboard database reads "copy some text first" (as in round 2); a loose quick-action query such as `mute` also lists Restart and Shut down below the two mute rows (all actions are searchable by design and `fzf` matches loosely; power actions run at one press, which is among the decisions for the user).

Blocked or not run, as before: everything with the pointer, input methods, real effects, a real provider.

### Measured performance phase (`performance-boost`): Gemini Neon, high, on `5396ea3`

Method. `./dev.sh bench --out <file>` runs alone on the host (about 166 s) on generated data of real size: 760,000 indexed paths, 1,000 clipboard entries, 146 repositories, 176 applications. It measures the helper per query, the window from the toggle to the first rows on screen (without an instance as cold, with a resident one as warm), and each mode from the key, and from the helper's receipt of the query, to its rows on screen. In the helper measures, cold is the first query of an opening and warm a repeated one, both in a helper that already runs. `./dev.sh bench compare <a> <b>` marks a change only when both runs hold at least five values, the medians differ by at least 10 % and each median lies outside the 10 to 90 percentile range of the other run. Files: `/mnt/SSD_NVME_4TB/Development/quickshell-launcher-bench/` with `base-1.json` and `base-2.json` (on `5396ea3`), `final-3.json` and `final-4.json` (on `dce73f6`, the tree after the final review's repairs), `final-1.json` and `final-2.json` (on `7cd2be4`, before those repairs), and Neon's run after each of its changes in `neon/`. No pair of runs on one commit shows a marked difference.

Outputs that had to stay the same: the rows of every mode (kind, title, detail, value, completion, icon), effects, the protocol, freshness of clipboard and rates, cancellation and deadlines, what reaches files and traces, and every deliberate delay.

Kept, each measured on its own by Neon and again by the orchestrator on the integrated tree:

| Commit | Change | Rule that keeps the output the same |
| --- | --- | --- |
| `133286c` | `fzf` returns only the number of a matching row (`--accept-nth`) and no longer the row itself; the count of index entries reads 64 KiB blocks. | The rows are looked up by number in the list that was sent. |
| `fdf90ec`, `635ca33` | The clipboard entries of one opening are read once and searched from memory; previews are built only for rows that are shown. | The list is reused only while the database file, its `-wal` and its `-shm` are unchanged (resolved path; per file its device, inode, size, modification time and the header bytes in which SQLite counts its commits). It is dropped at `open` and `close`. The helper cancels the queries of a session before it drops the list, and a cancelled query stores nothing, so a query that outlives its session leaves nothing behind. A query that a newer one overtook may still store what it read: the list is as valid as before. |
| `e30b77b` | One `qalc` process answers all unit conversions of a list instead of one process per target unit; the calculator starts `qalc` without loading units it does not use. | Each expression is followed by a marker line, so a failing expression fails alone; results are compared on 788 queries (below). |
| `de62709` | A list of currencies validates the rate table once, not once per currency. | The same check, on the same table. |
| `9474be0` | The repository list resolves the home folder and compiles its pattern once per list. | No change of input or order. |
| `38b488c` in part | The views share one theme object. | A refactoring without a change of what is drawn. |
| `7cd2be4`, `635ca33` | Orchestrator: the batch for `qalc` goes over its input (`-f -`) instead of through a file in a temporary folder, and a failed process counts as a failure. | Neon's version wrote the typed expression to a file, against the rule that typed text reaches no file. The output of `qalc` is byte for byte the same either way. The first version of this fix handed the input over again after 50 ms and so failed for a slow `qalc`; the final review found it. |

Dropped:

- Neon's merge of two `qs ipc` calls in the wrapper (cold start −2.1 %, inside the spread).
- Neon's lazy imports (`ea0c164`: helper start 78.8 → 66.9 ms, helper memory −3 MiB): the helper starts once per login, the cold opening of the window did not get faster beyond the spread, and the change hides the imports of two modules behind a module-level `__getattr__`.
- The other part of `38b488c`, taken out again in `2a26ac0`: the result list kept its row items and refilled them. It brought 1 to 3 ms per answer (rows on screen for web, the currency list and repositories, and the warm opening), and it let a press on one row activate the row that replaced it and an open tooltip pass to the next row (final review, findings 1 and 7).

Same output, checked by the orchestrator: 788 queries over all modes and three states of the rate cache (complete, without CHF and USD, none), with repeated clipboard queries, give the same rows on `5396ea3` and on the candidate, field by field (14,183 rows, no difference; repeated after the repairs of the final review; script and both dumps in `/mnt/SSD_NVME_4TB/Development/quickshell-launcher-bench/rows-comparison/`). The comparison uses fixed data: it does not cover writes between two queries, cancellation, the pointer or effects, which tests cover instead. Neon changed no existing test and no fixture. Scope check of its branch: no path outside the brief, nothing uncommitted.

Gates on `dce73f6`, run by the orchestrator: 341 Python tests, 180 interface tests, lint, two runs of the 28 live tests, all passed; no process left behind.

Result, baseline → final, medians of `base-1.json` and `final-3.json`; the pair `base-2.json` and `final-4.json` agrees within 5 % on every row. All rows are marked as lower in both pairs, except the calculator from the key, which is unmarked.

| Measure | n | Baseline | Final | Factor |
| --- | --- | --- | --- | --- |
| Clipboard search `meeting`, helper, cold | 15 | 173.4 ms | 34.7 ms | 5.0× |
| Clipboard search `meeting`, helper, warm | 30 | 172.6 ms | 15.7 ms | 11× |
| Clipboard list without text, helper, cold | 15 | 29.3 ms | 15.6 ms | 1.9× |
| Clipboard list without text, helper, warm | 30 | 28.8 ms | 0.64 ms | 45× |
| Clipboard, query received to rows on screen | 20 | 175.8 ms | 23.8 ms | 7.4× |
| Clipboard, key to rows on screen | 20 | 279.8 ms | 127.9 ms | 2.2× |
| Unit conversion `10 kg`, helper, cold | 15 | 167.6 ms | 25.5 ms | 6.6× |
| Unit conversion `10 kg`, helper, warm | 30 | 167.4 ms | 25.4 ms | 6.6× |
| Unit conversion, query received to rows on screen | 20 | 165.6 ms | 31.1 ms | 5.3× |
| Unit conversion, key to rows on screen | 20 | 269.1 ms | 135.4 ms | 2.0× |
| Currency list `10 CHF`, helper, cold | 15 | 10.6 ms | 0.50 ms | 21× |
| Currency list `10 CHF`, helper, warm | 30 | 10.5 ms | 0.46 ms | 23× |
| Calculator `sqrt(81)*2`, helper, cold | 15 | 21.2 ms | 16.3 ms | 1.3× |
| Calculator `sqrt(81)*2`, helper, warm | 30 | 20.6 ms | 16.5 ms | 1.2× |
| Calculator, query received to rows on screen | 20 | 28.0 ms | 19.8 ms | 1.4× |
| Calculator, key to rows on screen | 20 | 132.1 ms | 124.3 ms | 1.06×, unmarked |

Nothing is marked as higher in either pair.

Unchanged: file search (helper, warm: 72.9 → 77.9 ms and 110.0 → 110.4 ms in the first pair, 73.1 → 72.8 ms and 109.8 → 110.2 ms in the second, all unmarked), the cold opening to the first rows (214.5 → 215.9 ms), the warm toggle (34.5 → 34.3 ms, of which about 21 ms are the `qs ipc` command, as the opening without it takes 13 ms), helper start (76.9 → 75.2 ms), memory after ten openings of the main menu (Quickshell 199 → 197 MiB, helper 42.1 → 42.9 MiB, both in the software-rendered nested session).

What the numbers do not say:

- The warm clipboard measures and the clipboard key follow a finished search on an unchanged database, so they time a search from memory. After a write of the tracker the next search reads the database again and costs about the cold value. No measure times a key right after such a write.
- Memory is taken with the main menu, not while a clipboard list is held.
- Painting on the real GPU and on the real desktop is not measured; all numbers come from the software-rendered nested session.
- Neon's statement that `fzf` itself is 99.6 % of a file search, and its estimate for a resident `qalc` below, come from its own runs and are not in the saved files.

For the user to decide, raised by Neon and not changed: (1) in every submenu the pause of 100 ms after a key is now the largest part of the time to the rows (105 to 135 ms in all modes but file search); it is a deliberate delay that saves searches while typing, and shortening it changes behavior. (2) A `qalc` process that stays alive would, by Neon's estimate, bring a conversion to about 2 ms at about 28 MiB more memory; not built. (3) The repository titles of the benchmark depend on whether the checkout lies under a folder named `GitHub`; a property of the benchmark data, not of the launcher.

### Final review of the candidate: a fresh GPT Sol reviewer, high, on `1da5340`

Scope: the performance diff `5396ea3..7cd2be4`, the repairs that had no code review yet (`bb7709f..5396ea3` and three backend commits), the benchmark evidence, and the ledger. Verdict: not acceptable, confidence 98/100, seven findings, each with a reproduction, kept under `/mnt/SSD_NVME_4TB/Development/quickshell-launcher-review/final-review/`. The orchestrator read the code for each before deciding.

| # | Finding | Decision |
| --- | --- | --- |
| 1 | A press on a row, a refresh of the list, then the release: the row that took its place is activated (the baseline sends nothing). | Accepted. Cause: the refilled row items of `38b488c`. Taken out in `2a26ac0`; test `test_a_press_does_not_activate_the_row_that_replaced_it` fails on the candidate. |
| 2 | A `qalc` batch that runs longer than 50 ms gives only error rows: `run_process()` hands its input over a second time, which Python refuses. | Accepted; the orchestrator's own fault in `7cd2be4`, unseen because the batch takes 25 ms here. Fixed in `635ca33`; tests `test_input_reaches_a_child_that_runs_longer_than_one_wait` and `test_qalc_batch_that_takes_longer_than_one_wait_still_answers` (a real `qalc` behind a delay) fail on the candidate. |
| 3 | A clipboard query that a newer one overtook during the `fzf` run leaves its list in the cache, against the rule "a cancelled query stores nothing". | The observation is right, the rule was stated too widely by the orchestrator. What must hold is that nothing stays after the close, and that holds: `close` and `open` cancel the session's queries before they drop the list, and the store checks the cancellation under the same lock. No change of behavior; the rule is restated above and in the code, and the tests `test_a_query_that_the_close_overtook_leaves_no_clipboard_text_behind` and `test_the_clipboard_cache_ends_with_the_session` hold it (`635ca33`). |
| 4 | `stop` waits five seconds and reports a running instance when the checkout path holds a tab or a line break: `qs` writes them as `\t` and `\n`. | Accepted, as a small fault. Fixed in `f320c86` for all ASCII control characters, checked against real `qs`. Not covered: characters beyond ASCII that Qt takes for unprintable (a zero-width space, for example), and a folder name that ends in a line break. |
| 5 | Row 40 of the ledger is not proven: with an event pipe that nobody reads, the quick action is recorded before the `close` effect was read; and the live test can pass although the layer goes only after the command. | Accepted. The delay of 0.2 s alone holds the rule only for an interface that reads at once. New rule in `docs/protocol.md` (`5ad8b1f`), implemented in `dce73f6`: after the `close` effect of a quick action the helper starts nothing until the `close` request of that session arrived (a newer `open` counts the same); after 2 s without it the action is not run and a desktop notification says so. The live test now requires an answer of the compositor from before the command that shows the layer gone, and 0.2 s between the request and the command. |
| 6 | A `wl-copy` whose start has not returned when the helper exits has no owner and stays behind. | Accepted. `end_copy()` now waits, within its limit, for a start in flight, so that `copy_text()` can end its child (`0139001`). A start that stalls longer than the limit can still leave a child; the docstring says so. |
| 7 | After a refill an open tooltip shows the new row's text at once; and a database that another process holds locked without having written gives the cached list where an uncached read says "unavailable". Two copies of the clipboard search. | Tooltip: fixed with finding 1, test `test_a_tip_does_not_pass_to_the_row_that_replaced_it`. Locked database: kept on purpose, nothing was written, so the list is the content of the database; test `test_a_locked_database_gives_the_cached_list_and_no_stale_one`. The second copy of the search is gone (`635ca33`). |

On the benchmark record the reviewer confirmed every direction and every mark from the four files and corrected the wording: cold is the first query of an opening in a resident helper, the window measures end at the first rows, the combined rows quoted the cold median, three marked window measures were missing, and Neon's two figures are not in the saved files. The section above is rewritten accordingly and now holds the numbers of the repaired tree.

Repairs: findings 1, 2, 3 and 7 by the orchestrator (small, each with a test that fails on the candidate); findings 4, 5 and 6 by Claude Opus 5.6 (medium) in its own worktree, each reproduced first, scope checked and diff read by the orchestrator, merged as `f320c86`, `0139001`, `dce73f6`. Behavior that changed with finding 5: a quick action whose window does not report hidden within 2 s is dropped with a notification instead of running in front of the window; while it waits, a later activation waits too.

Recheck by the same reviewer (the same Sol thread) on `38028b6`, confidence 99/100, verdict "not acceptable yet" because of one point:

- Findings 1, 2, 3, 4 and 7: PASS, each with its original reproduction. For finding 3 the reviewer followed the order of events and agreed that nothing survives a close.
- Finding 5: PASS for the reported race (an event pipe left unread for 350 ms: no action; no lock cycle in the wait; a later query is answered while an action waits, a queued activation follows in order). New point: the user activates the color picker and opens the launcher again inside the 0.2 s that the command still waits; the new window is on screen when the picker starts. Decision of the orchestrator: not repaired, stated as a limit in `docs/protocol.md`. The rule is about the window in which the action was chosen. Holding the command back for a reopening would only cover those 0.2 s: a reopening a moment later, while the picker or the region selection runs, puts the launcher on screen with it all the same, and nothing can close a launcher the user has just asked for. The user can overrule this; the repair would be to move the 0.2 s into the helper and drop the action when an `open` arrives in them.
- Finding 6: FAIL at the stated bound, PASS inside it. A start of `wl-copy` that returns or fails within the wait leaves nothing; one that stalls for longer than the helper may wait at its exit (0.1 s) still leaves a child, as the docstring says. Decision: accepted as a limit. It needs a copy that is started in the same moment in which the helper is told to end, and a start that then hangs; a longer wait would delay every exit, and the earlier review asked for an exit that a hanging start cannot hold up.
- Benchmark record: every direction and mark confirmed from `base-1` → `final-3` and `base-2` → `final-4`, both pairs within 5 % on the rows of the table, no slowdown marked; one rounding corrected (15.6 ms). The reviewer also notes that against the runs before the repairs the rows-on-screen measures of the currency list and of the repositories give back a marked gain, which is the refill of row items that was taken out.

Found nothing, by the reviewer's account: the rate-cache repair, the exact-path repair, leaving out the lazy imports, removed assertions or fixtures in the performance diff, a missed committed write in the clipboard signature (rollback journal, WAL appends, checkpoint, restart, replaced file, restored modification times), a calculator input that differs with `--nounits`. Noted without a finding: the expressions of one `qalc` batch share its `ans` variable and a process-level error fails every slot (today's callers build the expressions from checked amounts and unit names); the three-second delay of the power script is outside this repository and unverified (row 41).

### Backend core (wave 1a), round 1: GPT Astra, high, on `912b57c`

Verdict: acceptable after fixes, confidence 97/100. Seven findings, each reproduced by the reviewer, all accepted and given to one Opus fix worker.

| # | Finding | Decision |
| --- | --- | --- |
| R1 | A state or cache directory that resolves into the old launcher's directory (a symlink) lets the import and the history writers change the old launcher's files. | Accepted: resolved directories are compared before any write; writers refuse. |
| R2 | An unreadable source is recorded as missing and the import never runs again. | Accepted: only "does not exist" is a skip; other errors leave the marker unwritten. |
| R3 | A truncated index, a repository cache with non-path entries and a rate cache with a non-numeric time are copied as valid. | Accepted: each is validated; a damaged rate time also counts as stale later. |
| R4 | A command-line test could reach the real ECB address if its local source failed. | Accepted: the shared test environment points both rate sources at local files. |
| R5 | The cancellation test passes with cancellation switched off. | Accepted: the test measures from the cancel signal. |
| R6 | Two assertions accept wrong results (`sin(pi/2)` as `1`; clipboard search beyond the preview). | Accepted: exact string; row kind and id. |
| R7 | A lock file that is a FIFO stalls the import before its two-second limit starts. | Accepted: non-blocking open, regular files only. |

Weaknesses the reviewer found in the old engine itself: the payload for `fzf` is written before the search deadline starts (fixed after all, see N10); an unreadable history file is treated as empty and then replaced, and the index and its roots file are replaced in two steps (both left as they are; N7 narrows the second).

### Backend core (wave 1a), edge-case search: Gemini Neon, high, on `912b57c`

Advisory. Eleven findings, six weaknesses of the old engine and six performance opportunities. Each finding was checked against the code; ten went to the same fix worker, together with the review findings.

| # | Finding | Decision |
| --- | --- | --- |
| N1 | Removing leftover temporary files can raise and abort the whole import. | Accepted: a failed removal is skipped. |
| N2 | A command-line test passes whatever the command prints. | Accepted: the test compares the printed rows. |
| N3 | A damaged `import.json` stops the import for good, or repeats it on every start. | Accepted: a damaged marker counts as "not imported yet" and is replaced. |
| N4 | Empty or relative parts of `XDG_DATA_DIRS` are searched for desktop entries. | Accepted: dropped, as the specification says. |
| N5 | An entry that starts over D-Bus only and has no `Exec` line cannot be started. | Accepted: such entries start through `Gio` directly. Live start over D-Bus stays unverified (no session bus in tests). |
| N6 | The import fails where hard links are not allowed. | Accepted: falls back to a copy. |
| N7 | An unusable destination for the roots file leaves an index without its roots; the index is copied before the roots. | Accepted: roots first, and the index is not kept without them. |
| N8 | A closed output pipe ends the command-line tool with a traceback. | Accepted: it ends quietly. |
| N9 | An index with an unreadable or future modification time is never refreshed. | Accepted: both count as stale. |
| N10 | Writing the payload to `fzf` ignores cancellation and the deadline, and an early exit of `fzf` raises. | Accepted: the write honours both and survives the exit. |
| – | No test covers a helper whose standard input is a pipe that stays open. | Accepted as a test. |
| – | A short write in the recording adapter loses part of an intent. | Rejected: the adapter is test-only, writes one short line per intent to a regular file, and a failed write already fails the test that reads it. |
| – | A rate value of `true` is accepted as a number. | Rejected: the source is the ECB feed or the user's own cache; no path produces a boolean, and the effect is a wrong number on a file the user edited by hand. |

The finding on the rate cache time repeats R3. Left as they are, because the current launcher behaves the same and no requirement covers them: a history entry with a future time is never evicted; a tab in a name hides the entry from `fzf`; `convert:` with an unknown code raises inside the engine (the helper shows "Search unavailable"; the interface never sends such a mode); `Terminal=true` with an empty `Exec`. The performance opportunities (clipboard cache, unit conversion without a process, early stop for recent paths, repeated freshness checks, application listing only on change, `fzf` start cost) wait for the measured phase.

Fixes of R1–R7 and N1–N10 merged at `1f5f231` (fix commits `cb6bc74`, `9faa86f`; 215 backend and helper tests re-run by the orchestrator). The fix worker ran each new test against the unfixed code and saw it fail. Two questions of the worker, both answered "acceptable as is": with an unusable state directory the import stops with an error, and the helper then starts with fresh state; when only the cache directory is shared with the old launcher, the skip is recorded and not retried, because the launcher rebuilds those caches. Starting an application over D-Bus (N5) is proven only as a choice of path, without a session bus.

### Backend core, round 2 (last): GPT Astra, high, on the fix diff `5384976..9faa86f`

Verdict: acceptable after fixes, confidence 96/100. Eleven of the seventeen earlier findings resolved, six partly; the reviewer ran the 130 focused tests and reproduced every new point. Two of them were regressions of the fixes themselves.

| # | Finding | Decision |
| --- | --- | --- |
| B1 | Where hard links are refused, the import's "check, then replace" can overwrite a history saved in between (reproduced with a real history write). | Accepted: atomic rename that never replaces (`renameat2`); without it the file fails and is retried at the next start. |
| B2 | A lock file name that is a symlink lets the launcher create and hold a lock file in the old launcher's directory. | Accepted: own locks are opened without following links, regular files only. |
| B3 | A refused non-blocking write to `fzf` aborts the search (fault injection; not seen naturally). | Accepted. |
| B4 | A repository path with an embedded NUL passes validation and breaks the search. | Accepted. |
| B5 | A marker file that is a FIFO stalls the start. | Accepted: read without waiting, regular files only. |
| B6 | A roots file that links to the import's own temporary copy counts as "already in place" and is then lost. | Accepted: a link is never in place. |
| B7 | The test for an undeletable leftover passes with the old code. | Accepted: it has a real leftover now. |
| – | A relative record in the middle of the imported file index is not noticed. | Rejected: the old launcher writes that file itself, the import happens once, a full scan of 85 MB is not worth it, and the index is rebuilt within minutes. |
| – | A marker with an empty or made-up result set counts as a finished import. | Rejected: only the launcher writes the marker, atomically and only without failures. |

Fixes merged at `013cd92` (commits `bd73c4f`, `7e8e2a7`; each with a test that fails without it). This unit has had its two rounds; the orchestrator read the fix diff itself, and the final Sol review covers the whole tree again. Known and left: a repository cache edited by hand to hold a lone surrogate character would make the repository search show "Search unavailable"; a symlinked `import.lock` makes every start report the failed import and continue without it.

### Helper (wave 1b), round 1: GPT Astra, high, on `da3480e`

Verdict: acceptable after fixes, confidence 94/100. The reviewer could not run the tests (the shared build budget was held by the live tests of wave 3), so its findings rest on reading the code; the orchestrator checked each against the code before deciding. Fixes go to a second Opus fix worker, on files no other worker touches.

| # | Finding | Decision |
| --- | --- | --- |
| H1 | A rate download started by an earlier opening can replace newer rates that a later opening read from disk. | Accepted: after a job the engine never holds rates older than the cache file. |
| H2 | When the interface stops reading events but keeps the pipe open, the end of input is never seen and the helper does not exit. | Accepted: reading the input no longer depends on writing events. |
| H3 | A last request without its newline is carried out at the end of input. | Accepted: it is dropped. |
| H4 | The cancellation test passes when the engine never receives the cancellation (the search's own three-second limit ends the child). | Accepted: measured from the cancel, limit well below three seconds. |
| H5 | The action test would not notice Tab carrying out the action. | Accepted: the count is taken before Tab. |
| H6 | One protocol test builds an engine outside the isolated test environment and so reads the real home's caches and history. | Accepted: it runs under the shared isolated test case. It only read; nothing was written. |
| H7 | Three asynchronous tests check before the work they wait for has provably ended; one read has no time limit. | Accepted. |
| H8 | Unknown fields of a request are copied into the timing trace. | Accepted: a trace line is built from the fields the protocol defines; unknown modes are written as a fixed word. |
| H9 | Rows count as delivered when writing them failed. | Accepted: rows become activatable only when written. |
| H10 | A request line and the queue of pending queries have no size limit. | Line limit accepted (1 MiB). Queue limits rejected: a cancelled query returns at once, the only sender is the launcher's own window at typing speed, and a search ends after three seconds. |

Open points from wave 1b, not changed: message rows for input errors carry no warning tone (the engine has none; the fixtures showed one); a file whose name is not valid UTF-8 can be found by typing but not opened, as in the current launcher, because `fzf` replaces the invalid bytes.

## Problems

- Live test `test_a_helper_that_cannot_start` failed once in six runs: its set-up removed the test home while a compositor wrote its shader cache there (`Directory not empty: …/.cache/mesa_shader_cache`). Fixed in `8214a43` by keeping the shader caches; no recurrence in seven runs.
- Live test `UseTest.test_files` failed in about one of four runs (`3 != 1` after typing `budget`): the test counted generations instead of waiting for the interface to apply the rows of its last key. Same weakness as review finding I3; fixed with the interface fixes of that review (see the review record).
- `docs/protocol.md` named the `trace` request one merge before wave 4 implemented it, so the protocol-example test failed on `feat/launcher` between `35fd924` and `30cfd2f`. Passing since the merge of wave 4.

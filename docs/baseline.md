# Launcher baseline

Build a standalone Quickshell launcher for Hyprland with the behavior behind Super + Space and the visual language of Waybar, Quickshell Music, and Quickshell Calendar. This inventory comes from the stowed configuration and its source. Live behavior still needs verification.

## Feature parity

| Area | Current behavior to account for |
| --- | --- |
| Open and close | Super + Space toggles a centered, approximately 600 × 500 overlay on the monitor under the pointer. Hyprland dims around it. Opening gives the search box keyboard focus. |
| Applications | List visible desktop entries alphabetically with icons and descriptions. Include Flatpaks from the configured XDG data paths. Fuzzy-filter apps as the user types. Launch terminal entries with `$TERMINAL` or Kitty, preserving desktop-entry arguments and working directory. |
| Menu navigation | Show seven tool menus above apps when the query is empty. Tool menus and conversion/quick-action categories sort by most recent use across logins. Main-menu typing searches apps. Use ↑/↓ or mouse to select, Enter or click to act, Tab for contextual completion, and Escape or Back to return. Escape closes the main menu. Follow the current scrolling behavior as the selection passes the middle of the list. |
| Find files and directories | Fuzzy-match indexed paths (including hidden paths) in configurable roots, currently the home directory. Skip caches, dependencies, trash, and Git metadata. Cap query results at 20. Show up to 100 recent paths with an empty query, combining launcher history with desktop recent files, removing duplicates and missing paths. Open folders in Dolphin and files in their default app. |
| Search the web | Send the query to DuckDuckGo in the default browser. |
| Calculate | Evaluate arithmetic, powers, roots, and trigonometry live with Qalculate. Clear stale results on input change, show invalid or incomplete input, and copy the value on selection. |
| Convert currencies and units | Browse or search currency, weight, length, temperature, volume, time, area, speed, and data size. Select a source, choose a target, or type a full expression such as `10 CHF to EUR`. Support name/code/alias search, Tab completion, a default amount of one when selecting a source, live results, and copying the value with its unit. Currency results include the rate date and cache status. The current catalog has 154 fiat currencies. Keep valid cached rates available offline and offer an explicit fetch for missing rates. Units work locally. |
| Clipboard history | Fuzzy-search text from the existing read-only clipboard-history database. Preview plain text and preserve whitespace and line breaks when copying. Skip binary entries from the text tracker. The tracker continues collecting clipboard history. |
| Repositories | Fuzzy-search Git repositories and worktrees. Show cached matches while discovery refreshes in the background. Honor the existing depth override and directory exclusions. Open the selected path in Kitty running `nvim .` and record it in recent paths. |
| Quick actions | Search across **Screenshots**, **Desktop**, **Audio**, and **Session & power**. Include region/window/monitor captures with Satty, screen-color picking, notification and Waybar toggles, speaker and microphone mute, lock, suspend, hibernate, logout, restart, and shutdown. Capture after the launcher closes. Preserve the existing power-action script delay. |
| Background data | Use cached file/rate data immediately when available. The current Hyprland startup schedule refreshes both after 70 seconds. Opening checks file-index freshness at five minutes and rates at one hour or when incomplete. Keep typing responsive and discard superseded results. Preserve existing histories or define their migration explicitly. |

Legacy native Wofi preferences include a dark vertical app menu, case-insensitive input, a 100 ms filter interval, and 40 px icons. A separate `wofi-wifi-menu` config lists SSID, in-use status, bars, and security, with its own position and offsets. No invocation of that legacy menu surfaced in the dotfiles scan. Waybar's configured network click uses the KDE network picker. The council should address the Wi-Fi finding explicitly when defining parity and flag any scope decision that needs the user's input.

## Style references

| Token | Observed value |
| --- | --- |
| Primary accent | `#96d8ff` |
| Main text | `#cdd6f4` |
| Muted text | `#a6adc8` |
| Dark panel surface | `#11111b` in Music, Calendar, and Waybar menus. Waybar also uses translucent `#15121b` for bar modules. |
| Hover | `#122646`, with transparency in parts of Waybar. |
| Selection and borders | Music and Calendar use the primary accent at 12% for selection and 22% for divider lines. Waybar uses 12% for active workspaces and an accent outline on menus. |
| Warning and error | `#f9e2af` and `#ff7b92` |
| Typeface | JetBrainsMono Nerd Font |
| Geometry | Calendar uses a 10 px corner radius, 6 px spacing unit, 16 px panel inset, and a 14 px body size. Waybar menu corners are also 10 px. |

Use the panel styling, hierarchy, and keyboard focus treatment of these apps as the visual reference. Check the results at relevant display sizes and scale factors.

## Local references

Paths use `~` for the local home directory and point to the existing projects.

- `~/.dotfiles/.config/wofi/{README.md,config,menu.css,menu,search-roots}` documents the current launcher and native Wofi settings.
- `~/.dotfiles/.config/hypr/scripts/{wofi_launcher.py,wofi_engine.py,wofi_live.py}` contains the entry point, search and action behavior, and GTK frontend. Terminal tests live under `~/.dotfiles/.config/hypr/tests/`.
- `~/.dotfiles/.config/hypr/sources_lua/{app_variables,keybindings,autostart,windows_and_workspaces}.lua` contains the command, Super + Space binding, cache-refresh schedule, and dimming rule. Dotfiles reference commit `68d8fc5c`.
- `~/.dotfiles/.config/waybar/style.css` contains the active bar palette and menu treatment. The Quickshell Bar preview at `~/Github/quickshell-bar/bar/PreviewBar.qml` is another integration and styling reference, at `fe81d10`.
- `~/Github/quickshell-music/quickshell/music/Player.qml` and `SetupView.qml` show the desktop panel styling at `39332ff`.
- `~/Github/quickshell-calendar/quickshell/calendar/Theme.qml` defines the calendar theme at `80a8a49`.
- Local package database at inventory time reports Quickshell `0.3.2-1` and Qt Base `6.12.1-2`.

The implementation plan should cover a reversible Hyprland handoff, a launcher preview with test data and inert actions, and evidence for responsiveness. Use fixtures or recorded action intents for actions that could change desktop state during automated review.

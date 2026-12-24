# Quickshell Launcher technical reference

[First use](README.md#quick-start) · [Hyprland setup](docs/integration.md) · [Development guide](DEVELOPMENT.md)

This reference covers commands, per-feature requirements, configuration files, environment variables, optional integrations, storage, privacy and troubleshooting for Quickshell Launcher.

## Requirements and compatibility

Only Hyprland on Linux is tested. Another Wayland compositor with layer-shell support may work, but none has been tested in daily use. Source usage is tested on one Arch Linux desktop with Hyprland. The AppImage has been verified in a clean Ubuntu 24.04 container and in an isolated Hyprland session without a real display, and has not been used on a real desktop yet.

### AppImage requirements

The AppImage targets x86-64 Linux with glibc 2.39 or newer. It bundles Quickshell 0.3.2, Qt 6.12.1, Python 3.12 with PyGObject, `fzf` 0.75.0, `fd` 10.5.2, `qalc` 5.13.2, `wl-copy` and JetBrainsMono Nerd Font in Regular and Bold.

Your system provides:

- A Wayland compositor with layer-shell support.
- OpenGL and EGL graphics libraries and drivers. On Ubuntu 24.04 these are `libgl1`, `libegl1`, `libopengl0`, `libdrm2`, `libgbm1`, `libwayland-client0` and `ca-certificates`.
- `bash`, `grep` and `util-linux` for `flock`.
- The programs the launcher only starts for you, such as `xdg-open`, your terminal and any quick-action tools or scripts.

### Checkout requirements

Running from a checkout needs these packages on your system:

- Hyprland, or another Wayland compositor with layer-shell support.
- Quickshell 0.3 with its `qs` command on Qt 6.9 or newer. Tested with 0.3.2 and Qt 6.12.
- Python 3.12 or newer with PyGObject.
- `fzf` 0.68.0 or newer for every fuzzy search: applications, files, clipboard entries, repositories and quick actions. Calculating, a conversion you type in full and the web search work without it. An older version fails with `Fuzzy suggestions require fzf 0.68.0 or newer; found <version>`.
- `bash`, `util-linux` for `flock`, plus `grep`, `readlink`, `dirname`, `timeout` and `sleep`.
- JetBrainsMono Nerd Font is the interface font. It is optional from a checkout, and Qt falls back to another font if it is missing.

Optional `ionice` and `nice` lower background file-indexing priority. Optional `notify-send` displays desktop notifications when a quick action fails after the window closes.

### Requirements by feature

| Feature | Required programs or files |
| --- | --- |
| File search and repository search | `fd`, or `fdfind` on Debian and Ubuntu |
| Opening files, folders and web searches | `xdg-open` |
| Opening Git repositories and worktrees | The editor in `$VISUAL` or `$EDITOR`, or your default application for text files |
| Terminal applications and terminal editors | `$TERMINAL`, `xdg-terminal-exec` or an installed terminal |
| Calculator and unit conversions | `qalc` from Qalculate. Currency conversions do not need `qalc` |
| Copying results and clipboard entries | `wl-copy` from `wl-clipboard` |
| Clipboard history | A clipboard tracker that writes `~/.clipboard.sqlite` |
| Quick actions | `hyprpicker`, `swaync-client`, `wpctl`, and optional user scripts below |

## Commands and AppImage options

Use `~/.local/bin/quickshell-launcher` for an installed AppImage, `bin/quickshell-launcher` from a checkout, or the `.AppImage` file directly.

| Command | Effect |
| --- | --- |
| `toggle [monitor]` | Opens the launcher on the named monitor, or closes it. Starts the launcher if stopped |
| `open [monitor]` | Opens the launcher, or moves an open window to the named monitor without losing typed text. Starts the launcher if stopped |
| `close` | Closes the window while the launcher keeps running. Starts nothing if stopped |
| `start` | Starts the launcher in the background without opening the window |
| `stop` | Ends the launcher and its Python helper |
| `status` | Prints `running` with exit status 0, or `stopped` with exit status 1 |
| `refresh-data` | Forces a currency rate download and rebuilds the file index in parallel |
| `import-wofi` | Imports histories and caches from the author's earlier Wofi launcher once and prints per-file results |
| `help`, `-h`, `--help` | Prints usage text |

Without a monitor name, the compositor chooses where the window opens.

The AppImage and its installed command also accept three management options:

| Option | Effect |
| --- | --- |
| `--install` | Unpacks the launcher below `${XDG_DATA_HOME:-~/.local/share}/quickshell-launcher/` and writes `~/.local/bin/quickshell-launcher` without `sudo` |
| `--uninstall` | Stops the launcher if running and removes the unpacked files and `~/.local/bin/quickshell-launcher`. Histories, caches and settings stay on disk |
| `--version` | Prints the launcher version |

Calling `~/.local/bin/quickshell-launcher` avoids mounting the AppImage on every press, so it opens faster than calling the `.AppImage` file directly. If your system cannot mount AppImages with FUSE, run the AppImage once with `--appimage-extract-and-run --install`, then use `~/.local/bin/quickshell-launcher`. You cannot start a background instance directly with `--appimage-extract-and-run`, because the AppImage runtime deletes its temporary directory as soon as the command exits.

`--install` and `--uninstall` check ownership markers before modifying `~/.local/bin/quickshell-launcher` or the unpacked files. If a file or directory belongs to something else, they stop without touching it.

## Settings and environment variables

### File search roots

File search indexes your home directory by default. To search other directories, create `${XDG_CONFIG_HOME:-~/.config}/quickshell-launcher/search-roots` with one directory per line. The launcher ignores blank lines and lines starting with `#`, and expands leading `~` and environment variables. Each entry must resolve to an existing absolute directory. The file replaces the default, so list your home directory in it if you still want it searched.

If `search-roots` does not exist in `quickshell-launcher/`, the launcher falls back to `${XDG_CONFIG_HOME:-~/.config}/wofi/search-roots`.

The file index skips `.git`, `.cache`, `node_modules`, `.venv`, `Trash` and the files of the installed AppImage. When you open the launcher, the helper rebuilds the index in the background if it is older than five minutes or if the configured search roots changed.

### Repository search

Repository search scans for `.git` directories and files so both Git repositories and worktrees appear. By default it starts at `/` and searches up to depth 6 with a 60-second timeout. It skips any path containing `.cache`, `.claude`, `.cargo`, `.local`, `.codex`, `.pub-cache`, `.fzf`, `proc`, `sys`, `dev`, `run`, `tmp` or `System_BackUp`.

Opening the Repositories menu shows cached results right away while a fresh scan runs in the background. Set `LAUNCHER_REPO_ROOT` to limit the starting directory and `REPOS_WOFI_MAX_DEPTH` to change the maximum depth.

### Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `TERMINAL` | First installed terminal | Terminal command for `Terminal=true` desktop entries and for editors that run in a terminal. Split using shell quoting rules and followed by `-e` and the command. A whitespace-only value or a missing program causes an error |
| `VISUAL`, `EDITOR` | Default application for text files | Editor command for repositories. `VISUAL` comes first. Split using shell quoting rules |
| `LAUNCHER_REPO_ROOT` | `/` | Starting directory for repository discovery |
| `REPOS_WOFI_MAX_DEPTH` | `6` | Maximum directory depth for repository discovery, minimum `1` |
| `LAUNCHER_OFFLINE` | Unset | Set to `1` to block currency rate downloads and use cached rates only |
| `LAUNCHER_RATE_URLS` | Built-in JSON mirrors | Space-separated list of override URLs for JSON currency rates |
| `LAUNCHER_ECB_URL` | ECB daily XML feed | Override URL for the fallback currency rate feed |
| `QS_ICON_THEME` | Unset | Icon theme name for Qt. In the AppImage, when unset and `QT_QPA_PLATFORMTHEME` is not `kde`, the launcher reads `qt5ct`, `qt6ct` or GTK 3/4 icon theme settings |
| `XDG_CONFIG_HOME` | `~/.config` | Base directory for `search-roots` and quick-action scripts |
| `XDG_CACHE_HOME` | `~/.cache` | Base directory for caches |
| `XDG_STATE_HOME` | `~/.local/state` | Base directory for histories and the import record |
| `XDG_DATA_HOME` | `~/.local/share` | Base directory for `recently-used.xbel` and the unpacked AppImage |
| `XDG_DATA_DIRS` | `/usr/local/share:/usr/share` | Application `.desktop` search paths. Flatpak export paths `~/.local/share/flatpak/exports/share` and `/var/lib/flatpak/exports/share` are added automatically when missing |
| `XDG_RUNTIME_DIR` | Required by session | Holds the start/stop lock file and the AppImage runtime copy |

The four `XDG_*_HOME` variables count only with an absolute path. With a relative one the launcher uses the default.

Restart the launcher with `stop` and `start` after changing environment variables in your session.

## Optional integrations

### Quick actions

> [!WARNING]
> Shut down, restart and log out run on one press of Enter or one click without a confirmation prompt. The action starts 0.2 seconds after the window is hidden, unless your own power script waits.

The launcher looks up scripts under `${XDG_CONFIG_HOME:-~/.config}` and requires them to be executable. This repository does not include them, so provide your own scripts at those paths if you want those entries.

| Category | Menu entries | Command or script required |
| --- | --- | --- |
| Screenshots | Screenshot region, Screenshot window, Screenshot monitor | `~/.config/hypr/scripts/screenshot.py` called with `region`, `window` or `output` |
| Desktop | Pick screen color | `hyprpicker --autocopy --format hex` |
| Desktop | Toggle notifications | `swaync-client -t -sw` |
| Desktop | Toggle Waybar | `~/.config/hypr/scripts/toggle_waybar.sh` |
| Audio | Mute/unmute speakers, Mute/unmute microphone | `wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle` and `wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle` |
| Session & power | Lock screen, Suspend, Hibernate, Log out, Restart, Shut down | `~/.config/waybar/scripts/power_action.sh` called with `lock`, `suspend`, `hibernate`, `logout`, `reboot` or `shutdown` |

The launcher omits any action whose program or script is missing or not executable, hides empty categories and hides the Quick actions menu when no action is available. If a program disappears between listing and Enter, the window stays open and shows an error naming the missing path.

When you trigger a quick action, the launcher hides its window first, waits up to two seconds for the hide confirmation, and then waits 0.2 seconds before starting the command so the window is off screen. If the window does not close in time, the action does not run and `notify-send` shows a notification when available.

### Clipboard history

The Clipboard history menu opens `~/.clipboard.sqlite` in read-only mode with a 0.5-second timeout. It expects a table named `c` with an integer `id` column and a `contents` column:

```sql
SELECT MAX(id), CAST(contents AS BLOB) FROM c GROUP BY contents ORDER BY MAX(id) DESC
```

The launcher skips rows that are not valid UTF-8, such as binary image data, and collapses duplicate texts so the newest `id` comes first. Any clipboard tracker that writes this table works.

### Openers and search providers

- Files and directories open with `xdg-open`, so in the default applications of your desktop. `xdg-mime default <name>.desktop inode/directory` changes the file manager.
- Git repositories and worktrees open in the editor from `VISUAL`, or from `EDITOR` if `VISUAL` is unset. An editor with its own window gets the path of the repository. Any other editor runs in your terminal, inside the repository, as `<editor> .`. The launcher treats an editor as graphical when an installed desktop entry starts the same program without `Terminal=true`. With `-nw` or `--no-window-system` in the variable it always uses the terminal, and for `emacsclient` also with `-t` or `--tty`.
- Without both variables, repositories open in your default application for text files. Some graphical editors cannot open a folder. Set `VISUAL` to another editor then.
- Web searches open `https://duckduckgo.com/?q=<query>` with `xdg-open`.
- Terminal applications run through `$TERMINAL` with `-e`. `gnome-terminal`, `ptyxis` and `kgx` get `--` instead, and `xfce4-terminal`, `mate-terminal` and `terminator` get `-x`. Without `TERMINAL` the launcher takes the first of these that is installed: `xdg-terminal-exec`, `x-terminal-emulator`, `kitty`, `foot`, `alacritty`, `ghostty`, `wezterm`, `konsole`, `gnome-terminal`, `ptyxis`, `kgx`, `xfce4-terminal`, `mate-terminal`, `terminator`, `xterm`.

The launcher reads these variables from the environment it was started in. A value that is set only in `~/.bashrc` does not reach a launcher that Hyprland starts. Set it as an environment variable in your Hyprland configuration and log in again.

### One-time Wofi import

On its first start, or when you run `import-wofi`, the launcher copies histories and caches once from `${XDG_STATE_HOME:-~/.local/state}/wofi/` and `${XDG_CACHE_HOME:-~/.cache}/wofi/` if those files exist. It never writes to Wofi's directories. A stock Wofi setup does not create these files, so nothing is imported and the launcher starts with empty histories. See [Coming from the author's Wofi launcher](docs/integration.md#coming-from-the-authors-wofi-launcher).

## Data, storage and privacy

### Storage locations

| Location | Contents |
| --- | --- |
| `${XDG_CACHE_HOME:-~/.cache}/quickshell-launcher/` | `files.index`, `files-roots.json`, `files.lock`, `exchange-rates.json`, `repositories.json` |
| `${XDG_STATE_HOME:-~/.local/state}/quickshell-launcher/` | `submenu-usage.json`, `path-history.json`, `history.lock`, `import.json`, `import.lock` |
| `${XDG_DATA_HOME:-~/.local/share}/recently-used.xbel` | Desktop recent files, read-only, merged with `path-history.json` up to 100 existing paths |
| `${XDG_DATA_HOME:-~/.local/share}/quickshell-launcher/app` | Symlink to the installed copy, a directory `unpacked-appimage-<random>` beside it, both created by `--install` |
| `~/.local/bin/quickshell-launcher` | Wrapper command created by `--install` |
| `$XDG_RUNTIME_DIR/quickshell-launcher.lock` | Lock file preventing concurrent starts or stops |
| `$XDG_RUNTIME_DIR/quickshell-launcher-app-$WAYLAND_DISPLAY` | Runtime copy of the interface and helper used by the AppImage, one for each display |

### Network access

Downloading currency exchange rates is the launcher's only network request. It tries two JSON mirrors in order, each with a five-second timeout:

1. `https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/eur.json`
2. `https://latest.currency-api.pages.dev/v1/currencies/eur.json`

If both fail and a valid cache exists in `exchange-rates.json`, the launcher keeps using that cache and labels conversions as `offline cache`. If no cache exists, it falls back to the European Central Bank daily XML feed at `https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml`. A complete download counts as fresh for one hour, and the launcher does not download again in that time. Older rates stay in the cache and still serve conversions when a later download fails.

Web search does not make network requests from the launcher. It passes the DuckDuckGo URL to `xdg-open`.

### Clipboard privacy

The helper keeps clipboard previews in memory only while the window is open and clears them when the window closes. It never writes clipboard text to logs, traces or state files. Before copying a selected entry, the helper checks that the row's `id` still holds the exact same bytes using a per-process keyed digest. If the entry expired or changed in the meantime, the launcher copies nothing and keeps the window open with a message.

## Updates and recovery

To update an installed AppImage, download the new version, verify its `.sha256` file and run `--install` on it. `--install` works in this order:

1. It unpacks the new version into a directory of its own and checks that its programs run on your computer.
2. If the launcher is running, it stops it and starts the new version.
3. When that works, it switches the symlink `${XDG_DATA_HOME:-~/.local/share}/quickshell-launcher/app` to the new version and removes the old one.

If a step fails, the old version stays installed, and a launcher that was running is started again. If `--install` is cut off, the old version stays installed too. Run `--install` again in that case, which also removes what was left. Histories, caches and settings stay untouched.

If a launcher in another session of yours still runs from the old version, that version stays on disk until a later `--install`. An update also stays in the directory of the first installation when `XDG_DATA_HOME` has changed since. Use `--uninstall` and `--install` to move it.

To roll back, run `--install` from a previous AppImage file.

To clear histories and caches, stop the launcher first with `quickshell-launcher stop`, then remove `~/.cache/quickshell-launcher` and `~/.local/state/quickshell-launcher` or their XDG equivalents. Removing `~/.config/quickshell-launcher/search-roots` restores default home-directory indexing. Full Hyprland removal steps are in [Remove it](docs/integration.md#remove-it).

## Limits and troubleshooting

| Symptom or limit | Cause or check | What to do |
| --- | --- | --- |
| `Fuzzy suggestions require fzf 0.68.0 or newer; found ...` | Installed `fzf` is older than 0.68.0 | Upgrade `fzf`, or use the AppImage |
| AppImage reports a FUSE error | System lacks FUSE support | Run `./Quickshell_Launcher-<version>-x86_64.AppImage --appimage-extract-and-run --install`, then use `~/.local/bin/quickshell-launcher` |
| `--install` or `--uninstall` says a file belongs to something else | Existing file lacks the launcher's ownership marker | Inspect `~/.local/bin/quickshell-launcher` and `${XDG_DATA_HOME:-~/.local/share}/quickshell-launcher/app`, move unrelated files aside and retry |
| `Search stopped. Restarting…` or `Search is unavailable` | The Python helper exited unexpectedly. It restarts after three seconds and stops retrying after three exits in a row | Reopen the launcher to retry, or inspect the `qs` log |
| Missing quick action or missing Quick actions menu | Required program is not on `PATH`, or script is missing or not executable | Install the tool or add an executable script at the path listed under [Quick actions](#quick-actions) |
| Notification says the launcher window did not close | Window did not hide within two seconds after choosing a quick action | Try again once the compositor responds |
| Application icons missing in the AppImage | Desktop icon theme was not detected automatically | Set `QS_ICON_THEME` to your theme name and restart the launcher |
| Non-UTF-8 file name shows `?` | Invalid UTF-8 bytes are replaced with `?` for display | Press Enter on the row directly to open the file. Avoid Tab completion on that name, because the `?` text does not match the raw bytes |
| Clicking outside does not close the window | Intentional behavior | Press Escape or your toggle key combination |
| Reopening right after screenshot or color picker shows the launcher | Quick action starts 0.2 seconds after the original window closes | Wait for the picker or screenshot prompt before reopening |

To inspect runtime logs from a checkout, run:

```bash
qs log -p ~/quickshell-launcher/quickshell/launcher/shell.qml
```

For an installed AppImage, run the following if `qs` is installed on your system:

```bash
qs log -p "$XDG_RUNTIME_DIR/quickshell-launcher-app-$WAYLAND_DISPLAY/quickshell/launcher/shell.qml"
```

## Further reading

- [README](README.md)
- [Use the launcher in Hyprland](docs/integration.md)
- [Development guide](DEVELOPMENT.md)
- [Third-party notices](packaging/THIRD_PARTY.md)

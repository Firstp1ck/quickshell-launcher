# Quickshell Launcher

A keyboard-driven launcher for Hyprland. Start applications, find files, search clipboard entries and Git repositories, calculate, convert currencies and units, and run desktop and power actions from one search box.

With the AppImage you can start applications, search files, calculate and convert units without installing anything else. Web search needs `xdg-open`, and currency conversion needs a network connection for its first download of the rates. Quick actions appear only when their program or your own script exists on your system, and clipboard history reads an external clipboard tracker's database.

The launcher was used from source on one Arch Linux desktop with Hyprland. The AppImage has been tested only without a display: in a clean Ubuntu 24.04 container under Sway, and in an isolated Hyprland session. It has not been used on a real desktop yet.

**[Quick start](#quick-start)** · [General usage](#general-usage) · [Hyprland setup](docs/integration.md) · [Technical reference](TECHNICAL.md) · [Development](DEVELOPMENT.md)

## Main Window

![Main window listing seven menus above installed applications](docs/images/main.png)

All images are offscreen renders of the real interface with made-up data.

## Quick start

### Install the AppImage

You need x86-64 Linux with glibc 2.39 or newer, a Wayland compositor with layer-shell support, OpenGL drivers, `bash`, `grep` and `util-linux`. Only Hyprland is tested. The AppImage bundles Quickshell 0.3.2, Qt 6.12.1, Python 3.12 with PyGObject, `fzf`, `fd`, `qalc`, `wl-copy` and the interface font. Your system provides `xdg-open`, your terminal and any programs that quick actions start.

Download `Quickshell_Launcher-0.1.0-x86_64.AppImage` and its `.sha256` file from the [latest release](https://github.com/Firstp1ck/quickshell-launcher/releases/latest). Skip the large `.tar` file unless you need dependency sources. In the download folder, run:

```bash
sha256sum -c Quickshell_Launcher-0.1.0-x86_64.AppImage.sha256
chmod +x Quickshell_Launcher-0.1.0-x86_64.AppImage
./Quickshell_Launcher-0.1.0-x86_64.AppImage --install
~/.local/bin/quickshell-launcher toggle
```

`--install` unpacks the launcher for your user without `sudo` and creates `~/.local/bin/quickshell-launcher`. That command opens faster than running the AppImage file each time. If FUSE fails, run `--appimage-extract-and-run --install` once, then use `~/.local/bin/quickshell-launcher`.

### Run from a local checkout

Without the AppImage, install Quickshell 0.3 with `qs` on Qt 6.9 or newer, Python 3.12 or newer with PyGObject, `fzf` 0.68.0 or newer, and `fd` or `fdfind`, plus optional `qalc` and `wl-copy`. See [requirements by feature](TECHNICAL.md#requirements-by-feature). From the checkout root, run:

```bash
bin/quickshell-launcher toggle
```

### First search and stopping

1. The first `toggle` starts the background process and opens the window.
2. Type part of an application's name, pick a row with the arrow keys and press Enter to start it.
3. Press Escape or run `toggle` again to close the window. The launcher stays running in the background so the next opening is fast.
4. Run `~/.local/bin/quickshell-launcher stop` or `bin/quickshell-launcher stop` to end the launcher and its helper.

To bind a key in Hyprland, next to the launcher you use now or in its place, follow [Use the launcher in Hyprland](docs/integration.md). It covers Super + Space, login startup and removal.

## General usage

The empty window lists up to seven menus above your applications, ordered with the most recently used menus first. Typing on the main screen searches only applications. Press Enter or click to activate a row, Tab to complete, and Escape to go back or close.

> [!WARNING]
> Shut down, restart and log out run on one press of Enter or one click without a confirmation prompt. The action starts 0.2 seconds after the window is hidden, unless your own power script waits.

| Menu | What it does |
| --- | --- |
| Find files and directories | Searches names in your home directory and lists recent paths while empty |
| Search the web | Opens a DuckDuckGo search in your default browser |
| Convert currencies and units | Converts expressions such as `10 CHF to EUR` or `10 kg to lb` and copies the result |
| Calculate | Evaluates math expressions while you type and copies the result |
| Clipboard history | Searches earlier text entries in `~/.clipboard.sqlite` and copies one again |
| Repositories | Opens a Git repository or worktree in your text editor |
| Quick actions | Runs available desktop, audio, screenshot and power actions, hiding entries whose program or script is missing |

### Find files and directories

![File search results for the query rep showing matching files and directories](docs/images/files.png)

Press Tab to complete a path. To search other directories, list them in `~/.config/quickshell-launcher/search-roots`. That list replaces the home directory, so include it there if you still want it searched.

### Convert currencies and units

![Conversion categories listing Currency, Weight, Length, Temperature, Volume, Time, Area, Speed and Data size](docs/images/conversions.png)

Choose a category or type an amount and unit directly. Enter copies the result.

### Calculate

![Calculator evaluating 6*10 and showing = 60](docs/images/calculator.png)

Arithmetic and math functions update as you type, and Enter copies the result.

### Update and remove

To update, download a newer AppImage and run `--install`. If the launcher is running, it replaces the files and restarts automatically.

To remove the installed AppImage, run `~/.local/bin/quickshell-launcher --uninstall`. Histories, caches and settings remain on disk. See [Remove it](docs/integration.md#remove-it) to also remove Hyprland bindings and stored data.

## Limits and privacy

The launcher keeps clipboard text in memory only while the window is open and never writes it to logs or state files. Currency rate downloads are the launcher's only network request. Web searches open DuckDuckGo in your browser.

- Wi-Fi control is not included.
- Clicking outside the window does not close it.
- The launcher stays in memory while closed until you run `stop`.
- Folders open in your default file manager. Repositories open in the editor from `VISUAL` or `EDITOR`, in your terminal if the editor needs one. Without these variables they open in your default application for text files, and some of those cannot open a folder. See [Openers](TECHNICAL.md#openers-and-search-providers).
- Quick actions wait up to two seconds for the window to hide; if it stays open, the launcher skips the action and notifies you. Reopening the launcher right after choosing a screenshot or color picker leaves it on screen.
- Non-UTF-8 file names show `?` in place of invalid bytes. Pressing Enter on the row still opens the file.

See [TECHNICAL.md](TECHNICAL.md) for all commands, environment variables, custom quick-action scripts and troubleshooting, and [DEVELOPMENT.md](DEVELOPMENT.md) to work on the launcher.

## License

Quickshell Launcher is [MIT licensed](LICENSE). Third-party software in the AppImage keeps its own licenses, listed in [packaging/THIRD_PARTY.md](packaging/THIRD_PARTY.md).

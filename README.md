# Quickshell launcher

A keyboard-driven launcher for Hyprland. It starts applications, finds files, clipboard entries and Git repositories, calculates, converts currencies and units, and runs desktop and power actions from one search box. It is built for the author's desktop, so some actions call that setup's own scripts and programs.

## Quick start

You need a running Hyprland session and the [required packages](#requirements). There is nothing to install: the launcher runs from the checkout. From its root directory:

```bash
bin/quickshell-launcher toggle
```

The first call starts the launcher in the background and opens it. Type a part of an application's name, choose with the arrow keys and press Enter to start it. The same command closes the window again.

To end the background process:

```bash
bin/quickshell-launcher stop
```

To put the launcher on a key, next to Wofi or in its place, follow [Use the launcher in Hyprland](docs/integration.md). That guide also covers the way back.

## What it does

The empty launcher lists seven menus above the applications. The menus you used last come first. Typing there searches only the applications.

| Menu | What it does |
| --- | --- |
| Find files and directories | Searches file and directory names, and lists recent paths while the search is empty |
| Search the web | Opens a DuckDuckGo search in the default browser |
| Convert currencies and units | Converts expressions such as `10 CHF to EUR` and copies the result |
| Calculate | Shows the result while you type and copies it |
| Clipboard history | Searches earlier text entries and copies one again |
| Repositories | Opens a Git repository or worktree in Neovim |
| Quick actions | Takes screenshots, picks a color, toggles notifications, Waybar and mute, locks the screen and runs power actions |

Enter or a click runs the selected entry, Tab completes, and Escape goes back or closes the window.

> [!WARNING]
> Shut down, restart and log out run on one key press, without a question. The only pause is the delay in the power script of the desktop.

## Requirements

Always needed:

- Hyprland, or another Wayland compositor with layer-shell support. Only Hyprland is tested.
- Quickshell 0.3 with its `qs` command. Tested with 0.3.2.
- Python 3 with PyGObject.
- `fzf` for every search.

Needed by single features:

| Feature | Programs |
| --- | --- |
| File search and repositories | `fd` |
| Opening files, folders and web searches | `xdg-open`, Dolphin for folders |
| Opening repositories | Kitty and Neovim |
| Terminal applications | `$TERMINAL`, or Kitty if it is not set |
| Calculator and unit conversion | `qalc` from Qalculate |
| Copying | `wl-copy` |
| Clipboard history | A clipboard tracker that writes `~/.clipboard.sqlite` |
| Quick actions | `hyprpicker`, `swaync-client`, `wpctl` |
| Screenshots, Waybar and power actions | `screenshot.py` and `toggle_waybar.sh` in `~/.config/hypr/scripts/`, `power_action.sh` in `~/.config/waybar/scripts/` |

File search covers the home directory. To search other places, list one directory per line in `~/.config/quickshell-launcher/search-roots`. Without that file the launcher reads `~/.config/wofi/search-roots`, if it exists.

## Commands

| `bin/quickshell-launcher …` | Effect |
| --- | --- |
| `toggle [monitor]` | Opens the launcher on this monitor, or closes it |
| `open [monitor]` | Opens the launcher, or moves it to this monitor |
| `close` | Closes the window; the launcher keeps running |
| `start` | Starts the launcher in the background without opening it |
| `stop` | Ends the launcher and its helper |
| `status` | Prints `running` or `stopped`, with exit status 0 or 1 |
| `refresh-data` | Downloads the currency rates and rebuilds the file index |
| `import-wofi` | Copies histories and caches of the Wofi launcher, once |

`toggle` and `open` start the launcher when it does not run.

## Privacy

Clipboard text is held only while the launcher is open, and it is never written to a log or a state file. The launcher goes online only to download currency rates; a web search opens in your browser.

## Known limits

- Wi-Fi control is not part of the launcher.
- A click outside the window does not close it.
- The launcher stays in memory while it is closed. `stop` ends it.
- A file whose name is not valid UTF-8 can be found but not opened.
- A quick action starts only once the window is hidden. If the window does not close within two seconds, the action is not run and a notification says so.
- If you open the launcher again right after choosing a screenshot or the color picker, it is on screen when that action starts.

To work on the launcher, see [DEVELOPMENT.md](DEVELOPMENT.md).

## License

Quickshell Launcher is [MIT licensed](LICENSE).

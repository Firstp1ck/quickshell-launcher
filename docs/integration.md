# Use the launcher in Hyprland

This guide puts the launcher on a key in Hyprland. It can run next to the launcher you use now: try it on a key of its own first, then give it Super + Space, and remove it again at any point.

The steps are for Hyprland 0.57 or newer with the Lua configuration, where `~/.config/hypr/hyprland.lua` is the entry point. Only this setup is tested. With a `hyprland.conf` you can bind `bin/quickshell-launcher toggle` to a key yourself. The launcher then opens on the monitor the compositor chooses, not on the one under the pointer.

The examples assume the checkout in `~/quickshell-launcher`. Use your own path where it differs. If you installed the AppImage, read [With the installed AppImage](#with-the-installed-appimage) first.

## Before you start

Check the programs and the checkout:

```bash
command -v qs python3 fzf fd qalc wl-copy
python3 -c 'from gi.repository import Gio'
~/quickshell-launcher/bin/quickshell-launcher status
```

The first command prints one path per program, the second prints nothing, and the last prints `stopped` and ends with status 1, because nothing runs yet. On Debian and Ubuntu `fd` is named `fdfind`, and the launcher accepts both. `qalc` and `wl-copy` are optional: without them the calculator and copying do not work. The [technical reference](../TECHNICAL.md#requirements-by-feature) says which feature needs which program.

## How the launcher behaves

- A click outside the window does not close it. Use Escape or the key combination.
- Shut down, restart and log out run after one press of Enter or one click. There is no question first.
- The launcher stays in memory while it is closed, so that it opens without a new start. `quickshell-launcher stop` frees the memory, and the next opening starts it again.
- It keeps its own histories and caches, listed under [Remove it](#remove-it).

## Bind a key

1. Add these lines to `~/.config/hypr/hyprland.lua`, after the lines that load your key bindings:

   ```lua
   local launcher_checkout = os.getenv("HOME") .. "/quickshell-launcher"
   local loaded, problem = pcall(dofile, launcher_checkout .. "/hypr/launcher.lua")
   if not loaded then
       hl.notification.create({ text = "Quickshell launcher: " .. tostring(problem), timeout = 15000 })
   end
   ```

   Without `pcall`, a missing checkout would stop the rest of your Hyprland configuration. With it, Hyprland shows the reason in a notification and applies everything else.

2. Save the file. Hyprland reloads its configuration by itself. If it does not, run `hyprctl reload`.
3. Check that the configuration has no errors and that the binding exists:

   ```bash
   hyprctl configerrors
   hyprctl binds | grep "Open app launcher and tools"
   ```

4. Press Super + Alt + Space.

The launcher opens on the monitor under the pointer, and the desktop behind it is dimmed. The first opening after you added the lines takes longer, because it starts the launcher. After the next login Hyprland has started it already.

[`hypr/launcher.lua`](../hypr/launcher.lua) sets up three things: the key binding, the dimming rule, and the start of the launcher at login. 70 seconds after login it also refreshes the currency rates and the file index. The login part does not run when the configuration is reloaded.

## Check the result

Try these with your own data:

- Type the name of an application and start it.
- Find a file, open it, and reopen the launcher. The file is at the top of the empty file search.
- Calculate something and convert a currency.
- Move the pointer to another monitor and open the launcher there.

Do not test the power actions unless you mean them.

If something fails, `qs log -p ~/quickshell-launcher/quickshell/launcher/shell.qml` prints the log of the running launcher.

## Use Super + Space

Hyprland runs every binding of a combination. If another launcher is on Super + Space, remove or comment out its binding first. Otherwise both open.

1. Set the combination in a line above the ones that load the launcher:

   ```lua
   QUICKSHELL_LAUNCHER = { keys = "SUPER + SPACE" }
   ```

2. Run `hyprctl reload` and repeat the check with `hyprctl configerrors`.
3. Press Super + Space. Only this launcher opens, and a second press closes it.

The checkout stays as committed, so an update of it does not meet a local change. The same table takes `repository`, the path of a checkout to run instead of the one `launcher.lua` lies in.

## With the installed AppImage

`--install` of the AppImage puts the command in `~/.local/bin/quickshell-launcher` and the Hyprland file below `~/.local/share/quickshell-launcher/app/`. There is no checkout, so the paths in this guide change as follows.

- Use `~/.local/bin/quickshell-launcher` wherever the guide writes `~/quickshell-launcher/bin/quickshell-launcher`.
- Skip the check of the programs under [Before you start](#before-you-start). The AppImage brings them.
- Load the launcher with these lines instead of the ones under [Bind a key](#bind-a-key):

  ```lua
  local launcher_data = os.getenv("XDG_DATA_HOME") or ""
  if launcher_data:sub(1, 1) ~= "/" then launcher_data = os.getenv("HOME") .. "/.local/share" end
  QUICKSHELL_LAUNCHER = { repository = os.getenv("HOME") .. "/.local" }
  local loaded, problem = pcall(dofile, launcher_data .. "/quickshell-launcher/app/usr/share/quickshell-launcher/hypr/launcher.lua")
  if not loaded then
      hl.notification.create({ text = "Quickshell launcher: " .. tostring(problem), timeout = 15000 })
  end
  ```

  `repository` has to be set here. It makes Hyprland call the installed command, which sets up the bundled programs. For Super + Space, add `keys = "SUPER + SPACE"` to the same table.
- The log of the running launcher is `qs log -p "$XDG_RUNTIME_DIR/quickshell-launcher-app-$WAYLAND_DISPLAY/quickshell/launcher/shell.qml"`. This needs a `qs` on your computer, because the installed command does not show the log.

The first two lines find the Hyprland file below `XDG_DATA_HOME`, where `--install` puts it when that variable holds an absolute path. The command is in `~/.local/bin` in both cases. To remove the launcher, follow [Remove it](#remove-it) and then run `~/.local/bin/quickshell-launcher --uninstall`.

## Remove it

1. Remove the lines you added to `~/.config/hypr/hyprland.lua`, the one with `QUICKSHELL_LAUNCHER` included. This removes the binding, the dimming rule and the start at login.
2. Restore the binding of your other launcher, if you disabled it.
3. Run `hyprctl reload`, then `hyprctl configerrors`.
4. Stop the running launcher. Removing the configuration does not end it.

   ```bash
   ~/quickshell-launcher/bin/quickshell-launcher stop
   ```

The launcher's data stays on disk, so a later trial continues where you stopped:

| Directory | Content |
| --- | --- |
| `~/.cache/quickshell-launcher/` | File index, currency rates, list of repositories |
| `~/.local/state/quickshell-launcher/` | Recently used menus and paths, record of the import |

With `XDG_CACHE_HOME` or `XDG_STATE_HOME` set, they are in those directories instead. To remove them, stop the launcher first and check the two paths. This deletes the histories the launcher collected.

```bash
rm -r ~/.cache/quickshell-launcher ~/.local/state/quickshell-launcher
```

If you created `~/.config/quickshell-launcher/search-roots` yourself, it stays until you remove it.

## Coming from the author's Wofi launcher

The launcher started as a replacement for a Wofi-based launcher from the author's dotfiles. At its first start it copies the histories and caches of that launcher once, if they exist in `~/.cache/wofi/` and `~/.local/state/wofi/`. It never writes them. A stock Wofi installation has no such files, so nothing is copied and the launcher starts with empty histories.

`quickshell-launcher import-wofi` prints what was copied. `skipped: missing` means that there was no such file. After the data directories above are removed, the next start imports again.

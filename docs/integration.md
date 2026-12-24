# Use the launcher in Hyprland

The launcher can run next to Wofi. Try it on a key of its own first, then give it Super + Space, and go back at any point. Nothing here is applied for you, and the launcher never writes the files of the Wofi launcher.

The steps assume the configuration in `~/.config/hypr` with `hyprland.lua` as its entry point. That directory links into `~/.dotfiles`, so a saved change is live and also shows up as a change in that repository.

## Before you start

Check the tools and the checkout:

```bash
command -v qs python3 fzf fd qalc wl-copy
python3 -c 'from gi.repository import Gio'
/mnt/SSD_NVME_4TB/GitHub/quickshell-launcher/bin/quickshell-launcher status
```

The first command prints one path per tool, the second prints nothing, and the last prints `stopped`. The [README](../README.md#requirements) says which feature needs which tool.

Hyprland runs the launcher from the checkout named as `repository` at the top of [`hypr/launcher.lua`](../hypr/launcher.lua). If yours is somewhere else, use its path in the lines below and add this line above them. The checkout has to stay there, on a commit that contains the launcher.

```lua
QUICKSHELL_LAUNCHER = { repository = "/path/to/quickshell-launcher" }
```

## Decisions to confirm

These four points were decided while the launcher was built. Check them before you switch.

1. The launcher keeps its own histories and caches. It copies those of the Wofi launcher once, at its first start. From then on, what you use in one launcher does not change the order in the other.
2. Shut down, restart and log out run after one press of Enter or one click, as in the Wofi launcher. There is no question first. The only pause is the three-second delay in `power_action.sh`.
3. A click outside the window does not close it, as in the Wofi launcher. Use Escape or the key combination.
4. The launcher stays in memory while it is closed, so that it can open without a new start. `quickshell-launcher stop` frees the memory, and the next opening starts it again.

## Try it on another key

1. Open `~/.config/hypr/hyprland.lua` and add these lines above `-- BEGIN firstpick.keybindings apply`. There the keybindings editor sees the new binding too.

   ```lua
   local loaded, problem = pcall(dofile, "/mnt/SSD_NVME_4TB/GitHub/quickshell-launcher/hypr/launcher.lua")
   if not loaded then
       hl.notification.create({ text = "Quickshell launcher: " .. tostring(problem), timeout = 15000 })
   end
   ```

   Without `pcall`, a missing checkout or a disk that is not mounted at login would stop the rest of your Hyprland configuration. With it, Hyprland shows the reason in a notification and applies everything else.

2. Save the file. Hyprland reloads its configuration by itself. If it does not, run `hyprctl reload`.
3. Check that the configuration has no errors and that the binding exists:

   ```bash
   hyprctl configerrors
   hyprctl binds | grep "Open app launcher and tools"
   ```

   The second command prints two lines, one for each launcher. The description is all it can show, because both bindings call a Lua function.
4. Press Super + Alt + Space.

The launcher opens on the monitor under the pointer, and the desktop behind it is dimmed. The first opening takes longer, because it starts the launcher and copies the data of the Wofi launcher. Super + Space still opens Wofi.

The snippet also starts the launcher at login and refreshes the currency rates and the file index 70 seconds later. This part runs only at login, not when the configuration is reloaded.

## Check the result

Print what was copied from the Wofi launcher:

```bash
/mnt/SSD_NVME_4TB/GitHub/quickshell-launcher/bin/quickshell-launcher import-wofi
```

It answers `Already imported; nothing changed.` and one line per file. `copied` is the normal result. `skipped: missing` means that the Wofi launcher had no such file.

Then try these with your own data:

- Type the name of an application and start it.
- Find a file, open it, and reopen the launcher. The file is at the top of the empty file search.
- Copy an older clipboard entry and paste it.
- Calculate something and convert a currency.
- Move the pointer to another monitor and open the launcher there.
- Take a screenshot from the quick actions. The launcher must not be in it.

Do not test the power actions unless you mean them.

If something fails, `qs log -p <checkout>/quickshell/launcher/shell.qml` prints the log of the running launcher.

## Switch Super + Space

Hyprland runs every binding of a combination, so disable the one of Wofi first. Otherwise both launchers open.

1. In `~/.config/hypr/sources_lua/keybindings.lua`, comment out the `bind_exec(mainMod, "SPACE", …)` call that starts with `pkill wofi`. It spans several lines.
2. In `~/.config/hypr/hyprland.lua`, set the combination in a line above the ones that load the launcher. If you already set `repository` there, add `keys` to that table.

   ```lua
   QUICKSHELL_LAUNCHER = { keys = "SUPER + SPACE" }
   ```

3. Run `hyprctl reload` and repeat the check with `hyprctl configerrors`.
4. Press Super + Space. Only the new launcher opens, and a second press closes it.

The checkout stays as committed, so an update of it does not meet a local change.

Three other parts still belong to Wofi, and you can leave them:

- The launcher icon in Waybar opens `wofi_launcher.py`.
- `stage4a_wofi_refresh` in `autostart.lua` refreshes the data of the Wofi launcher at login. While both refreshes are on, the home directory is indexed twice. Keep it as long as you may go back, because it keeps the fallback current.
- The `wofi-dim-around` rule in `windows_and_workspaces.lua` applies only to Wofi.

## Go back

Undo the steps in this order. After step 3, Wofi is back on Super + Space.

1. Remove the lines you added to `~/.config/hypr/hyprland.lua`, the one with `QUICKSHELL_LAUNCHER` included. This removes the binding, the dimming rule and the start at login.
2. Restore the binding in `~/.config/hypr/sources_lua/keybindings.lua`, if you disabled it.
3. Run `hyprctl reload`, then `hyprctl configerrors`.
4. Stop the running launcher. Removing the configuration does not end it.

   ```bash
   /mnt/SSD_NVME_4TB/GitHub/quickshell-launcher/bin/quickshell-launcher stop
   ```

The launcher's data stays on disk, so a later trial continues where you stopped:

| Directory | Content |
| --- | --- |
| `~/.cache/quickshell-launcher/` | File index, currency rates, list of repositories |
| `~/.local/state/quickshell-launcher/` | Recently used menus and paths, record of the import |

With `XDG_CACHE_HOME` or `XDG_STATE_HOME` set, they are in those directories instead. To remove them, stop the launcher first and check the two paths. This deletes the histories the launcher collected since the import. The files of the Wofi launcher are in `~/.cache/wofi/` and `~/.local/state/wofi/` and are not touched.

```bash
rm -r ~/.cache/quickshell-launcher ~/.local/state/quickshell-launcher
```

After that, the next start imports from the Wofi launcher again. If you created `~/.config/quickshell-launcher/search-roots` yourself, it stays until you remove it.

## Known limits

- Wi-Fi control is not part of the launcher.
- A file whose name is not valid UTF-8 can be found but not opened.

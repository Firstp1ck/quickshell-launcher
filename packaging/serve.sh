# shellcheck shell=bash
# Read by start() in bin/quickshell-launcher when it runs from an AppImage. The caller holds the start lock and has
# seen that no instance answers. `root` is the program inside the AppImage, `served` the directory of the instance.
# shellcheck disable=SC2154

# The runtime deletes such a directory when this command ends, while the instance would go on running.
[[ $root != */appimage_extracted_*/* ]] ||
    fail "the launcher cannot keep running from an AppImage that is unpacked for one call. Run the AppImage with --appimage-extract-and-run --install, then use ~/.local/bin/quickshell-launcher"

marker=.quickshell-launcher
marker_text='# Managed by Quickshell Launcher'

# Tell whether a directory was made here. A symlink proves nothing about who made it.
ours() {
    [[ -d $1 && ! -L $1 && -f $1/$marker && ! -L $1/$marker && $(<"$1/$marker") == "$marker_text" ]]
}

if [[ -e $served || -L $served ]] && ! ours "$served"; then
    fail "this belongs to something else and is not touched: $served"
fi
# An instance that answers no calls still uses these files, and no second one could start beside it. It may also be one
# that was told to end a moment ago.
mark=QUICKSHELL_LAUNCHER_SERVED=$served
end_marked || fail "a launcher that does not answer cannot be ended"
# Left behind by starts that were interrupted. The start lock is held, so no other start uses them.
for left in "$served".??????; do
    if ours "$left"; then rm -rf -- "$left"; fi
done

# Built beside the target and moved, so no instance ever loads half a copy. The old one is moved away as a whole,
# because an interrupted removal could take its marker and leave the rest.
staged=$(mktemp -d -- "$served.XXXXXX") || fail "no directory could be made beside $served"
if ! { printf '%s\n' "$marker_text" >"$staged/$marker" && mkdir -p -- "$staged/new/quickshell" &&
    cp -- "$staged/$marker" "$staged/new/" && cp -R -- "$root/backend" "$staged/new/" &&
    cp -R -- "$root/quickshell/launcher" "$staged/new/quickshell/" &&
    { [[ ! -e $served ]] || mv -T -- "$served" "$staged/old"; } && mv -T -- "$staged/new" "$served"; }; then
    rm -rf -- "$staged"
    fail "the files of the launcher could not be copied to $served"
fi
rm -rf -- "$staged"

# Print the value of a key in a settings file.
setting() {
    local line
    [[ -r $1 ]] || return 0
    while IFS= read -r line || [[ -n $line ]]; do
        if [[ $line =~ ^[[:space:]]*"$2"[[:space:]]*=[[:space:]]*(.*[^[:space:]]) ]]; then
            line=${BASH_REMATCH[1]#\"}
            printf '%s' "${line%\"}"
            return
        fi
    done <"$1"
}

# Qt asks a plugin of the desktop for the icon theme. The AppImage has none of them, because they belong to the Qt of
# the computer, so the settings those plugins read are looked up here. Only the one of KDE is part of Qt itself.
if [[ -z ${QS_ICON_THEME:-} && ${QT_QPA_PLATFORMTHEME:-} != kde ]]; then
    settings=${XDG_CONFIG_HOME:-$HOME/.config}
    theme=""
    case ${QT_QPA_PLATFORMTHEME:-} in
        qt5ct | qt6ct) theme=$(setting "$settings/$QT_QPA_PLATFORMTHEME/$QT_QPA_PLATFORMTHEME.conf" icon_theme) ;;
    esac
    for file in gtk-3.0 gtk-4.0; do
        [[ -n $theme ]] || theme=$(setting "$settings/$file/settings.ini" gtk-icon-theme-name)
    done
    [[ -n $theme ]] || theme=$(setting "$settings/qt6ct/qt6ct.conf" icon_theme)
    if [[ -n $theme ]]; then export QS_ICON_THEME=$theme; fi
fi

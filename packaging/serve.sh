# shellcheck shell=bash
# Read by start() in bin/quickshell-launcher when it runs from an AppImage. The caller holds the start lock and has
# seen that no instance answers. `root` is the program inside the AppImage, `served` the directory of the instance.
# shellcheck disable=SC2154

# The runtime deletes such a directory when this command ends, while the instance would go on running.
[[ $root != */appimage_extracted_*/* ]] ||
    fail "the launcher cannot keep running from an AppImage that is unpacked for one call. Run the AppImage with --appimage-extract-and-run --install, then use ~/.local/bin/quickshell-launcher"

# Built beside the target and moved, so no instance ever loads half a copy.
rm -rf -- "$served.new"
if ! { mkdir -p -- "$served.new/quickshell" && cp -R -- "$root/backend" "$served.new/" &&
    cp -R -- "$root/quickshell/launcher" "$served.new/quickshell/" && rm -rf -- "$served" &&
    mv -T -- "$served.new" "$served"; }; then
    fail "the files of the launcher could not be copied to $served"
fi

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

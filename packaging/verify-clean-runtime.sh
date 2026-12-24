#!/usr/bin/env bash
# Checks the AppImage in an otherwise unmodified Ubuntu 24.04 container. With /dev/fuse there, also as a mounted one.
# Limits: 10 minutes for the packages, 10 for the smoke test.
set -euo pipefail
image=$(realpath "${1:?Pass the AppImage path}")
packaging=$(cd -- "$(dirname -- "$0")" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf "${scratch:?}"' EXIT
export DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
timeout 300 apt-get update -qq
install_packages() {
    timeout 300 apt-get install -y -qq --no-install-recommends "$@" > "$scratch/apt.log" 2>&1 ||
        { tail -20 "$scratch/apt.log" >&2; echo "These packages could not be installed: $*" >&2; exit 1; }
}
# What the README asks for.
install_packages libgl1 libegl1 libopengl0 libdrm2 libgbm1 libwayland-client0 ca-certificates

cd "$scratch"
"$image" --appimage-extract > /dev/null
usr="$scratch/squashfs-root/usr"
# Before anything else is installed, whose libraries could stand in for a forgotten one.
missing=$(find "$usr" -type f \( -name '*.so*' -o -path '*/usr/bin/*' \) -exec sh -c '
    for elf; do ldd "$elf" 2>&1 | grep "not found" | sed "s|^|$elf: |"; done; true' sh {} +)
[[ -z $missing ]] || { printf 'Libraries that are neither bundled nor on this computer:\n%s\n' "$missing" >&2; exit 1; }

# The compositor and wtype stand for the desktop and the keyboard.
install_packages sway wtype fuse3
for program in python3 qs quickshell fzf fd fdfind qalc wl-copy; do
    if command -v "$program"; then
        echo "Expected a clean container without $program" >&2
        exit 1
    fi
done
if compgen -G '/usr/lib/x86_64-linux-gnu/libQt6*' || [[ -d /usr/lib/x86_64-linux-gnu/girepository-1.0 ]]; then
    echo 'Expected a clean container without Qt 6 and typelibs' >&2
    exit 1
fi

options=()
if [[ -e /dev/fuse ]]; then options=(--fuse); else echo 'No /dev/fuse: the mounted AppImage is not tested'; fi
PYTHONHOME="$usr" PYTHONDONTWRITEBYTECODE=1 timeout 600 "$usr/bin/python3" "$packaging/smoke.py" "$image" "${options[@]}"

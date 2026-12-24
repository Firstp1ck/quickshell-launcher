#!/usr/bin/env bash
# Builds the AppImage. Run inside ubuntu:24.04 as root with the output directory as argument.
# Work and downloads go to work/ and cache/ beside it; keeping those makes a second build faster.
set -euo pipefail
repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
output=${1:?Pass an output directory}
mkdir -p "$output" "$output/../work" "$output/../cache"
output=$(realpath "$output")
work=$(realpath "$output/../work")
cache=$(realpath "$output/../cache")
export DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1
build_jobs=${BUILD_JOBS:-4}
[[ $build_jobs =~ ^[1-4]$ ]] || { echo 'BUILD_JOBS must be between 1 and 4' >&2; exit 1; }
step() { printf '\n== %s (%s s)\n' "$1" "$SECONDS"; }

# The versions of what does not come from Ubuntu, with checksums or commits. The programs of Qt are an exception: the
# downloader is pinned, but it takes their checksums from the servers of Qt during the build. collect-notices.py fetches
# the matching sources.
# The interface needs 6.9 or newer, and this is the version it is tested with.
qt_version=6.12.1
qs_commit=4f508be500dea6e5732cc3d50382a0048b17e7b1 # v0.3.2
qalc_version=5.13.2
qalc_sum=81af6c54018d5cbc9ce4df5a82c3ffb7b195193d72dcabb904f522b69936f3e6
# The search needs 0.68.0 or newer, and Ubuntu 24.04 has 0.44.
fzf_version=0.75.0
fzf_sum=0d6640f83582d991cf429754baad64b07e3a4e439a6019670f4b91da1314141c
fd_version=10.5.2
fd_sum=985e24041e9ef6e9a38e9e088743405dde23d7220aa96740f091862167d9ff28
# Both are rolling releases. A new upload fails the check here; take its checksum and, in collect-notices.py, its commit
# and the libraries that are linked into the runtime.
linuxdeploy_sum=36afdc02a991409fc418c110ecc23b1d0e89b792b437551d64a165c585efb0a1
runtime_sum=617aa77314d57c8b8e4fae9c3f0b35af7b30d5529cb69e98f64f92510ed98a46

# fetch <address> <file> <sha256>: download unless the file is there, and check it in both cases.
fetch() {
    if [[ ! -f $2 ]]; then
        curl --fail --location --silent --show-error --retry 3 --max-time 300 "$1" -o "$2.part"
        mv "$2.part" "$2"
    fi
    printf '%s  %s\n' "$3" "$2" | sha256sum --check
}

step 'Ubuntu packages'
sed -i 's/Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/ubuntu.sources
apt-get update -qq
apt-get install -y -qq --no-install-recommends build-essential dpkg-dev cmake ninja-build pkg-config git curl ca-certificates \
    python3 python3-venv python3-gi gir1.2-glib-2.0 patchelf file desktop-file-utils squashfs-tools \
    libwayland-dev wayland-protocols libgl1-mesa-dev libegl1-mesa-dev libxkbcommon-dev libcli11-dev libdrm-dev \
    libfontconfig1-dev libdbus-1-3 libjemalloc-dev libgmp-dev libmpfr-dev libxml2-dev libicu-dev \
    wl-clipboard bash coreutils util-linux procps jq > "$work/apt.log"

step "Qt $qt_version"
qt="$cache/Qt/$qt_version/gcc_64"
if [[ ! -f $qt/bin/qmake ]]; then
    python3 -m venv "$work/venv"
    "$work/venv/bin/pip" install --quiet --require-hashes -r "$repo/packaging/requirements.txt"
    "$work/venv/bin/aqt" install-qt linux desktop "$qt_version" linux_gcc_64 -O "$cache/Qt" -m qtshadertools
fi

step 'fzf, fd and qalc'
tools="$work/tools"
rm -rf "${tools:?}"
mkdir -p "$tools"
fzf_archive="$cache/fzf-$fzf_version-linux_amd64.tar.gz"
fetch "https://github.com/junegunn/fzf/releases/download/v$fzf_version/$(basename "$fzf_archive")" "$fzf_archive" "$fzf_sum"
tar -xzf "$fzf_archive" -C "$tools" --no-same-owner fzf
fd_name=fd-v$fd_version-x86_64-unknown-linux-gnu
fetch "https://github.com/sharkdp/fd/releases/download/v$fd_version/$fd_name.tar.gz" "$cache/$fd_name.tar.gz" "$fd_sum"
tar -xzf "$cache/$fd_name.tar.gz" -C "$tools" --no-same-owner --strip-components=1 "$fd_name/fd"
qalc_archive="$cache/libqalculate-$qalc_version.tar.gz"
fetch "https://github.com/Qalculate/libqalculate/releases/download/v$qalc_version/$(basename "$qalc_archive")" \
    "$qalc_archive" "$qalc_sum"
qalc="$work/libqalculate-$qalc_version"
if [[ ! -x $qalc/src/qalc ]]; then
    rm -rf "${qalc:?}"
    tar -xzf "$qalc_archive" -C "$work" --no-same-owner
    # The definitions of units and functions become part of the program, because their place is fixed at build time.
    # It loads no exchange rates and starts no other program; the launcher asks for neither.
    (cd "$qalc" && { ./configure --quiet --disable-shared --enable-static --enable-compiled-definitions --disable-nls \
        --without-libcurl --without-gnuplot-call --without-readline && make --quiet --jobs="$build_jobs"; } \
        > "$work/qalc.log" 2>&1) || { tail -40 "$work/qalc.log" >&2; exit 1; }
fi
cp "$qalc/src/qalc" "$tools/qalc"
strip "$tools/qalc"
chmod 755 "$tools"/*

if [[ ${RUN_TESTS:-0} == 1 ]]; then
    step 'Python tests with the bundled programs'
    # Some tests make directories in the repository, which is mounted read-only. The copy may not lie below a directory
    # named tmp, which the repository search skips. Root may read and write everything, so another user runs the tests.
    copy=/srv/launcher-tests
    rm -rf "${copy:?}"
    mkdir -p "$copy" "$work/tests"
    tar -C "$repo" --exclude=./.git --exclude=./dist --exclude=./work --exclude=./cache --exclude=./build -cf - . | tar -C "$copy" --no-same-owner -xf -
    chown -R nobody:nogroup "$copy"
    rm -f "$work"/tests/*.log
    failed=0
    # One process per module, each with an own limit, because the modules together take minutes.
    (cd "$copy" && printf '%s\n' tests/test_*.py | WORK="$work" PATH="$tools:$PATH" HOME=/tmp xargs -P "$build_jobs" -I{} bash -c '
        log=$WORK/tests/$(basename "$1" .py).log
        setpriv --reuid=nobody --regid=nogroup --clear-groups timeout 600 \
            python3 -B -m unittest "tests.$(basename "$1" .py)" > "$log" 2>&1 || { echo "failed: $1"; exit 1; }' _ {}) || failed=1
    if ((failed)); then
        for log in "$work"/tests/*.log; do [[ $(tail -n1 "$log") == OK* ]] || cat "$log" >&2; done
        echo 'The Python tests failed' >&2
        exit 1
    fi
    awk '/^Ran /{ran += $2} /skipped=/{split($0, part, "skipped="); skipped += part[2]} END {print ran " tests passed, " skipped + 0 " of them skipped"}' \
        "$work"/tests/*.log
fi

step 'Quickshell'
export PATH="$qt/bin:$PATH" LD_LIBRARY_PATH="$qt/lib"
if [[ ! -d $work/quickshell/.git ]]; then
    git clone --quiet --filter=blob:none https://github.com/quickshell-mirror/quickshell.git "$work/quickshell"
fi
git -C "$work/quickshell" checkout --quiet --detach "$qs_commit"
flags=()
for feature in CRASH_HANDLER X11 I3 HYPRLAND SCREENCOPY BLUETOOTH NETWORK WAYLAND_SESSION_LOCK \
    WAYLAND_TOPLEVEL_MANAGEMENT SERVICE_STATUS_NOTIFIER SERVICE_PIPEWIRE SERVICE_MPRIS SERVICE_PAM SERVICE_POLKIT \
    SERVICE_GREETD SERVICE_UPOWER SERVICE_NOTIFICATIONS; do
    flags+=("-D$feature=OFF")
done
# Ubuntu's description of the Wayland protocol is older than the one Qt was built with, and Qt's headers do not compile
# with it. Qt brings its own. The programs still work with Ubuntu's libwayland-client, which has all they call.
headers="$work/wayland-headers"
mkdir -p "$headers"
ln -sf "$qt/include/QtWaylandClient/$qt_version/QtWaylandClient/private/wayland-wayland-client-protocol.h" \
    "$headers/wayland-client-protocol.h"
# This one includes the other from the directory in which it is found itself.
ln -sf /usr/include/wayland-client.h "$headers/"
cmake -S "$work/quickshell" -B "$work/qs-build-$qt_version" -GNinja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_PREFIX_PATH="$qt" -DCMAKE_INSTALL_PREFIX=/usr -DDISTRIBUTOR=QuickshellLauncher \
    -DINSTALL_QML_PREFIX=lib/qt6/qml -DCMAKE_CXX_FLAGS="-I$headers" "${flags[@]}" > "$work/cmake.log" 2>&1 || { tail -40 "$work/cmake.log" >&2; exit 1; }
cmake --build "$work/qs-build-$qt_version" --parallel "$build_jobs" > "$work/ninja.log" 2>&1 || { tail -60 "$work/ninja.log" >&2; exit 1; }

step 'Application directory'
app="$work/Quickshell_Launcher.AppDir"
share="$app/usr/share/quickshell-launcher"
rm -rf "${app:?}"
mkdir -p "$app"/usr/{bin,qml,plugins/platforms,etc/fonts,share/fonts,share/licenses/quickshell-launcher} \
    "$app"/usr/lib/{girepository-1.0,gio-modules,python3/dist-packages} "$share/quickshell" "$share/hypr"
install -m755 "$work/qs-build-$qt_version/src/quickshell" "$app/usr/bin/qs"
strip "$app/usr/bin/qs"
install -m755 "$tools"/{fzf,fd,qalc} /usr/bin/wl-copy /usr/lib/x86_64-linux-gnu/glib-2.0/gio-launch-desktop "$app/usr/bin/"
printf '[Paths]\nPrefix=..\nLibraries=lib\nPlugins=plugins\nQmlImports=qml\n' > "$app/usr/bin/qt.conf"
# An empty directory does not survive in every archive tool, and GIO needs this one to exist.
touch "$app/usr/lib/gio-modules/.keep"

cp -L /usr/bin/python3.12 "$app/usr/bin/python3.12"
ln -s python3.12 "$app/usr/bin/python3"
cp -a /usr/lib/python3.12 "$app/usr/lib/"
python="$app/usr/lib/python3.12"
rm -rf "${python:?}"/{test,idlelib,ensurepip,lib2to3,pydoc_data,tkinter,turtledemo,sitecustomize.py} "${python:?}"/config-3.12-*
# The modules of terminals and databases that the launcher does not use, with their libraries.
rm -f "${python:?}"/lib-dynload/{readline,_curses,_curses_panel,_dbm,_gdbm,nis}.*.so
cp -a /usr/lib/python3/dist-packages/gi "$app/usr/lib/python3/dist-packages/"
# Drawing with cairo is not used and would add its libraries.
rm -f "${app:?}"/usr/lib/python3/dist-packages/gi/_gi_cairo*
for library in GLib GLibUnix GObject GModule Gio GioUnix; do
    typelib=/usr/lib/x86_64-linux-gnu/girepository-1.0/$library-2.0.typelib
    if [[ -f $typelib ]]; then cp "$typelib" "$app/usr/lib/girepository-1.0/"; fi
done

# linuxdeploy adds the Qt libraries that these modules and plugins need.
cp -a "$qt"/qml/{QML,QtCore,QtQml,QtQuick,builtins.qmltypes,jsroot.qmltypes} "$app/usr/qml/"
rm -rf "${app:?}"/usr/qml/QtQuick/{Dialogs,LocalStorage,Particles,VectorImage,tooling} \
    "${app:?}"/usr/qml/QtQuick/Controls/{FluentWinUI3,Fusion,Imagine,Material,Native,Universal,designer}
cp -a "$qt"/plugins/{iconengines,imageformats,platforminputcontexts} \
    "$qt"/plugins/wayland-{decoration-client,graphics-integration-client,shell-integration} "$app/usr/plugins/"
cp -a "$qt"/plugins/platforms/libqwayland.so "$app/usr/plugins/platforms/"
find "$app/usr/qml" "$app/usr/plugins" -type f \( -name '*.o' -o -name '*.a' -o -name '*.prl' -o -name '*.cmake' \) -delete
# linuxdeploy leaves these to the computer, where some of them can be missing. The others that it leaves out have to come
# from there, because the graphics drivers use them too: Mesa on Arch does not load with Ubuntu's older libwayland-client.
# Nothing links to libgio, because PyGObject loads it by name.
for library in fontconfig freetype gmp gpg-error com_err gio-2.0; do
    original=$(ldconfig -p | awk -v name="lib$library.so." 'index($1, name) == 1 && !found {found = $NF} END {print found}')
    [[ -f $original ]] || { echo "lib$library was not found" >&2; exit 1; }
    cp -L "$original" "$app/usr/lib/$(basename "$original")"
done

cp -R "$repo/bin" "$repo/backend" "$share/"
cp -R "$repo/quickshell/launcher" "$share/quickshell/"
cp "$repo/hypr/launcher.lua" "$share/hypr/"
cp "$repo/packaging/serve.sh" "$repo/packaging/install.py" "$share/"
find "$app/usr" -depth -type d -name __pycache__ -exec rm -rf -- {} \;
# Nothing can write these files later, and without them every start would compile the whole library again.
PYTHONDONTWRITEBYTECODE='' python3 -m compileall -q --invalidation-mode unchecked-hash "$python" \
    "$app/usr/lib/python3/dist-packages" "$share/backend"
cp "$repo/packaging/fonts.conf" "$app/usr/etc/fonts/fonts.conf"
cp "$repo/packaging/quickshell-launcher.desktop" "$repo/packaging/quickshell-launcher.svg" "$app/"
fonts=https://raw.githubusercontent.com/ryanoasis/nerd-fonts/v3.3.0/patched-fonts/JetBrainsMono/Ligatures
fetch "$fonts/Regular/JetBrainsMonoNerdFont-Regular.ttf" "$cache/JetBrainsMonoNerdFont-Regular.ttf" \
    c8af9dfd91f01293a7e0fa6f3481c2827042c853d2d5a71dbf5f012fdee6925f
fetch "$fonts/Bold/JetBrainsMonoNerdFont-Bold.ttf" "$cache/JetBrainsMonoNerdFont-Bold.ttf" \
    546d7f5e93b51397a84d019a56cf557b6b9631e94d29bda92815a5d65170b8da
cp "$cache"/JetBrainsMonoNerdFont-{Regular,Bold}.ttf "$app/usr/share/fonts/"

if [[ ${RUN_TESTS:-0} == 1 ]]; then
    step 'Interface tests with the bundled Qt and font'
    (cd "$repo" && FONTCONFIG_FILE="$app/usr/etc/fonts/fonts.conf" QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software \
        timeout 600 "$qt/bin/qmltestrunner" -input tests/qml) > "$work/qml-tests.log" 2>&1 ||
        { grep -E -A6 '^(FAIL|Totals)|rror' "$work/qml-tests.log" >&2; echo 'The interface tests failed' >&2; exit 1; }
    grep '^Totals' "$work/qml-tests.log" | awk '{passed += $2; failed += $4; skipped += $6} END {print passed " passed, " failed " failed, " skipped " skipped"}'
fi

step 'Libraries'
linuxdeploy="$cache/linuxdeploy-${linuxdeploy_sum::12}.AppImage"
runtime="$cache/runtime-${runtime_sum::12}"
fetch https://github.com/linuxdeploy/linuxdeploy/releases/download/continuous/linuxdeploy-x86_64.AppImage \
    "$linuxdeploy" "$linuxdeploy_sum"
fetch https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64 "$runtime" "$runtime_sum"
# Keep the embedded runtime matched to the source revision in collect-notices.py.
export LDAI_RUNTIME_FILE="$runtime"
chmod +x "$linuxdeploy"
cd "$work"
rm -rf "${work:?}/squashfs-root"
"$linuxdeploy" --appimage-extract > /dev/null
# Deploy every ELF plugin and Python extension too, because nothing links to them.
arguments=()
while IFS= read -r -d '' elf; do
    info=$(file -b "$elf")
    if [[ $info == ELF* && $info != *relocatable* ]]; then arguments+=(--deploy-deps-only "$elf"); fi
done < <(find "$app/usr/lib" "$app/usr/qml" "$app/usr/plugins" -type f -print0)
for program in qs python3.12 qalc wl-copy; do arguments+=(--executable "$app/usr/bin/$program"); done
"$work/squashfs-root/AppRun" --appdir "$app" "${arguments[@]}" --desktop-file "$app/quickshell-launcher.desktop" \
    --icon-file "$app/quickshell-launcher.svg" --custom-apprun "$repo/packaging/AppRun" > "$work/deploy.log" 2>&1 ||
    { tail -40 "$work/deploy.log" >&2; exit 1; }
[[ -z $(find "$app/usr" -name 'libwayland-client.so*') ]] || { echo 'libwayland-client has to come from the host' >&2; exit 1; }
# Libraries are found by the relative path in each file, not by LD_LIBRARY_PATH, which every program that is started
# from here would inherit. So each file has to name the directory. The skipped programs need no bundled library.
while IFS= read -r -d '' elf; do
    [[ $(file -b "$elf") == ELF*'dynamically linked'* ]] || continue
    case $elf in */usr/bin/fd | */usr/bin/fzf | */usr/bin/gio-launch-desktop) continue ;; esac
    folder=$(realpath --relative-to="$(dirname "$elf")" "$app/usr/lib")
    patchelf --set-rpath "\$ORIGIN/$folder" "$elf"
done < <(find "$app/usr" -type f \( -name '*.so*' -o -path '*/usr/bin/*' \) -print0)

step 'Notices and sources'
python3 "$repo/packaging/collect-notices.py" "$app" "$output" "$work" "$cache" "$qt"

step 'AppImage'
version=$(PYTHONPATH="$repo" python3 -c 'from backend.version import __version__; print(__version__)')
image="$output/Quickshell_Launcher-$version-x86_64.AppImage"
rm -f "${image:?}"
# Not through linuxdeploy, which would look at every library again and replace the paths set above.
plugin=$(find "$work/squashfs-root" -type f -name 'linuxdeploy-plugin-appimage' -path '*/usr/bin/*' | head -n1)
OUTPUT="$image" LDAI_OUTPUT="$image" ARCH=x86_64 "${plugin:?linuxdeploy has no AppImage plugin}" --appdir "$app" \
    > "$work/appimage.log" 2>&1 || { tail -40 "$work/appimage.log" >&2; exit 1; }
(cd "$output"
    sha256sum "$(basename "$image")" > "$(basename "$image").sha256"
    sha256sum Quickshell_Launcher-corresponding-sources.tar > Quickshell_Launcher-corresponding-sources.tar.sha256)
unset LD_LIBRARY_PATH
reported=$("$image" --appimage-extract-and-run --version)
[[ $reported == *"$version"* ]] || { echo "The AppImage reports version $reported, not $version" >&2; exit 1; }
step 'Done'
ls -l "$output"

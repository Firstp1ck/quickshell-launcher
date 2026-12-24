# Third-party notices

Quickshell Launcher's own code is MIT licensed. The icon was drawn for this project
and has the same license.

## In the AppImage

The AppImage also contains software by others, under their own licenses:

- Quickshell, LGPL-3.0
- Qt with its plugins and QML modules, LGPL-3.0. The license texts of Qt and of the
  code inside it come from the matching Qt source release.
- qalc and libqalculate, GPL-2.0-or-later. They are linked with GMP, MPFR, ICU and
  libxml2.
- wl-copy from wl-clipboard, GPL-3.0-or-later
- fzf, MIT, with the Go modules it is built from and the standard library of Go
- fd, MIT or Apache-2.0, with the Rust crates it is built from
- Python with PyGObject and GLib
- JetBrainsMono Nerd Font in Regular and Bold, SIL Open Font License 1.1
- system libraries from Ubuntu
- the AppImage runtime, MIT, with the libraries that are linked into it. They are listed
  [below](#the-appimage-runtime).

qalc, wl-copy, fzf and fd are separate programs. The launcher starts them and reads
their output.

The build saves the notices in `usr/share/licenses/quickshell-launcher` inside the
AppImage, with the versions of the Ubuntu packages.

The notices and sources of fd cover every crate in its `Cargo.lock`, also those for other
systems. Six of them have no license file and name their license only in their metadata:
`block2`, `dispatch2`, `objc2` and `objc2-encode` for Apple systems, and the two
`winapi-*-pc-windows-gnu` crates for Windows. `fd-crates/without-license-file.txt` lists
them. They are not compiled into the Linux program in the AppImage.

The accompanying `Quickshell_Launcher-corresponding-sources.tar` contains the matching
sources: the Ubuntu source packages, the Qt source release, the Quickshell checkout,
the libqalculate release, fzf and fd with their dependencies, the AppImage runtime with
its libraries, and the packaging recipe of this project. Publish this file together with the AppImage. Review the generated
notices before a public release, and again after adding a dependency.

`--appimage-extract` unpacks the AppImage. Its Qt libraries are shared libraries and may
be replaced there. Quickshell uses private interfaces of Qt, so rebuild it with the same
version of Qt.

linuxdeploy, which collects the libraries, has its source in the same file.

## The AppImage runtime

The runtime is the small program at the start of the AppImage that mounts the rest. It is
a static program, so these parts are linked into it:

| Part | Version | License | Named by |
| --- | --- | --- | --- |
| type2-runtime | commit `fedfad5` | MIT | the build of this project |
| libfuse, with a patch by type2-runtime | 3.15.0 | LGPL-2.1 | the recipe, with a checksum |
| squashfuse | 0.5.2 | BSD-2-Clause | the recipe, with a checksum |
| zstd | 1.5.6, Alpine package r2 | BSD-3-Clause or GPL-2.0-or-later | Alpine 3.21 |
| zlib | 1.3.2, Alpine package r1 | Zlib | Alpine 3.21 |
| mimalloc | 2.1.7, Alpine package r0 | MIT | Alpine 3.21 |
| musl | 1.2.5, Alpine package r11 | MIT | Alpine 3.21 |
| start files of GCC | 14.2.0, Alpine package r4 | GPL-3.0-or-later with the GCC Runtime Library Exception | Alpine 3.21 |

The recipe takes the last five from Alpine 3.21 without naming a version. The versions
here are those that Alpine's package repository had on 2026-10-19, when the runtime was
published. As a check, the runtime was built again with these packages. All functions
outside zstd had the same size as in the published file. The file as a whole was not
identical, because Alpine optimizes zstd with measurements that differ in every build.

The sources archive has the recipe and the patch in `type2-runtime/`, and in
`type2-runtime-libraries/` the source release of every library with Alpine's build
instructions and patches in `aports/`. The license texts are in `AppImage-runtime/` among
the notices. To change a library and link the runtime again:

1. In an Alpine 3.21 system, build the packages in `aports/` with `abuild` and install
   them, then install the other packages named in `type2-runtime/scripts/docker/Dockerfile`.
2. In `type2-runtime/`, run `scripts/common/install-dependencies.sh` for libfuse and
   squashfuse, then `scripts/build-runtime.sh`. The result is in `out/`.
3. The AppImage is the runtime followed by a SquashFS image, which starts at the offset that
   `--appimage-offset` prints. Put the new runtime in front of that image.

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
- the AppImage runtime

qalc, wl-copy, fzf and fd are separate programs. The launcher starts them and reads
their output.

The build saves the notices in `usr/share/licenses/quickshell-launcher` inside the
AppImage, with the versions of the Ubuntu packages. Some Rust crates publish their
license only by name. `fd-crates/without-license-file.txt` lists them.

The accompanying `Quickshell_Launcher-corresponding-sources.tar` contains the matching
sources: the Ubuntu source packages, the Qt source release, the Quickshell checkout,
the libqalculate release, fzf and fd with their dependencies, and the packaging recipe
of this project. Publish this file together with the AppImage. Review the generated
notices before a public release, and again after adding a dependency.

`--appimage-extract` unpacks the AppImage. Its Qt libraries are shared libraries and may
be replaced there. Quickshell uses private interfaces of Qt, so rebuild it with the same
version of Qt.

The build tools have their sources in the same file.

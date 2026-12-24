"""Save the notices of everything bundled in the AppImage, and the matching sources beside it."""

import base64
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile

app, output, work, cache, qt_root = map(Path, sys.argv[1:])
REPO = Path(__file__).resolve().parents[1]
QT_VERSION = "6.12.1"
QT_SUM = "cedb7a6dd4aec5d1c9d03df46028a523c9a274869528a6f3041667f47d14966f"
FONT = "https://raw.githubusercontent.com/ryanoasis/nerd-fonts/v3.3.0/patched-fonts/JetBrainsMono/Ligatures/Regular/OFL.txt"
FONT_SUM = "30f0c136e3c88e422d0791acd97238870f9054a9729bc34cf2ff0d4ed8cac4ad"
# The standard library of the Go that built the fzf release.
GO = "https://raw.githubusercontent.com/golang/go/go1.27.3/LICENSE"
GO_SUM = "911f8f5782931320f5b8d1160a76365b83aea6447ee6c04fa6d5591467db9dad"
# The commits of the pinned releases in build-appimage.sh. The last two are the tools that make the AppImage.
CHECKOUTS = {
    "fzf": ("junegunn/fzf", "c7bf2b8eea25952dd257a466c0afa72faae206fb"),
    "fd": ("sharkdp/fd", "b2a287b3993768e0ec52f0852916917f23fb2a38"),
    "linuxdeploy": ("linuxdeploy/linuxdeploy", "07333c6e942c7d71782b66be924c5d867f9dfdfc"),
    "type2-runtime": ("AppImage/type2-runtime", "fedfad51acc2860b2916a1eef32ba4a500ff31ef"),
}
# Bundled programs that are no Ubuntu package.
OWN_BUILDS = {"qs", "qalc", "fzf", "fd"}
LICENSE_FILE = re.compile(r"(un)?licen[cs]e|copying|copyright|notice|authors", re.IGNORECASE)

sources = work / "corresponding-sources"
notices = app / "usr/share/licenses/quickshell-launcher"


def sha256_of(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def go_sum_of(path):
    """Return the hash that go.sum records for a module archive."""
    with zipfile.ZipFile(path) as archive:
        lines = "".join(f"{hashlib.sha256(archive.read(name)).hexdigest()}  {name}\n" for name in sorted(archive.namelist()))
    return "h1:" + base64.b64encode(hashlib.sha256(lines.encode()).digest()).decode()


def fetch(address, target, checksum, calculate=sha256_of):
    """Download a file unless the cache has it, and check it in both cases."""
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error", "--retry", "3", "--max-time", "1200",
                        address, "-o", str(part)], check=True)
        part.rename(target)
    found = calculate(target)
    if found != checksum:
        raise RuntimeError(f"Checksum mismatch: {address}: {found}")
    return target


def checkout(name):
    project, revision = CHECKOUTS[name]
    target = sources / name
    for command in (["clone", "--quiet", "--filter=blob:none", f"https://github.com/{project}.git", str(target)],
                    ["-C", str(target), "checkout", "--quiet", "--detach", revision],
                    ["-C", str(target), "submodule", "--quiet", "update", "--init", "--recursive"]):
        subprocess.run(["git", *command], check=True, timeout=600)
    (sources / f"{name}-revision.txt").write_text(revision + "\n")
    return target


def save_licenses(names, read, target):
    """Copy the license files out of an archive and say whether there was one."""
    found = [name for name in names if LICENSE_FILE.match(Path(name).name) and ".." not in Path(name).parts]
    for name in found:
        path = target / name.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(read(name))
    return bool(found)


def rust_crates(lock):
    """Fetch the crates of fd, which Cargo.lock names with their checksums."""
    without = []
    for crate in tomllib.loads(lock.read_text())["package"]:
        if "checksum" not in crate:
            continue  # fd itself
        name = f"{crate['name']}-{crate['version']}"
        archive = fetch(f"https://static.crates.io/crates/{crate['name']}/{name}.crate", cache / f"crates/{name}.crate",
                        crate["checksum"])
        shutil.copy(archive, sources / "fd-crates")
        with tarfile.open(archive) as tar:
            files = [info.name for info in tar if info.isfile()]
            if not save_licenses(files, lambda member: tar.extractfile(member).read(), notices / "fd-crates"):
                manifest = tomllib.loads(tar.extractfile(f"{name}/Cargo.toml").read().decode())["package"]
                without.append(f"{name}: {manifest['license']}, {manifest.get('repository', 'no repository named')}")
    # Their authors publish the license only by name; its text is among those of the other crates.
    (notices / "fd-crates/without-license-file.txt").write_text("\n".join(without) + "\n")


def go_modules(folder):
    """Fetch the modules of fzf, which go.sum names with their checksums."""
    sums = {(name, version): value for name, version, value in map(str.split, (folder / "go.sum").read_text().splitlines())}
    required = re.findall(r"^\s*(?:require )?([\w.-]+\.\w+/\S+) (v\S+)", (folder / "go.mod").read_text(), re.MULTILINE)
    if len(required) < 5:
        raise RuntimeError(f"go.mod of fzf was not understood: {required}")
    for name, version in required:
        archive = fetch(f"https://proxy.golang.org/{name}/@v/{version}.zip",
                        cache / "go" / f"{name.replace('/', '_')}@{version}.zip", sums[name, version], go_sum_of)
        shutil.copy(archive, sources / "fzf-modules")
        with zipfile.ZipFile(archive) as content:
            if not save_licenses(content.namelist(), content.read, notices / "fzf-modules"):
                raise RuntimeError(f"No license file in {name} {version}")


def package_of(pattern):
    """Return the installed package that has a file of this name; usrmerge adds lines about diversions."""
    found = subprocess.run(["dpkg-query", "-S", pattern], capture_output=True, text=True).stdout.splitlines()
    return next((line.split(": ", 1)[0].split(",")[0] for line in found if not line.startswith("diversion by ")), None)


def bundled_packages():
    """Return the Ubuntu packages of all bundled files, and of what was compiled into Quickshell and qalc."""
    qt_libraries = {path.name for path in qt_root.rglob("*.so*")}
    packages = {"python3.12-minimal", "libpython3.12-stdlib", "libpython3.12-minimal", "python3-gi", "gir1.2-glib-2.0",
                "libcli11-dev", "wayland-protocols"}
    for path in (app / "usr").rglob("*"):
        if not path.is_file() or path.is_symlink() or path.name in OWN_BUILDS:
            continue
        with path.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                continue
        package = package_of("*/" + path.name)
        if package:
            packages.add(package)
        elif path.name not in qt_libraries:
            raise RuntimeError(f"No source package identified for bundled ELF: {path}")
    return packages


def ubuntu_sources(packages):
    inventory = []
    for package in sorted(packages):
        name, version, source, source_version = subprocess.check_output(
            ["dpkg-query", "-W", "-f=${binary:Package}\t${Version}\t${source:Package}\t${source:Version}", package],
            text=True).split("\t")
        inventory.append({"package": name, "version": version, "source": source, "source_version": source_version})
        shutil.copy(Path("/usr/share/doc") / name.split(":")[0] / "copyright", notices / f"{name.split(':')[0]}-copyright")
    wanted = sorted({f"{each['source']}={each['source_version']}" for each in inventory})
    subprocess.run(["apt-get", "source", "-qq", "--download-only", *wanted], cwd=sources, check=True)
    (notices / "ubuntu-packages.json").write_text(json.dumps(inventory, indent=2) + "\n")


def qt_licenses(archive):
    """Copy the license texts out of Qt's source release, once per release because reading it takes minutes."""
    kept = cache / f"qt-licenses-{QT_VERSION}"
    if not kept.exists():
        part = kept.with_name(kept.name + ".part")
        shutil.rmtree(part, ignore_errors=True)
        with tarfile.open(archive, "r|xz") as tar:
            for info in tar:
                if info.isfile() and "/LICENSES/" in info.name:
                    target = part / Path(info.name).relative_to(f"qt-everywhere-src-{QT_VERSION}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(tar.extractfile(info).read())
        part.rename(kept)
    shutil.copytree(kept, notices / "Qt")


def main():
    shutil.rmtree(sources, ignore_errors=True)
    for name in ("fd-crates", "fzf-modules"):
        (sources / name).mkdir(parents=True)
        (notices / name).mkdir(parents=True)
    shutil.copy(REPO / "LICENSE", notices)
    shutil.copy(REPO / "packaging/THIRD_PARTY.md", notices)
    shutil.copytree(REPO / "packaging", sources / "packaging", ignore=shutil.ignore_patterns("__pycache__"))

    quickshell = work / "quickshell"
    for license_file in quickshell.glob("LICENSE*"):
        shutil.copy(license_file, notices / f"Quickshell-{license_file.name}")
    shutil.copytree(quickshell, sources / "quickshell", ignore=shutil.ignore_patterns(".git"))
    qalculate, = cache.glob("libqalculate-*.tar.gz")
    shutil.copy(qalculate, sources)
    with tarfile.open(qalculate) as tar:
        for name in ("COPYING", "AUTHORS"):
            text = tar.extractfile(f"{qalculate.name.removesuffix('.tar.gz')}/{name}").read()
            (notices / f"Qalculate-{name}").write_bytes(text)

    folders = {name: checkout(name) for name in CHECKOUTS}
    shutil.copy(folders["fzf"] / "LICENSE", notices / "fzf-LICENSE")
    for name in ("LICENSE-APACHE", "LICENSE-MIT"):
        shutil.copy(folders["fd"] / name, notices / f"fd-{name}")
    shutil.copy(folders["type2-runtime"] / "LICENSE", notices / "AppImage-runtime-LICENSE")
    rust_crates(folders["fd"] / "Cargo.lock")
    go_modules(folders["fzf"])
    shutil.copy(fetch(GO, cache / "go-LICENSE", GO_SUM), notices / "Go-LICENSE")
    shutil.copy(fetch(FONT, cache / "OFL.txt", FONT_SUM), notices / "JetBrainsMono-LICENSE")

    ubuntu_sources(bundled_packages())
    # Qt's complete source release includes the notices of third parties and all modules.
    folder = f"https://download.qt.io/archive/qt/{QT_VERSION.rpartition('.')[0]}/{QT_VERSION}/single"
    qt_archive = fetch(f"{folder}/qt-everywhere-src-{QT_VERSION}.tar.xz", cache / f"qt-everywhere-src-{QT_VERSION}.tar.xz", QT_SUM)
    qt_licenses(qt_archive)
    shutil.copytree(notices, sources / "notices")
    with tarfile.open(output / "Quickshell_Launcher-corresponding-sources.tar", "w") as tar:
        tar.add(sources, arcname="corresponding-sources",
                filter=lambda info: None if ".git" in Path(info.name).parts else info)
        tar.add(qt_archive, arcname=f"corresponding-sources/{qt_archive.name}")


if __name__ == "__main__":
    main()

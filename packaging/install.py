"""--install, --uninstall and --version of the AppImage: one unpacked copy and one command, for one user."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

PROGRAM = Path(__file__).resolve().parent
sys.path.insert(0, str(PROGRAM))

from backend.version import __version__  # noqa: E402

MARKER = "# Managed by Quickshell Launcher\n"
SHELL_MARKER = "#!/bin/sh\n" + MARKER
# This file in a directory says that the whole directory may be removed.
FOLDER_MARKER = ".quickshell-launcher"
CONTROL_SECONDS = 40  # Longer than the limits inside bin/quickshell-launcher together.


class InstallError(RuntimeError):
    pass


def data_folder():
    value = Path(os.environ.get("XDG_DATA_HOME", ""))
    return (value if value.is_absolute() else Path.home() / ".local/share") / "quickshell-launcher"


def command_path():
    return Path.home() / ".local/bin/quickshell-launcher"


def exists(path):
    return path.exists() or path.is_symlink()


def owned_command():
    path = command_path()
    return path.is_file() and not path.is_symlink() and path.read_bytes().startswith(SHELL_MARKER.encode())


def owned_folder(path):
    return path.is_dir() and not path.is_symlink() and (path / FOLDER_MARKER).is_file()


def refuse_foreign_files():
    if exists(command_path()) and not owned_command():
        raise InstallError(f"This file belongs to something else and is not touched: {command_path()}")
    app = data_folder() / "app"
    if exists(app) and not owned_folder(app):
        raise InstallError(f"This directory belongs to something else and is not touched: {app}")


def control(app, command):
    """Call the launcher of an unpacked or mounted AppImage and return its exit status and errors."""
    # Not a pipe: the instance that `start` leaves behind could keep it open.
    with tempfile.TemporaryFile("w+", errors="replace") as errors:
        try:
            done = subprocess.run([str(app / "AppRun"), command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=errors, timeout=CONTROL_SECONDS)
        except subprocess.TimeoutExpired:
            raise InstallError(f"`{command}` of the launcher did not end within {CONTROL_SECONDS} s") from None
        errors.seek(0)
        return done.returncode, errors.read().strip()


def stop_running(bundle):
    """End a running launcher, whose files are about to go. Tell whether there was one."""
    if "QUICKSHELL_LAUNCHER_SERVED" not in os.environ or control(bundle, "status")[0]:
        return False
    status, errors = control(bundle, "stop")
    if status:
        raise InstallError(f"Nothing was changed, because the running launcher did not stop. {errors}")
    return True


def remove_folder(path):
    """Remove a directory of ours; the marker goes last, so that an interrupted removal can be finished later."""
    for entry in path.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        elif entry.name != FOLDER_MARKER:
            entry.unlink()
    (path / FOLDER_MARKER).unlink()
    path.rmdir()


def staging(root):
    """Return a new directory of ours, after removing those that an interrupted run left behind."""
    for left in root.glob(".app-*"):
        if owned_folder(left):
            remove_folder(left)
    staged = Path(tempfile.mkdtemp(prefix=".app-", dir=root))
    (staged / FOLDER_MARKER).write_text(MARKER)
    return staged


def write_command(app):
    path = command_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".quickshell-launcher-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(SHELL_MARKER + f'exec {shlex.quote(str(app / "AppRun"))} "$@"\n')
        os.chmod(name, 0o755)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def install(bundle):
    """Install or update. Tell whether a running launcher was replaced and started again."""
    refuse_foreign_files()
    root = data_folder()
    app = root / "app"
    if app.resolve() == bundle:
        write_command(app)
        return False
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    staged = staging(root)
    try:
        # What takes long or can fail for lack of space comes before the running launcher is stopped.
        shutil.copytree(bundle, staged / "new", symlinks=True)
        (staged / "new" / FOLDER_MARKER).write_text(MARKER)
        restart = stop_running(bundle)
        if app.exists():
            app.rename(staged / "old")
        (staged / "new").rename(app)
    finally:
        remove_folder(staged)
    write_command(app)
    if restart:
        status, errors = control(app, "start")
        if status:
            raise InstallError(f"The launcher is installed, but it did not start again. {errors}")
    return restart


def uninstall(bundle):
    refuse_foreign_files()
    root = data_folder()
    if not exists(root / "app") and not exists(command_path()):
        raise InstallError(f"There is no installation in {root}.")
    stop_running(bundle)
    command_path().unlink(missing_ok=True)
    if exists(root / "app"):
        # Moved first, because an interrupted removal could take the marker and leave the rest.
        staged = staging(root)
        (root / "app").rename(staged / "old")
        remove_folder(staged)
    try:
        root.rmdir()
    except OSError:
        pass  # Something else is in there, and it is not ours.


def main(arguments):
    if len(arguments) != 1:
        print(f"quickshell-launcher: {arguments[0]} takes no arguments", file=sys.stderr)
        return 2
    bundle = Path(os.environ["APPDIR"]).resolve()
    if arguments == ["--version"]:
        print(__version__)
    elif arguments == ["--install"]:
        restarted = install(bundle)
        print(f"Installed Quickshell Launcher {__version__}: {command_path()}")
        if restarted:
            print("The running launcher was replaced and started again.")
        if str(command_path().parent) not in os.environ["PATH"].split(":"):
            print(f"{command_path().parent} is not in your PATH, so call the command with its whole path.")
    elif arguments == ["--uninstall"]:
        uninstall(bundle)
        print("Removed Quickshell Launcher. Histories, caches and settings were kept.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (InstallError, OSError, shutil.Error) as error:
        print(f"quickshell-launcher: {error}", file=sys.stderr)
        sys.exit(1)

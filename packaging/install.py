"""--install, --uninstall and --version of the AppImage: one unpacked copy and one command, for one user."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time

PROGRAM = Path(__file__).resolve().parent
sys.path.insert(0, str(PROGRAM))

from backend.version import __version__  # noqa: E402

MARKER = "# Managed by Quickshell Launcher\n"
SHELL_MARKER = "#!/bin/sh\n" + MARKER
# This file in a directory says that the whole directory may be removed.
FOLDER_MARKER = ".quickshell-launcher"
CONTROL_SECONDS = 40  # Longer than the limits inside bin/quickshell-launcher together.
LOCK_SECONDS = 60


class InstallError(RuntimeError):
    pass


def data_folder():
    value = Path(os.environ.get("XDG_DATA_HOME", ""))
    return (value if value.is_absolute() else Path.home() / ".local/share") / "quickshell-launcher"


def command_path():
    return Path.home() / ".local/bin/quickshell-launcher"


def exists(path):
    return path.exists() or path.is_symlink()


def regular_file(path):
    """Tell whether this is a file itself. A symlink to one proves nothing about who made the link."""
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


def owned_command():
    path = command_path()
    return regular_file(path) and path.read_bytes().startswith(SHELL_MARKER.encode())


def owned_folder(path):
    marker = path / FOLDER_MARKER
    return not path.is_symlink() and regular_file(marker) and marker.read_bytes() == MARKER.encode()


def current(stream, path):
    """Tell whether an open file is still the one at this path."""
    try:
        return os.path.samestat(os.fstat(stream.fileno()), path.lstat())
    except FileNotFoundError:
        return False


@contextmanager
def only_one(root):
    """Keep other installations and removals out, and leave nothing of the lock behind."""
    path = root / ".install-lock"
    deadline = time.monotonic() + LOCK_SECONDS
    while time.monotonic() < deadline:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            stream = path.open("a")
        except FileNotFoundError:
            time.sleep(0.1)  # Another one ended here and removed the directory.
            continue
        with stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                # The one before removes the file when it ends, and a lock on a removed file keeps nobody out.
                locked = current(stream, path)
            except BlockingIOError:
                locked = False
            if not locked:
                time.sleep(0.1)
                continue
            try:
                yield
            finally:
                path.unlink(missing_ok=True)
                try:
                    root.rmdir()
                except OSError:
                    pass  # The installation is in there, or something that is not ours.
            return
    raise InstallError("Nothing was changed, because another installation or removal does not end")


def refuse_foreign_files():
    if exists(command_path()) and not owned_command():
        raise InstallError(f"This file belongs to something else and is not touched: {command_path()}")
    app = data_folder() / "app"
    if exists(app) and not owned_folder(app):
        raise InstallError(f"This directory belongs to something else and is not touched: {app}")


def control(app, command):
    """Call the launcher of an unpacked or mounted AppImage and return its exit status, output and errors."""
    # Not pipes: the instance that `start` leaves behind could keep them open.
    with tempfile.TemporaryFile("w+", errors="replace") as output, tempfile.TemporaryFile("w+", errors="replace") as errors:
        try:
            done = subprocess.run([str(app / "AppRun"), command], stdin=subprocess.DEVNULL, stdout=output, stderr=errors,
                                  timeout=CONTROL_SECONDS)
        except subprocess.TimeoutExpired:
            raise InstallError(f"`{command}` of the launcher did not end within {CONTROL_SECONDS} s") from None
        output.seek(0)
        errors.seek(0)
        return done.returncode, output.read().strip(), errors.read().strip()


def stop_running(bundle):
    """End a running launcher, whose files are about to go. Tell whether there was one."""
    if "QUICKSHELL_LAUNCHER_SERVED" not in os.environ:
        return False
    # `status` also ends with 1 when an instance does not answer, and then prints no state.
    stopped = control(bundle, "status")[1] == "stopped"
    # Asked in any case, because an instance that still loads counts as stopped there.
    status, _, errors = control(bundle, "stop")
    # Where qs cannot run at all no instance runs either, and a failed try must stay removable.
    if status and not (stopped and "qs was not found" in errors):
        raise InstallError(f"Nothing was changed, because the running launcher did not stop. {errors}")
    return not stopped


def remove_folder(path):
    """Remove a directory of ours; the marker goes last, so that an interrupted removal can be finished later."""
    for entry in path.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        elif entry.name != FOLDER_MARKER:
            entry.unlink()
    (path / FOLDER_MARKER).unlink()
    path.rmdir()


def end_staging(app, staged):
    """Remove a staging directory. An old copy in it that nothing has replaced goes back first."""
    if owned_folder(staged / "old") and not exists(app):
        (staged / "old").rename(app)
    remove_folder(staged)


def recover(root):
    """Finish what interrupted runs left behind. The caller holds the lock, so none of it is still in use."""
    for left in root.glob(".app-*"):
        if owned_folder(left):
            end_staging(root / "app", left)


def staging(root):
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
    root = data_folder()
    app = root / "app"
    refuse_foreign_files()
    recover(root)
    if app.resolve() == bundle:
        write_command(app)
        return False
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
        end_staging(app, staged)
    write_command(app)
    if restart:
        status, _, errors = control(app, "start")
        if status:
            raise InstallError(f"The launcher is installed, but it did not start again. {errors}")
    return restart


def uninstall(bundle):
    root = data_folder()
    refuse_foreign_files()
    recover(root)
    if not exists(root / "app") and not exists(command_path()):
        raise InstallError(f"There is no installation in {root}.")
    stop_running(bundle)
    command_path().unlink(missing_ok=True)
    if exists(root / "app"):
        # Moved first, because an interrupted removal could take the marker and leave the rest. Not to `old`, which
        # the next run would bring back.
        staged = staging(root)
        (root / "app").rename(staged / "removed")
        remove_folder(staged)


def main(arguments):
    if len(arguments) != 1:
        print(f"quickshell-launcher: {arguments[0]} takes no arguments", file=sys.stderr)
        return 2
    bundle = Path(os.environ["APPDIR"]).resolve()
    if arguments == ["--version"]:
        print(__version__)
    elif arguments == ["--install"]:
        with only_one(data_folder()):
            restarted = install(bundle)
        print(f"Installed Quickshell Launcher {__version__}: {command_path()}")
        if restarted:
            print("The running launcher was replaced and started again.")
        if str(command_path().parent) not in os.environ["PATH"].split(":"):
            print(f"{command_path().parent} is not in your PATH, so call the command with its whole path.")
    elif arguments == ["--uninstall"]:
        with only_one(data_folder()):
            uninstall(bundle)
        print("Removed Quickshell Launcher. Histories, caches and settings were kept.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (InstallError, OSError, shutil.Error) as error:
        print(f"quickshell-launcher: {error}", file=sys.stderr)
        sys.exit(1)

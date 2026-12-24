"""--install, --uninstall and --version of the AppImage: one unpacked copy and one command, for one user."""

from contextlib import contextmanager
import ctypes
import errno
import fcntl
import os
from pathlib import Path
import shlex
import shutil
import signal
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
# This file in a staging directory has the inode of the new copy, from before the swap until the new copy runs.
PENDING = "pending"
CONTROL_SECONDS = 40  # Longer than the limits inside bin/quickshell-launcher together.
LOCK_SECONDS = 60
END_SECONDS = 5
RENAME_EXCHANGE = 2  # From linux/fs.h, for renameat2.
AT_FDCWD = -100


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


def lock_within(descriptor, deadline, path, advice=""):
    while True:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)
        except OSError as error:
            raise InstallError(f"Nothing was changed, because {path} cannot be locked: {error}{advice}") from error


def is_open_at(descriptor, path):
    try:
        return os.path.samestat(os.fstat(descriptor), path.stat())
    except FileNotFoundError:
        return False


@contextmanager
def only_one(root):
    """Keep other installations and removals out. The directory itself is locked, so no lock file is needed."""
    deadline = time.monotonic() + LOCK_SECONDS
    advice = ". Set XDG_DATA_HOME to a directory on a local disk"  # NFS may refuse to lock a directory.
    while time.monotonic() < deadline:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        except FileNotFoundError:
            continue  # Another one ended here and removed the directory.
        try:
            # The one before may have removed the directory, and a lock on a removed one keeps nobody out.
            if not lock_within(descriptor, deadline, root, advice) or not is_open_at(descriptor, root):
                continue
            try:
                yield
            finally:
                try:
                    root.rmdir()
                except OSError:
                    pass  # The installation is in there, or something that is not ours.
            return
        finally:
            os.close(descriptor)
    raise InstallError("Nothing was changed, because another installation or removal does not end")


@contextmanager
def no_starts():
    """Hold the start lock of bin/quickshell-launcher, so that no launcher starts from files that are about to go.

    Gives the descriptor of the lock, which `control` hands on, or None without a runtime directory.
    """
    if "QUICKSHELL_LAUNCHER_SERVED" not in os.environ:
        yield None
        return
    path = Path(os.environ["QUICKSHELL_LAUNCHER_SERVED"]).with_name("quickshell-launcher.lock")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        if not lock_within(descriptor, time.monotonic() + LOCK_SECONDS, path):
            raise InstallError("Nothing was changed, because another start or stop of the launcher does not end")
        yield descriptor
    finally:
        os.close(descriptor)


def refuse_foreign_files():
    if exists(command_path()) and not owned_command():
        raise InstallError(f"This file belongs to something else and is not touched: {command_path()}")
    app = data_folder() / "app"
    if exists(app) and not owned_folder(app):
        raise InstallError(f"This directory belongs to something else and is not touched: {app}")


def control(app, command, lock):
    """Call the launcher of an unpacked or mounted AppImage and return its exit status, output and errors."""
    # Not pipes: the instance that `start` leaves behind could keep them open.
    with tempfile.TemporaryFile("w+", errors="replace") as output, tempfile.TemporaryFile("w+", errors="replace") as errors:
        try:
            done = subprocess.run([str(app / "AppRun"), command], stdin=subprocess.DEVNULL, stdout=output, stderr=errors,
                                  pass_fds=[lock], env={**os.environ, "QUICKSHELL_LAUNCHER_LOCK": str(lock)},
                                  timeout=CONTROL_SECONDS)
        except subprocess.TimeoutExpired:
            raise InstallError(f"`{command}` of the launcher did not end within {CONTROL_SECONDS} s") from None
        output.seek(0)
        errors.seek(0)
        return done.returncode, output.read().strip(), errors.read().strip()


def instance_is_left():
    """Tell whether a launcher of an AppImage runs, without asking qs.

    bin/quickshell-launcher marks every instance it starts, and neither the helper nor the programs that the launcher
    starts have both variables.
    """
    served = os.environ.get("QUICKSHELL_LAUNCHER_SERVED")
    for directory in Path("/proc").glob("[0-9]*"):
        try:
            if directory.stat().st_uid != os.getuid():
                continue
            entries = (directory / "environ").read_bytes().split(b"\0")
        except OSError:
            continue  # It ended, or it may not be read.
        variables = dict(entry.split(b"=", 1) for entry in entries if b"=" in entry)
        # Without a runtime directory of our own, that of the instance is not known.
        if b"QUICKSHELL_LAUNCHER_START" in variables and b"QUICKSHELL_LAUNCHER_SERVED" in variables and (
                served is None or variables[b"QUICKSHELL_LAUNCHER_SERVED"] == os.fsencode(served)):
            return True
    return False


def stop_running(app, bundle, lock):
    """End a running launcher, whose files are about to go. Tell whether there was one.

    The installed copy is asked first, because its qs is the one that most likely started the instance.
    """
    # One sign of it is enough, because what a broken qs says later must not hide it.
    ran, problem = instance_is_left(), None
    for each in (app, bundle) if lock is not None else ():
        if not (each / "AppRun").is_file():
            continue
        # `status` also ends with 1 when an instance does not answer, and then prints no state.
        ran = control(each, "status", lock)[1] != "stopped" or ran
        # Asked in any case, because an instance that still loads counts as stopped there.
        status, _, errors = control(each, "stop", lock)
        if not status:
            # qs may know nothing of an instance whose process is still there.
            deadline = time.monotonic() + END_SECONDS
            while instance_is_left():
                if time.monotonic() >= deadline:
                    raise InstallError("Nothing was changed, because the process of the running launcher does not end")
                time.sleep(0.1)
            return ran
        if "qs was not found" not in errors:
            problem = errors
    # A qs that fails says nothing about the launcher, but its process does.
    if not instance_is_left():
        return ran
    if problem:
        raise InstallError(f"Nothing was changed, because the running launcher did not stop. {problem}")
    raise InstallError("Nothing was changed, because a launcher runs and cannot be stopped from here. "
                       "Run `quickshell-launcher stop` in your desktop session first")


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


def recover(root, staged=None):
    """Undo what interrupted runs left behind, except for the staging directory of this one.

    The caller holds both locks and no launcher runs, so none of it is still in use.
    """
    for left in root.glob(".app-*"):
        if left != staged and owned_folder(left):
            # Without an old copy it was a first installation, and the complete copy it put in place may stay.
            if regular_file(left / PENDING) and (exists(left / "old") or exists(left / "new")):
                put_back(root / "app", left)
            end_staging(root / "app", left)


def staging(root):
    staged = Path(tempfile.mkdtemp(prefix=".app-", dir=root))
    (staged / FOLDER_MARKER).write_text(MARKER)
    return staged


def command_text(app):
    """Return the command. It also finds the old copy when an update was cut off between moving the two."""
    return SHELL_MARKER + f"""root={shlex.quote(str(app.parent))}
for each in "$root"/app "$root"/.app-*/old; do
    if [ -f "$each/{FOLDER_MARKER}" ] && [ -x "$each/AppRun" ]; then exec "$each/AppRun" "$@"; fi
done
echo "quickshell-launcher: the installation in $root is incomplete; install the AppImage again" >&2
exit 1
"""


def write_command(text):
    path = command_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".quickshell-launcher-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(text)
        os.chmod(name, 0o755)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def exchange(first, second):
    """Swap two directories in one step. Tell whether the file system can do that."""
    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, "renameat2"):
        return False
    if not libc.renameat2(AT_FDCWD, os.fsencode(first), AT_FDCWD, os.fsencode(second), RENAME_EXCHANGE):
        return True
    problem = ctypes.get_errno()
    if problem in (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP, errno.EXDEV):
        return False
    raise OSError(problem, os.strerror(problem), str(first))


def put_in_place(app, staged):
    """Move the new copy to its place. The one that was there is in `new` or `old` afterwards."""
    if exists(app):
        if exchange(staged / "new", app):
            return
        # `recover` brings the old copy back if this ends between the two steps.
        app.rename(staged / "old")
    (staged / "new").rename(app)


def put_back(app, staged):
    """Undo `put_in_place`, wherever it stopped."""
    # Not the device too, because some file systems get another number after every boot.
    if exists(app) and str(app.stat().st_ino) == (staged / PENDING).read_text():
        if exists(staged / "new"):
            if exchange(staged / "new", app):
                return
            # Under this name `recover` brings it back if this ends between the next two steps.
            (staged / "new").rename(staged / "old")
        app.rename(staged / "failed")
    if not exists(app) and exists(staged / "old"):
        (staged / "old").rename(app)


def start_again(app, lock):
    try:
        return control(app, "start", lock)[0] == 0
    except InstallError:
        return False


def interrupt(*_):
    raise KeyboardInterrupt


def keep_going(*_):
    """Do nothing. The launcher that `replace` starts would inherit SIG_IGN, but not this."""


def on_end_signals(action):
    """Set what happens when the user presses Ctrl+C or closes the terminal, or when the session ends."""
    for each in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(each, action)


def replace(app, staged, bundle, lock):
    """Swap the copies while no launcher can start, and undo everything when a step fails."""
    command = command_path().read_text() if exists(command_path()) else None
    restart = stop_running(app, bundle, lock)
    recover(app.parent, staged)
    try:
        on_end_signals(interrupt)
        # Moved to its name as a whole, so `recover` never reads half of it.
        (staged / "pending.new").write_text(str((staged / "new").stat().st_ino))
        (staged / "pending.new").rename(staged / PENDING)
        put_in_place(app, staged)
        write_command(command_text(app))
        # From here on the update either gets to its end or is undone because of the launcher.
        on_end_signals(keep_going)
        if restart:
            status, _, errors = control(app, "start", lock)
            if status:
                raise InstallError(f"The new version did not start. {errors}")
        (staged / PENDING).unlink()
    except (Exception, KeyboardInterrupt) as error:
        on_end_signals(keep_going)
        if restart:
            try:
                stop_running(app, bundle, lock)
            except InstallError as problem:
                # Its files have to stay with it.
                (staged / PENDING).unlink(missing_ok=True)
                raise InstallError(f"The update could not be undone, because the new launcher does not stop. {error}") from problem
        if exists(staged / PENDING):
            put_back(app, staged)
        if command is None:
            command_path().unlink(missing_ok=True)
        elif command_path().read_text() != command:
            write_command(command)
        note = ""
        if restart and not (exists(app) and start_again(app, lock)):
            note = " The launcher does not run now."
        raise InstallError(f"Nothing was installed, and what was there before is back.{note} "
                           f"{str(error) or 'It was interrupted.'}") from error
    return restart


def install(bundle):
    """Install or update. Tell whether a running launcher was replaced and started again."""
    root = data_folder()
    app = root / "app"
    refuse_foreign_files()
    if app.resolve() == bundle:
        write_command(command_text(app))
        return False
    staged = staging(root)
    try:
        # What takes long or can fail for lack of space comes before the running launcher is stopped.
        shutil.copytree(bundle, staged / "new", symlinks=True)
        (staged / "new" / FOLDER_MARKER).write_text(MARKER)
        with no_starts() as lock:
            return replace(app, staged, bundle, lock)
    finally:
        end_staging(app, staged)


def uninstall(bundle):
    root = data_folder()
    app = root / "app"
    refuse_foreign_files()
    if not exists(app) and not exists(command_path()):
        raise InstallError(f"There is no installation in {root}.")
    with no_starts() as lock:
        stop_running(app, bundle, lock)
        recover(root)
        command_path().unlink(missing_ok=True)
        if exists(app):
            # Moved first, because an interrupted removal could take the marker and leave the rest. Not to `old`, which
            # the next run would bring back.
            staged = staging(root)
            app.rename(staged / "removed")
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

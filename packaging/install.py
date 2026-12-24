"""--install, --uninstall and --version of the AppImage: one unpacked copy and one command, for one user.

Every copy has a directory of its own, `unpacked-appimage-<random>`, which is complete before anything uses it and never changes
afterwards. The symlink `app` says which one is installed. Moving it is the one step that installs a version, so an
installation that fails or is cut off before leaves the old version as it was. A launcher keeps the copy it runs from.
"""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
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
# The names of the copies, and of those that are about to be removed. backend/engine.py leaves both out of the file index.
USED, GONE = "unpacked-appimage-", "removed-appimage-"
CONTROL_SECONDS = 60  # Longer than the limits inside bin/quickshell-launcher together.
CHECK_SECONDS = 20
LOCK_SECONDS = 60
KILL_SECONDS = 3  # Longer than the helper takes to save its histories.
END_SECONDS = 6


class InstallError(RuntimeError):
    pass


def data_folder():
    value = Path(os.environ.get("XDG_DATA_HOME", ""))
    return (value if value.is_absolute() else Path.home() / ".local/share") / "quickshell-launcher"


def command_path():
    return Path.home() / ".local/bin/quickshell-launcher"


def installation_folder():
    """Return the directory of the installation that the command leads to, or else the one for a new installation.

    XDG_DATA_HOME can differ between a terminal and the desktop, and may have changed since.
    """
    if owned_command():
        text = command_path().read_text(errors="surrogateescape")
        if found := re.search(r"^root=(.*)\napp=", text, re.DOTALL | re.MULTILINE):
            try:
                folder = Path(*shlex.split(found[1]))
            except ValueError:  # Somebody changed the file.
                return data_folder()
            if folder.is_absolute() and owned_link(folder / "app"):
                return folder
    return data_folder()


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


def owned_link(path):
    """Tell whether this is our symlink. The name has to do, because the copy itself may be damaged or gone."""
    return path.is_symlink() and re.fullmatch(USED + "[a-z0-9_]{8}", os.readlink(path)) is not None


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


def remove_if_empty(path):
    try:
        path.rmdir()
    except OSError:
        pass  # The installation is in there, or something that is not ours.


@contextmanager
def only_one(root):
    """Keep other installations and removals out. The directory itself is locked, so no lock file is needed.

    It is removed again when it was made here and stays empty.
    """
    made = False
    deadline = time.monotonic() + LOCK_SECONDS
    advice = ". Set XDG_DATA_HOME to a directory on a local disk"  # NFS may refuse to lock a directory.
    while time.monotonic() < deadline:
        try:
            root.mkdir(mode=0o700, parents=True)
            made = True
        except FileExistsError:
            pass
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
                if made:
                    remove_if_empty(root)
            return
        finally:
            os.close(descriptor)
    raise InstallError("Nothing was changed, because another installation or removal does not end")


def refuse_foreign_files(root):
    if exists(command_path()) and not owned_command():
        raise InstallError(f"This file belongs to something else and is not touched: {command_path()}")
    if exists(root / "app") and not owned_link(root / "app"):
        raise InstallError(f"This belongs to something else and is not touched: {root / 'app'}")


def control(copy, command, seconds=CONTROL_SECONDS):
    """Call AppRun of a copy. Return None when that went well, otherwise what it said."""
    # Not a pipe: the instance that `start` leaves behind could keep it open.
    with tempfile.TemporaryFile("w+", errors="replace") as errors:
        try:
            # In a session of its own, so that Ctrl+C does not reach it and all of it can be ended together.
            called = subprocess.Popen([str(copy / "AppRun"), command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=errors, start_new_session=True)
        except OSError as error:
            return str(error)
        try:
            if not called.wait(seconds):
                return None
        except subprocess.TimeoutExpired:
            return f"`{command}` did not end within {seconds} s."
        finally:
            if called.returncode is None:
                os.killpg(called.pid, signal.SIGKILL)
                called.wait()
        errors.seek(0)
        return errors.read().strip() or f"`{command}` ended with status {called.returncode}."


def launchers(belongs):
    """Return the processes of running launchers whose environment `belongs` accepts.

    The processes themselves are looked up, because a qs that is broken can say nothing about them.
    bin/quickshell-launcher marks the instances it starts. Their helper has the other variables, and no program that the
    launcher starts for the user has any of them.
    """
    found = []
    for directory in Path("/proc").glob("[0-9]*"):
        try:
            if directory.stat().st_uid != os.getuid():
                continue
            entries = (directory / "environ").read_bytes().split(b"\0")
            arguments = (directory / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue  # It ended, or it may not be read.
        variables = dict(os.fsdecode(entry).split("=", 1) for entry in entries if b"=" in entry)
        if {"APPDIR", "QUICKSHELL_LAUNCHER_SERVED"} <= variables.keys() and belongs(variables) and (
                "QUICKSHELL_LAUNCHER_START" in variables or b"backend.helper" in arguments):
            found.append(int(directory.name))
    return found


def of_this_session(variables):
    return variables["QUICKSHELL_LAUNCHER_SERVED"] == os.environ.get("QUICKSHELL_LAUNCHER_SERVED")


def of_copy(copy):
    return lambda variables: variables["APPDIR"] == str(copy)


def end_launchers(belongs):
    """End launchers and wait until they are gone. Tell whether there was one."""
    begin, asked = time.monotonic(), set()
    while found := launchers(belongs):
        waited = time.monotonic() - begin
        if waited > END_SECONDS:
            raise InstallError(f"The running launcher does not end (process {', '.join(map(str, found))}).")
        for process in found:
            if process not in asked or waited > KILL_SECONDS:
                try:
                    os.kill(process, signal.SIGKILL if waited > KILL_SECONDS else signal.SIGTERM)
                except ProcessLookupError:
                    pass
        asked.update(found)
        time.sleep(0.05)
    return bool(asked)


def copies(root):
    return [path for path in (*root.glob(USED + "*"), *root.glob(GONE + "*")) if owned_folder(path)]


def remove_folder(path):
    """Remove a directory of ours; the marker goes last, so that an interrupted removal can be finished later."""
    for entry in path.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        elif entry.name != FOLDER_MARKER:
            entry.unlink()
    (path / FOLDER_MARKER).unlink()
    path.rmdir()


def names(copy):
    """Return the name that a copy is used under and the one that it is removed under."""
    end = copy.name.rpartition("-")[2]
    return copy.with_name(USED + end), copy.with_name(GONE + end)


def remove_unused(root):
    """Remove all copies except the installed one and those that a launcher still runs from."""
    for copy in copies(root):
        used, gone = names(copy)
        if (root / "app").resolve() == copy:
            continue
        # Under the other name nothing can start from it any more, so the second look is the last one that is needed.
        if not launchers(of_copy(used)):
            copy.rename(gone)
            if not launchers(of_copy(used)):
                remove_folder(gone)
                continue
        if gone.exists():
            gone.rename(used)


def command_text(folder):
    return SHELL_MARKER + f"""root={shlex.quote(str(folder))}
app=$(CDPATH='' cd -P -- "$root/app" 2>/dev/null && pwd -P) && [ -x "$app/AppRun" ] && exec "$app/AppRun" "$@"
echo "quickshell-launcher: the installation in $root is damaged; install the AppImage again" >&2
exit 1
"""


def write_command(folder):
    path = command_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".quickshell-launcher-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(command_text(folder))
        os.chmod(name, 0o755)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def switch(root, copy):
    """Make this the installed copy, in one step."""
    link = copy / "link"  # Made in there, so that it goes with the copy when this is cut off.
    link.symlink_to(copy.name)
    os.replace(link, root / "app")


def interrupt(*_):
    raise KeyboardInterrupt


def keep_going(*_):
    """Do nothing. The launcher that is started would inherit SIG_IGN, but not this."""


def on_end_signals(action):
    """Set what happens when the user presses Ctrl+C or closes the terminal, or when the session ends."""
    for each in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(each, action)


def start_from(copy):
    """Start the launcher of this copy, although a key press can start the installed one at the same time."""
    for _ in range(3):
        if problem := control(copy, "start"):
            raise InstallError(f"The new version did not start. {problem}")
        if launchers(of_copy(copy)):
            return
        end_launchers(of_this_session)
    raise InstallError("The old version was started again and again.")


def activate(folder, copy):
    """Install a finished copy. A running launcher has to run from it first. Tell whether there was one."""
    root = copy.parent
    app, had_command = root / "app", exists(command_path())
    try:
        ran = end_launchers(of_this_session)
    except InstallError as error:
        raise InstallError(f"Nothing was changed. {error}") from error
    try:
        if ran:
            start_from(copy)
        write_command(folder)
        os.sync()  # A power failure must not leave a command that leads to empty files.
        switch(root, copy)
    except (InstallError, OSError) as error:
        if not had_command:
            command_path().unlink(missing_ok=True)
        note = ""
        if ran:
            try:
                end_launchers(of_this_session)
                if not app.exists() or control(app.resolve(), "start"):
                    note = " The launcher does not run now."
            except InstallError as problem:
                note = f" {problem}"
        raise InstallError(f"Nothing was installed, and what was there before is unchanged.{note} {error}") from error
    return ran


def install(bundle, folder):
    """Install or update. Tell whether a running launcher was replaced and started again."""
    root = folder.resolve()
    refuse_foreign_files(root)
    if (root / "app").resolve() == bundle:
        write_command(folder)
        return False
    copy = Path(tempfile.mkdtemp(prefix=USED, dir=root))
    try:
        # What takes long or can fail for lack of space comes before the running launcher is ended.
        (copy / FOLDER_MARKER).write_text(MARKER)
        shutil.copytree(bundle, copy, symlinks=True, dirs_exist_ok=True)
        if problem := control(copy, "--check", CHECK_SECONDS):
            raise InstallError(f"Nothing was changed, because the new version does not work here. {problem}")
        on_end_signals(keep_going)
        return activate(folder, copy)
    finally:
        on_end_signals(keep_going)
        if not (copy / FOLDER_MARKER).exists():
            copy.rmdir()
        try:
            remove_unused(root)
        except OSError as error:
            print(f"quickshell-launcher: an unused copy is left in {root}, which the next --install removes: {error}",
                  file=sys.stderr)


def uninstall(folder):
    root = folder.resolve()
    refuse_foreign_files(root)
    if not exists(root / "app") and not exists(command_path()) and not copies(root):
        raise InstallError(f"There is no installation in {root}.")
    on_end_signals(keep_going)
    try:
        # In every session of this user, because all of them use these files.
        end_launchers(lambda variables: Path(variables["APPDIR"]).parent == root)
    except InstallError as error:
        raise InstallError(f"Nothing was changed. {error}") from error
    command_path().unlink(missing_ok=True)
    (root / "app").unlink(missing_ok=True)
    for copy in copies(root):
        used, gone = names(copy)
        copy.rename(gone)
        end_launchers(of_copy(used))  # A key press can have started one a moment ago.
        remove_folder(gone)
    # Where a symlink leads, the directory was there before the launcher.
    if not folder.is_symlink():
        remove_if_empty(root)


def check():
    """Fail when the programs of this copy do not run on this computer."""
    import backend.helper  # noqa: F401
    done = subprocess.run(["qs", "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
    if done.returncode:
        raise InstallError(f"qs ended with status {done.returncode}. {done.stderr.strip()}")


def main(arguments):
    if len(arguments) != 1:
        print(f"quickshell-launcher: {arguments[0]} takes no arguments", file=sys.stderr)
        return 2
    folder = installation_folder()
    if arguments == ["--version"]:
        print(__version__)
    elif arguments == ["--check"]:
        check()
    elif arguments == ["--install"]:
        on_end_signals(interrupt)
        with only_one(folder.resolve()):
            restarted = install(Path(os.environ["APPDIR"]).resolve(), folder)
            others = launchers(lambda variables: Path(variables["APPDIR"]).parent == folder.resolve()
                               and Path(variables["APPDIR"]) != (folder / "app").resolve())
        print(f"Installed Quickshell Launcher {__version__}: {command_path()}")
        if restarted:
            print("The running launcher was replaced and started again.")
        if others:
            print("A launcher in another session still runs the old version until it is stopped and started there.")
        if str(command_path().parent) not in os.environ["PATH"].split(":"):
            print(f"{command_path().parent} is not in your PATH, so call the command with its whole path.")
    elif arguments == ["--uninstall"]:
        with only_one(folder.resolve()):
            uninstall(folder)
        print("Removed Quickshell Launcher. Histories, caches and settings were kept.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (InstallError, OSError, shutil.Error) as error:
        print(f"quickshell-launcher: {error}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("quickshell-launcher: Nothing was changed, because it was interrupted", file=sys.stderr)
        sys.exit(130)

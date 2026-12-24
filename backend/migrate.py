"""One-time import of histories and caches from the Wofi launcher."""

from contextlib import contextmanager, suppress
import ctypes
from decimal import InvalidOperation
import errno
import fcntl
import json
import os
import shutil
import stat
import sys
import time

from backend import engine
from backend.paths import resolve_paths


COPIED = "copied"
EXISTS = "skipped: destination exists"
MISSING = "skipped: missing"
INVALID = "skipped: invalid"
BUSY = "skipped: busy"
INVALID_LOCK = "skipped: invalid lock"
SAME_DIRECTORY = "skipped: same directory"
FAILED = "failed: "
TEMPORARY_SUFFIX = ".import"
INDEX_LOCK_TIMEOUT = 2
IMPORT_LOCK_TIMEOUT = 30
NO_HARD_LINKS = (errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS)
AT_FDCWD = -100  # linux/fcntl.h
RENAME_NOREPLACE = 1  # linux/fs.h
FICLONE = 0x40049409  # linux/fs.h; the fcntl module does not name it on every Python version.


class Skipped(Exception):
    """A file that is deliberately not imported; the message is its result."""


def open_regular(path):
    """Open a regular file for reading, or return None for anything else.

    Every I/O error is raised, FileNotFoundError only when nothing is there.
    """
    if not stat.S_ISREG(os.stat(path).st_mode):
        return None
    # Never waits, even when a FIFO takes the place of the file in between.
    return os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC), "rb")


def check_history(path):
    # The engine drops single damaged entries when it reads a history, so only a file
    # without any usable entry counts as invalid.
    if json.loads(path.read_text()) != {} and not engine.timestamp_history(path):
        raise ValueError("no usable entry")


def check_rates(path):
    data = json.loads(path.read_text())
    engine.validate_rates(data)
    if engine.download_time(data) is None:
        raise ValueError("no download time")


def check_repositories(path):
    if not all(engine.absolute_path_string(item) for item in engine.read_repository_cache(path)):
        raise ValueError("not a list of absolute paths")


def check_index(path):
    # Only the ends are read: the file is large, and a truncated one shows at its end.
    with path.open("rb") as index:
        if os.fstat(index.fileno()).st_size == 0:
            return
        first = index.read(1)
        index.seek(-1, os.SEEK_END)
        if first != b"/" or index.read(1) != b"\0":
            raise ValueError("not a list of absolute paths")


def check_index_roots(path):
    roots = json.loads(path.read_text())
    if not isinstance(roots, list) or not roots or not all(isinstance(root, str) for root in roots):
        raise ValueError("not a list of search roots")


def copy_contents(source, output):
    try:
        fcntl.ioctl(output, FICLONE, source.fileno())
    except OSError:
        # Other filesystem, or one without shared extents.
        shutil.copyfileobj(source, output, 1024 * 1024)


def fetch(source, destination, check):
    """Copy a source next to its destination and validate the copy; return the temporary path."""
    try:
        original = open_regular(source)
    except FileNotFoundError:
        raise Skipped(MISSING) from None
    if original is None:
        raise Skipped(INVALID)
    with original:
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + TEMPORARY_SUFFIX)
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            copy_contents(original, output)
            output.flush()
            # The index refresh judges freshness by this time.
            status = os.fstat(original.fileno())
            os.utime(output.fileno(), ns=(status.st_atime_ns, status.st_mtime_ns))
            os.fsync(output.fileno())
    try:
        check(temporary)
    except (ValueError, KeyError, TypeError, AttributeError, InvalidOperation, RecursionError):
        raise Skipped(INVALID) from None
    return temporary


def rename_without_replacing(source, destination):
    """Rename atomically; raise FileExistsError when the destination exists, also as a broken link."""
    try:
        renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError:
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS), str(destination)) from None
    if renameat2(AT_FDCWD, os.fsencode(source), AT_FDCWD, os.fsencode(destination), RENAME_NOREPLACE) != 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number), str(destination))


def publish(temporary, destination):
    """Move a finished copy into place, but never over a file that appeared meanwhile."""
    try:
        try:
            os.link(temporary, destination)
        except OSError as error:
            if error.errno not in NO_HARD_LINKS:
                raise
            # Not a check and a replace: the writers of the histories do not take the import lock.
            rename_without_replacing(temporary, destination)
    except FileExistsError:
        raise Skipped(EXISTS) from None


def import_file(source, destination, check):
    if os.path.lexists(destination):
        raise Skipped(EXISTS)
    publish(fetch(source, destination, check), destination)


@contextmanager
def shared_index_lock(path):
    """Hold Wofi's index lock without creating the file; raise Skipped when it stays busy or is no file."""
    try:
        lock = open_regular(path)
    except FileNotFoundError:
        yield
        return
    if lock is None:
        raise Skipped(INVALID_LOCK)
    with lock:
        deadline = time.monotonic() + INDEX_LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Skipped(BUSY) from None
                time.sleep(0.05)
        yield


def roots_in_place(roots, destination):
    """Tell whether equal roots are already there, left from an interrupted run; keep any others."""
    if not os.path.lexists(destination):
        return False
    if os.path.islink(destination):
        raise Skipped(EXISTS)  # It may lead to the temporary copy, which is equal but does not stay.
    try:
        existing = open_regular(destination)
        if existing is not None:
            with existing:
                if existing.read() == roots.read_bytes():
                    return True
    except OSError:
        pass  # Unreadable, so not known to be equal.
    raise Skipped(EXISTS)


def import_index(paths):
    source_index, source_roots = paths.wofi_cache / "files.index", paths.wofi_cache / "files-roots.json"
    if os.path.lexists(paths.file_index):
        raise Skipped(EXISTS)
    with shared_index_lock(paths.wofi_cache / "files.lock"):
        # The small file goes first, so that an unusable pair costs no copy of the large one.
        roots = fetch(source_roots, paths.file_index_roots, check_index_roots)
        roots_in_place(roots, paths.file_index_roots)
        index = fetch(source_index, paths.file_index, check_index)
    # The roots go first: without an index they mean nothing, whereas an index with
    # another run's roots would look current.
    if not roots_in_place(roots, paths.file_index_roots):
        publish(roots, paths.file_index_roots)
    publish(index, paths.file_index)


def attempt(operation, *arguments):
    try:
        operation(*arguments)
        return COPIED
    except Skipped as skipped:
        return str(skipped)
    except OSError as error:
        return FAILED + str(error)


def import_from_wofi():
    """Import once; return (result per file name, whether this call did the import).

    The marker file is written last and only when no file failed, so an interrupted
    or failed import runs again at the next start. Files already in place are kept.
    Nothing is created in a directory that is shared with the Wofi launcher; when that is
    the state directory there is no marker, and the import runs at every start.
    """
    paths = resolve_paths()
    lock = paths.import_lock
    if paths.shared_with_wofi(paths.state):
        if paths.shared_with_wofi(paths.cache):
            return run_import(paths), True
        lock = paths.cache / lock.name
    results = recorded_results(paths)
    if results is None:
        with engine.exclusive_lock(lock, IMPORT_LOCK_TIMEOUT):
            results = recorded_results(paths)
            if results is None:
                if lock == paths.import_lock and os.path.lexists(paths.import_marker):
                    print(f"Launcher import: {paths.import_marker} is damaged; importing again", file=sys.stderr)
                return run_import(paths), True
    return results, False


def recorded_results(paths):
    """Return the results in the marker file, or None when there is no usable marker."""
    if paths.shared_with_wofi(paths.state):
        return None
    try:
        marker = open_regular(paths.import_marker)
        if marker is None:
            return None
        with marker:
            files = json.loads(marker.read())["files"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    if not isinstance(files, dict) or not all(isinstance(result, str) for result in files.values()):
        return None
    return files


def write_marker(marker, results):
    if marker.is_dir() and not marker.is_symlink():
        marker.rmdir()  # Cannot be replaced by a file; one with contents is somebody's and stays.
    engine.write_json(marker, {"imported_at": time.time(), "files": results})


def run_import(paths):
    files = (
        (paths.wofi_state / "submenu-usage.json", paths.submenu_usage, check_history),
        (paths.wofi_state / "path-history.json", paths.path_history, check_history),
        (paths.wofi_cache / "exchange-rates.json", paths.rate_cache, check_rates),
        (paths.wofi_cache / "repositories.json", paths.repo_cache, check_repositories),
    )
    destinations = [destination for _, destination, _ in files] + [paths.file_index, paths.file_index_roots]
    # A killed run may leave a temporary name that shares its data with the destination,
    # so leftovers are unlinked and never reopened for writing.
    own = [destination for destination in destinations if not paths.shared_with_wofi(destination.parent)]
    remove_temporaries(own)
    try:
        results = {destination.name: attempt(import_file, source, destination, check)
                   if destination in own else SAME_DIRECTORY
                   for source, destination, check in files}
        results[paths.file_index.name] = results[paths.file_index_roots.name] = (
            attempt(import_index, paths) if paths.file_index in own else SAME_DIRECTORY)
    finally:
        remove_temporaries(own)
    if (not any(result.startswith(FAILED) for result in results.values())
            and not paths.shared_with_wofi(paths.state)):
        try:
            write_marker(paths.import_marker, results)
        except OSError as error:
            results[paths.import_marker.name] = FAILED + str(error)
    return results


def remove_temporaries(destinations):
    for destination in destinations:
        # A leftover that cannot be removed fails the import of its own file, not of the others.
        with suppress(OSError):
            destination.with_name(destination.name + TEMPORARY_SUFFIX).unlink()

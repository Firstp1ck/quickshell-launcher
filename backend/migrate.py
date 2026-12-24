"""One-time import of histories and caches from the Wofi launcher."""

from contextlib import contextmanager
from decimal import InvalidOperation
import fcntl
import json
import os
import shutil
import time

from backend import engine
from backend.paths import resolve_paths


COPIED = "copied"
EXISTS = "skipped: destination exists"
MISSING = "skipped: missing"
INVALID = "skipped: invalid"
BUSY = "skipped: busy"
FAILED = "failed: "
TEMPORARY_SUFFIX = ".import"
INDEX_LOCK_TIMEOUT = 2
IMPORT_LOCK_TIMEOUT = 30
FICLONE = 0x40049409  # linux/fs.h; the fcntl module does not name it on every Python version.


class Skipped(Exception):
    """A file that is deliberately not imported; the message is its result."""


def check_history(path):
    # The engine drops single damaged entries when it reads a history, so only a file
    # without any usable entry counts as invalid.
    if json.loads(path.read_text()) != {} and not engine.timestamp_history(path):
        raise ValueError("no usable entry")


def check_rates(path):
    engine.validate_rates(json.loads(path.read_text()))


def check_repositories(path):
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or not isinstance(data.get("paths"), list):
        raise ValueError("not a repository cache")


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


def fetch(source, destination, check=None):
    """Copy a source next to its destination and validate the copy; return the temporary path."""
    if not source.exists():
        raise Skipped(MISSING)
    if not source.is_file():
        raise Skipped(INVALID)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + TEMPORARY_SUFFIX)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
    with os.fdopen(descriptor, "wb") as output, source.open("rb") as original:
        copy_contents(original, output)
        output.flush()
        # The index refresh judges freshness by this time.
        status = os.fstat(original.fileno())
        os.utime(output.fileno(), ns=(status.st_atime_ns, status.st_mtime_ns))
        os.fsync(output.fileno())
    if check is not None:
        try:
            check(temporary)
        except (ValueError, KeyError, TypeError, AttributeError, InvalidOperation, RecursionError):
            raise Skipped(INVALID) from None
    return temporary


def publish(temporary, destination):
    """Move a finished copy into place, but never over a file that appeared meanwhile."""
    try:
        os.link(temporary, destination)
    except FileExistsError:
        raise Skipped(EXISTS) from None


def import_file(source, destination, check):
    if os.path.lexists(destination):
        raise Skipped(EXISTS)
    publish(fetch(source, destination, check), destination)


@contextmanager
def shared_index_lock(path):
    """Hold Wofi's index lock without creating the file; raise Skipped when it stays busy."""
    try:
        lock = path.open("rb")
    except FileNotFoundError:
        yield
        return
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


def import_index(paths):
    source_index, source_roots = paths.wofi_cache / "files.index", paths.wofi_cache / "files-roots.json"
    if os.path.lexists(paths.file_index):
        raise Skipped(EXISTS)
    with shared_index_lock(paths.wofi_cache / "files.lock"):
        index = fetch(source_index, paths.file_index)
        roots = fetch(source_roots, paths.file_index_roots, check_index_roots)
    # The roots go first: without an index they mean nothing, whereas an index with
    # another run's roots would look current. Equal roots are left from an interrupted run.
    try:
        publish(roots, paths.file_index_roots)
    except Skipped:
        if paths.file_index_roots.read_bytes() != roots.read_bytes():
            raise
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
    """
    paths = resolve_paths()
    if not paths.import_marker.exists():
        with engine.exclusive_lock(paths.import_lock, IMPORT_LOCK_TIMEOUT):
            if not paths.import_marker.exists():
                return run_import(paths), True
    return json.loads(paths.import_marker.read_text())["files"], False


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
    remove_temporaries(destinations)
    try:
        results = {destination.name: attempt(import_file, source, destination, check)
                   for source, destination, check in files}
        results[paths.file_index.name] = results[paths.file_index_roots.name] = attempt(import_index, paths)
    finally:
        remove_temporaries(destinations)
    if not any(result.startswith(FAILED) for result in results.values()):
        engine.write_json(paths.import_marker, {"imported_at": time.time(), "files": results})
    return results


def remove_temporaries(destinations):
    for destination in destinations:
        destination.with_name(destination.name + TEMPORARY_SUFFIX).unlink(missing_ok=True)

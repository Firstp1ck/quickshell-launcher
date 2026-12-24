"""Tells when a helper has nothing left to do, also when no event says so.

A background job that finds nothing new ends without an event, so the trace cannot tell its end.
"""

from pathlib import Path
import time

IDLE_LIMIT = 15
STEP = 0.002


def sleeping_threads(pid):
    """Return how often each thread was switched out, or None if one is at work or a child process runs."""
    switches = {}
    try:
        for task in Path(f"/proc/{pid}/task").iterdir():
            status = dict(line.split(":", 1) for line in (task / "status").read_text().splitlines())
            if status["State"].split()[0] != "S" or (task / "children").read_text().strip():
                return None
            switches[task.name] = (status["voluntary_ctxt_switches"], status["nonvoluntary_ctxt_switches"])
    except (FileNotFoundError, ProcessLookupError):
        if not Path(f"/proc/{pid}").exists():
            raise RuntimeError(f"the helper {pid} ended") from None
        return None  # Only a thread ended.
    return switches


def wait_idle(pid, timeout=IDLE_LIMIT):
    """Return once every thread of the process waits and no child of it runs."""
    deadline = time.monotonic() + timeout
    before = None
    while True:
        # A thread with the same counts in two looks slept from one to the other. If that holds for all,
        # there was a moment between the looks at which all of them slept.
        now = sleeping_threads(pid)
        if now and now == before:
            return
        if time.monotonic() > deadline:
            raise TimeoutError(f"the background jobs of the helper {pid} did not end within {timeout} s")
        before = now
        time.sleep(STEP)

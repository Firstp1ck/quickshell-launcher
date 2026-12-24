"""Reads the trace file of a launcher (LAUNCHER_TRACE in docs/protocol.md) while it grows."""

import json
import time


class TraceReader:
    def __init__(self, path):
        self.path = path
        self.position = 0
        self.lines = []

    def read(self):
        """Add the lines written since the last call and return all."""
        if self.path.exists():
            with self.path.open("rb") as stream:
                stream.seek(self.position)
                data = stream.read()
            complete = data[:data.rfind(b"\n") + 1]  # The last line may still be on its way.
            self.position += len(complete)
            self.lines += map(json.loads, complete.splitlines())
        return self.lines

    def mark(self):
        """Return the present end, to look only at later lines."""
        return len(self.read())

    def find(self, since=0, **fields):
        return next((line for line in self.read()[since:]
                     if all(line.get(name) == value for name, value in fields.items())), None)

    def wait(self, since=0, problem="the trace is incomplete", timeout=15, **fields):
        """Return the first line after `since` with these fields; None as a value means the field is absent.

        At the deadline the error names the problem.
        """
        deadline = time.monotonic() + timeout
        while not (line := self.find(since, **fields)):
            if time.monotonic() > deadline:
                raise TimeoutError(f"{problem}: no trace line {fields}; last lines: {self.lines[-8:]}")
            time.sleep(0.002)
        return line

    def wait_quiet(self, seconds, timeout=15):
        """Return once no line was added for this long."""
        deadline = time.monotonic() + timeout
        count, since = self.mark(), time.monotonic()
        while time.monotonic() - since < seconds:
            if time.monotonic() > deadline:
                raise TimeoutError("the launcher does not come to rest")
            time.sleep(0.01)
            if self.mark() != count:
                count, since = len(self.lines), time.monotonic()


def milliseconds(begin, end):
    return (end["ts"] - (begin if isinstance(begin, int) else begin["ts"])) / 1e6

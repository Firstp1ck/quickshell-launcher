"""Optional timing trace of requests and events (LAUNCHER_TRACE in docs/protocol.md)."""

import json
import os
import sys
import time

from backend import engine, protocol


FIELDS = ("session", "gen", "mode")
MODES = {*engine.MODE_PLACEHOLDERS, *(f"convert:{category}" for category in engine.CONVERSION_CATEGORIES),
         *(f"quick:{group}" for group in engine.QUICK_ACTION_CATEGORIES)}


class Trace:
    """Appends one line per message, or does nothing when the variable is not set.

    A line names the message and where it belongs, never what the user typed or found.
    """

    def __init__(self, path=None):
        self.descriptor = None
        if path:
            try:
                self.descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC, 0o600)
            except OSError as error:
                self._give_up(error)

    def _give_up(self, error):
        # A trace is a measuring aid; losing it must not cost the user the launcher.
        self.descriptor = None
        print(f"Launcher trace: {error}", file=sys.stderr)

    def request(self, message):
        if self.descriptor is not None:
            self._write("op", message["op"], message, protocol.REQUESTS[message["op"]])

    def invalid_request(self):
        # Even the name of a request that failed validation could be arbitrary text.
        if self.descriptor is not None:
            self._write("op", "invalid", {}, {})

    def event(self, message):
        if self.descriptor is not None:
            defined = protocol.EVENTS[message["event"]]
            if message["event"] == "effect":
                defined = {**defined, **protocol.EFFECTS[message["effect"]]}
            self._write("event", message["event"], message, defined)

    def _write(self, key, name, message, defined):
        # Only fields the protocol defines for this message were validated; others can hold anything.
        line = {"ts": time.monotonic_ns(), "side": "helper", key: name,
                **{field: message[field] for field in FIELDS if field in defined}}
        # An unknown mode is a valid request, answered with an error row, and could be any text.
        if "mode" in line and line["mode"] not in MODES:
            line["mode"] = "other"
        if name == "rows":
            line["rows"] = len(message["rows"])
        try:
            # One write per line: QML appends to the same file.
            os.write(self.descriptor, json.dumps(line).encode() + b"\n")
        except OSError as error:
            self._give_up(error)

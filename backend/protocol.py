"""The messages of docs/protocol.md as data, their validation and their encoding."""

import json


VERSION = 1
LINE_LIMIT = 1024 * 1024  # Bytes of one request with its newline; far above any real one.
ROW_KINDS = {"submenu", "source", "refresh", "complete", "copy", "clipboard", "app", "path", "web",
             "repo", "action", "message"}
TONES = {"info", "warning", "error"}
KEYS = {"enter", "tab"}
TRACE_POINTS = {"shown", "visible", "rows", "painted", "hidden"}

# Field name to its type, or to the set of allowed strings.
REQUESTS = {
    "open": {"session": int},
    "query": {"session": int, "gen": int, "mode": str, "text": str},
    "activate": {"session": int, "gen": int, "row": int, "key": KEYS},
    "close": {"session": int},
    "trace": {"point": TRACE_POINTS, "session": int, "gen": int},
}
EFFECTS = {
    "mode": {"mode": str, "text": str, "placeholder": str, "back": str},
    "text": {"text": str},
    "close": {},
    "error": {"message": str},
    "none": {},
}
EVENTS = {
    "ready": {"protocol": int},
    "rows": {"session": int, "gen": int, "rows": list},
    "effect": {"session": int, "gen": int, "effect": set(EFFECTS)},
    "status": {"text": str, "tone": TONES},
    "changed": {"modes": list},
    "error": {"message": str},
}
TYPE_NAMES = {int: "an integer", str: "a string", list: "a list"}


class ProtocolError(ValueError):
    """A message that does not follow the protocol. The text never quotes a field's content."""


def check_fields(name, message, fields):
    for field, expected in fields.items():
        if field not in message:
            raise ProtocolError(f"{name}: missing field {field}")
        value = message[field]
        if isinstance(expected, set):
            if not isinstance(value, str) or value not in expected:
                raise ProtocolError(f"{name}: {field} must be one of {', '.join(sorted(expected))}")
        # An exact comparison, because True is an int for isinstance.
        elif type(value) is not expected:
            raise ProtocolError(f"{name}: {field} must be {TYPE_NAMES[expected]}")


def message_name(message, key, known, title):
    if not isinstance(message, dict):
        raise ProtocolError(f"{title} must be a JSON object")
    name = message.get(key)
    if not isinstance(name, str):
        raise ProtocolError(f"{title}: {key} must be a string")
    if name not in known:
        raise ProtocolError(f"Unknown {title.lower()}: {name[:80]}")
    return name


def validate_request(message):
    """Raise ProtocolError unless the value is a request QML may send. Unknown fields are allowed."""
    name = message_name(message, "op", REQUESTS, "Request")
    check_fields(name, message, REQUESTS[name])


def validate_row(row):
    if not isinstance(row, dict):
        raise ProtocolError("row must be a JSON object")
    check_fields("row", row, {"kind": ROW_KINDS, "title": str})
    check_fields("row", row, {field: expected for field, expected in
                              {"detail": str, "icon": str, "tone": TONES}.items() if field in row})
    for field, kind in (("icon", "app"), ("tone", "message")):
        if field in row and row["kind"] != kind:
            raise ProtocolError(f"row: {field} belongs to {kind} rows only")


def validate_event(message):
    """Raise ProtocolError unless the value is an event the helper may send. Unknown fields are allowed."""
    name = message_name(message, "event", EVENTS, "Event")
    check_fields(name, message, EVENTS[name])
    if name == "rows":
        if not message["rows"]:
            raise ProtocolError("rows: an empty result must be sent as one message row")
        for row in message["rows"]:
            validate_row(row)
    elif name == "effect":
        check_fields(f"effect {message['effect']}", message, EFFECTS[message["effect"]])
    elif name == "changed" and not all(isinstance(mode, str) for mode in message["modes"]):
        raise ProtocolError("changed: modes must hold strings")


def encode(message):
    """Return the message as one UTF-8 line; invalid Unicode, as in some file names, is replaced."""
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8", errors="replace") + b"\n"


def request_lines(stream):
    """Yield every newline-terminated line of a binary stream.

    A line above LINE_LIMIT is cut one byte after the limit, for decode_request to refuse.
    """
    while line := stream.readline(LINE_LIMIT + 1):
        if len(line) > LINE_LIMIT:
            rest = line
            while rest and not rest.endswith(b"\n"):
                rest = stream.readline(65536)
            if not rest:
                return
        elif not line.endswith(b"\n"):
            return  # The input ended within a request, which may look complete by chance.
        yield line


def decode_request(line):
    """Return the request of one line, or raise ProtocolError."""
    if len(line) > LINE_LIMIT:
        raise ProtocolError("Request is too long")
    try:
        message = json.loads(line)
    except (ValueError, RecursionError):
        raise ProtocolError("Request is not valid JSON") from None
    validate_request(message)
    return message

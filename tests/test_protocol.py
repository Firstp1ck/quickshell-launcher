import io
import json
import re

from backend import engine, protocol
from tests.support import PROJECT, LauncherTestCase


FIXTURES = sorted((PROJECT / "tests/fixtures/protocol").glob("*.json"))
REQUESTS = {
    "open": {"op": "open", "session": 1},
    "query": {"op": "query", "session": 1, "gen": 1, "mode": "files", "text": ""},
    "activate": {"op": "activate", "session": 1, "gen": 1, "row": 0, "key": "tab"},
    "close": {"op": "close", "session": 1},
    "trace": {"op": "trace", "point": "painted", "session": 1, "gen": 0},
}
EVENTS = {
    "ready": {"event": "ready", "protocol": 1},
    "rows": {"event": "rows", "session": 1, "gen": 0, "rows": [{"kind": "app", "title": "Editor"}]},
    "effect mode": {"event": "effect", "session": 1, "gen": 1, "effect": "mode", "mode": "files", "text": "",
                    "placeholder": "Search…", "back": "← Back"},
    "effect text": {"event": "effect", "session": 1, "gen": 1, "effect": "text", "text": "10 CHF"},
    "effect close": {"event": "effect", "session": 1, "gen": 1, "effect": "close"},
    "effect error": {"event": "effect", "session": 1, "gen": 1, "effect": "error", "message": "Gone"},
    "effect none": {"event": "effect", "session": 1, "gen": 1, "effect": "none"},
    "status": {"event": "status", "text": "", "tone": "info"},
    "changed": {"event": "changed", "modes": ["files"]},
    "error": {"event": "error", "message": "Unknown request: x"},
}


class ProtocolTestCase(LauncherTestCase):
    """Isolated as a whole, because the engine reads caches and histories as soon as it is built."""

    def assert_rejected(self, validate, message, reason):
        with self.assertRaisesRegex(protocol.ProtocolError, reason):
            validate(message)


class ContractTests(ProtocolTestCase):
    def test_every_example_of_the_document(self):
        examples = re.findall(r"```json\n(.*?)```", (PROJECT / "docs/protocol.md").read_text(), re.DOTALL)
        names = set()
        for example in examples:
            message = json.loads(example)
            with self.subTest(message):
                (protocol.validate_request if "op" in message else protocol.validate_event)(message)
            names.add(message.get("op") or message["event"])
        self.assertEqual(names, set(protocol.REQUESTS) | set(protocol.EVENTS))

    def test_every_message_of_the_fixtures(self):
        self.assertTrue(FIXTURES)
        for path in FIXTURES:
            for number, step in enumerate(json.loads(path.read_text())["steps"]):
                with self.subTest(path.name, step=number):
                    if "send" in step:
                        protocol.validate_request(step["send"])
                    if "receive" in step:
                        protocol.validate_event(step["receive"])


class ValidationTests(ProtocolTestCase):
    def test_every_field_is_required_and_typed(self):
        for messages, validate in ((REQUESTS, protocol.validate_request), (EVENTS, protocol.validate_event)):
            for name, message in messages.items():
                validate({**message, "unknown": [1]})
                for field in message:
                    with self.subTest(name, field=field):
                        self.assert_rejected(validate, {key: value for key, value in message.items() if key != field},
                                             field)
                        for wrong in (None, {}, 1.5, True):
                            self.assert_rejected(validate, {**message, field: wrong}, field)

    def test_values_outside_the_allowed_ones(self):
        self.assert_rejected(protocol.validate_request, {**REQUESTS["activate"], "key": "space"}, "enter, tab")
        self.assert_rejected(protocol.validate_request, {**REQUESTS["trace"], "point": "started"},
                             "hidden, painted, rows, shown, visible")
        self.assert_rejected(protocol.validate_request, {"op": "frobnicate"}, "^Unknown request: frobnicate$")
        self.assert_rejected(protocol.validate_event, {"event": "rows2"}, "^Unknown event: rows2$")
        self.assert_rejected(protocol.validate_event, {**EVENTS["effect none"], "effect": "explode"}, "effect must be")
        self.assert_rejected(protocol.validate_event, {**EVENTS["status"], "tone": "loud"}, "tone must be")
        self.assert_rejected(protocol.validate_event, {**EVENTS["changed"], "modes": [1]}, "modes")
        for value in ([], "open", None):
            self.assert_rejected(protocol.validate_request, value, "JSON object")

    def test_rows(self):
        def check(*rows):
            protocol.validate_event({**EVENTS["rows"], "rows": list(rows)})
        for kind in protocol.ROW_KINDS:
            check({"kind": kind, "title": "x", "detail": "y"})
        check({"kind": "app", "title": "x", "icon": "y"}, {"kind": "message", "title": "x", "tone": "warning"})
        for row, reason in (({"title": "x"}, "missing field kind"), ({"kind": "path"}, "missing field title"),
                            ({"kind": "folder", "title": "x"}, "kind must be"), ({"kind": "path", "title": 1}, "title"),
                            ({"kind": "path", "title": "x", "detail": None}, "detail"),
                            ({"kind": "path", "title": "x", "icon": "y"}, "icon belongs to app"),
                            ({"kind": "path", "title": "x", "tone": "info"}, "tone belongs to message"),
                            ({"kind": "message", "title": "x", "tone": "loud"}, "tone must be"), ("x", "JSON object")):
            with self.subTest(row=row):
                self.assert_rejected(lambda value: check(value), row, reason)
        self.assert_rejected(lambda _: check(), None, "empty result")

    def test_errors_do_not_quote_the_content_of_fields(self):
        for changes in ({"mode": ["secret"]}, {"gen": "secret"}):
            with self.assertRaises(protocol.ProtocolError) as caught:
                protocol.validate_request({**REQUESTS["query"], "text": "secret", **changes})
            self.assertNotIn("secret", str(caught.exception))

    def test_engine_rows_and_effects_have_a_place_in_the_protocol(self):
        search = engine.SearchEngine([("editor.desktop", "Editor", "", "")])
        effects = set()
        for mode, text in (("main", ""), ("web", ""), ("web", "x"), ("conversions", ""), ("convert:weight", ""),
                           ("quick-actions", ""), ("quick:session", ""),
                           ("conversions", "10 CHR to EUR"), ("conversions", "10 CHF to GBP")):
            for row in search.suggestions(text, mode=mode):
                self.assertIn(row.kind, protocol.ROW_KINDS)
                for key in protocol.KEYS:
                    with self.subTest(mode=mode, title=row.title, key=key):
                        decision = engine.decide(row, key, mode)
                        fields = {name: getattr(decision, name) for name in protocol.EFFECTS[decision.effect]}
                        protocol.validate_event({"event": "effect", "session": 1, "gen": 1,
                                                 "effect": decision.effect, **fields})
                        effects.add(decision.effect)
        # An error is only known once the action was tried.
        self.assertEqual(effects, set(protocol.EFFECTS) - {"error"})


class EncodingTests(ProtocolTestCase):
    def test_one_utf8_line(self):
        line = protocol.encode({"event": "status", "text": "a\nb\r\u2028 ← ü", "tone": "info"})
        self.assertEqual((line.count(b"\n"), line[-1:]), (1, b"\n"))
        self.assertNotIn(b"\r", line)
        self.assertEqual(json.loads(line)["text"], "a\nb\r\u2028 ← ü")

    def test_invalid_unicode_is_replaced(self):
        self.assertEqual(json.loads(protocol.encode({"title": "caf\udce9"})), {"title": "caf?"})

    def test_decoding_reports_what_is_wrong(self):
        self.assertEqual(protocol.decode_request(b'{"op":"open","session":3}\n'), {"op": "open", "session": 3})
        for line in (b"\n", b"{", b"\xff\n", b"[" * 100_000):
            self.assert_rejected(protocol.decode_request, line, "not valid JSON")


class LineTests(ProtocolTestCase):
    def lines(self, data):
        return list(protocol.request_lines(io.BytesIO(data)))

    def test_an_unterminated_last_line_is_dropped(self):
        self.assertEqual(self.lines(b'{"a":1}\n\n{"b":2}'), [b'{"a":1}\n', b"\n"])

    def test_a_line_above_the_limit_is_cut_and_refused(self):
        def request(length):
            line = protocol.encode({"op": "open", "session": 1, "unknown": ""})
            return line.replace(b'""', b'"' + b"x" * (length - len(line)) + b'"')
        limit = protocol.LINE_LIMIT
        for length, kept in ((limit, limit), (limit + 1, limit + 1), (limit + 2, limit + 1), (5 * limit, limit + 1)):
            with self.subTest(length=length):
                line, following = self.lines(request(length) + b"next\n")
                self.assertEqual((len(line), following), (kept, b"next\n"))
                if length > limit:
                    self.assert_rejected(protocol.decode_request, line, "^Request is too long$")
                else:
                    self.assertEqual(protocol.decode_request(line)["session"], 1)
        self.assertEqual(self.lines(b"x" * (2 * limit)), [])

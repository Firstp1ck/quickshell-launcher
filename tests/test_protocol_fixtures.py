"""The recorded sequences of the interface tests hold only what the helper can send, in an order it can have."""

import json

from tests.test_protocol import FIXTURES, ProtocolTestCase

ALWAYS = {"message": {"none"}, "submenu": {"mode"}, "source": {"mode"}, "refresh": {"text"}, "complete": {"text"}}
# The other kinds. With Tab, the rows of some kinds always have a completion and those of the rest never.
ENTER = {"close", "error"}
TAB = {**dict.fromkeys(("app", "path", "copy"), {"text"}),
       **dict.fromkeys(("web", "clipboard", "repo", "action"), {"none"})}


def problems(steps):
    """Return what the helper of the protocol could not have done."""
    found = []
    ready, opened, newest, asked, rows, pending = True, None, None, set(), {}, []

    for number, step in enumerate(steps):
        def problem(text):
            found.append(f"step {number}: {text}")
        if step.get("do") == "helper-stopped":
            ready, opened, newest, asked, rows, pending = False, None, None, set(), {}, []
        elif step.get("do") == "helper-started" and not ready:
            problem("the helper is used before `ready`")
        elif message := step.get("send"):
            place = message.get("session"), message.get("gen", 0)
            if not ready:
                problem("a request before `ready`")
            if message["op"] == "open":
                opened, newest = message["session"], 0
                asked.add(place)
            elif message["op"] == "query":
                if message["session"] != opened:
                    problem("a query without its `open`")
                newest = message["gen"]
                asked.add(place)
            elif message["op"] == "activate":
                pending.append(message)
            elif message["op"] == "close":
                opened = None
        elif message := step.get("receive"):
            place = message.get("session"), message.get("gen")
            if message["event"] == "ready":
                if ready and number > 1:
                    problem("a second `ready`")
                ready = True
            elif not ready:
                problem("an event before `ready`")
            elif message["event"] == "rows":
                if place not in asked:
                    problem("rows nobody asked for")
                rows[place] = message["rows"]
            elif message["event"] == "effect":
                request = next((each for each in pending if (each["session"], each["gen"]) == place), None)
                if not request:
                    problem("an effect without its activation")
                    continue
                pending.remove(request)
                current = place == (opened, newest) and request["row"] < len(rows.get(place, ()))
                kind = rows[place][request["row"]]["kind"] if current else "message"
                allowed = ALWAYS.get(kind) or (ENTER if request["key"] == "enter" else TAB[kind])
                if message["effect"] not in allowed:
                    problem(f"{request['key']} on {kind} cannot give {message['effect']}")
    return found


class FixtureTests(ProtocolTestCase):
    def test_the_helper_can_send_every_sequence(self):
        self.assertTrue(FIXTURES)
        for path in FIXTURES:
            with self.subTest(path.name):
                self.assertEqual(problems(json.loads(path.read_text())["steps"]), [])

    def test_impossible_sequences_are_found(self):
        def answer(key, kind, effect):
            return [{"send": {"op": "open", "session": 1}},
                    {"receive": {"event": "rows", "session": 1, "gen": 0, "rows": [{"kind": kind, "title": "x"}]}},
                    {"send": {"op": "activate", "session": 1, "gen": 0, "row": 0, "key": key}},
                    {"receive": {"event": "effect", "session": 1, "gen": 0, "effect": effect}}]
        self.assertEqual(problems(answer("enter", "app", "close")), [])
        restart = [{"do": "helper-stopped"}, {"receive": {"event": "ready", "protocol": 1}}, {"do": "helper-started"},
                   {"send": {"op": "open", "session": 1}}]
        self.assertEqual(problems(restart), [])
        for steps, reason in ((answer("enter", "app", "none"), "enter on app cannot give none"),
                              (answer("tab", "app", "none"), "tab on app cannot give none"),
                              (answer("tab", "web", "text"), "tab on web cannot give text"),
                              ([restart[0], *restart[2:], restart[1]], "a request before `ready`"),
                              (answer("enter", "app", "close")[2:], "rows|cannot give close"),
                              ([{"receive": {"event": "rows", "session": 1, "gen": 4, "rows": []}}], "nobody asked")):
            with self.subTest(reason):
                self.assertRegex("\n".join(problems(steps)), reason)

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import termios
import time

from backend import engine, protocol
from tests.support import (PROJECT, STUBBORN_PROGRAM, clipboard_database, desktop_entry, file_index, needs_qalc,
                           rate_cache, rate_source, read_line, wait_until, write_executable, write_text)
from tests.support.helper import HelperProcess, HelperTestCase, is_running


MENUS = ["Find files and directories", "Search the web", "Convert currencies and units", "Calculate",
         "Clipboard history", "Repositories", "Quick actions"]
RATE_MODES = ["conversions", "convert:", "calculator"]
OFFLINE = {"text": "Offline · using cached rates; connect and press Enter/Tab to retry missing rates", "tone": "warning"}
NONE = {"effect": "none"}
CLOSE = {"effect": "close"}
# Keeps writing to the output it got, and keeps that output open.
NOISY_PROGRAM = f"""#!{sys.executable} -B
import os, sys, time
def noise():
    for stream in (1, 2):
        try:
            os.write(stream, b'not a protocol line\\n')
        except OSError:
            pass
noise()
name = os.environ['FAKE_CAPTURE'] + '/noisy'
with open(name + '.new', 'w') as output:
    output.write(str(os.getpid()))
os.rename(name + '.new', name)
deadline = time.monotonic() + 20
while time.monotonic() < deadline:
    noise()
    time.sleep(0.05)
"""
# Like wl-copy: takes the text, leaves a process behind that serves it, and returns.
SERVING_COPY = NOISY_PROGRAM.replace("noise()\nname", """
with open(os.environ['FAKE_CAPTURE'] + '/copied', 'wb') as output:
    output.write(sys.stdin.buffer.read())
if os.fork():
    os._exit(0)
name""")


def titles(rows):
    return [row["title"] for row in rows]


def index_of(rows, **fields):
    return next(index for index, row in enumerate(rows)
                if all(row.get(name) == value for name, value in fields.items()))


FRESH_OPENING = """
import os, time
from backend.actions import actions_from_environment
from backend.helper import EventStream, Helper, Trace
trace = Trace()
helper = Helper(EventStream(1, trace), trace, actions_from_environment())
helper.start()
helper.open({"op": "open", "session": 1})
rates = helper.workers["rates"]
rates.finish(time.monotonic() + 10)
os._exit(rates.thread.is_alive())
"""


# The gate keeps the helper's own first look at the index back, until another process has built it.
INDEX_BUILT_ELSEWHERE = """
import os, sys, threading, time
from pathlib import Path
from backend import helper as module
from backend.actions import actions_from_environment
from backend.helper import EventStream, Helper, Trace
from tests.support import file_index
trace = Trace()
helper = Helper(EventStream(1, trace), trace, actions_from_environment())
helper.start()
gate = threading.Event()
helper.workers["index"].submit(gate.wait, 10)
home, cache, moment = (*map(Path, sys.argv[1:3]), sys.argv[3])
built = lambda: file_index(cache, [home / "report.txt"], [home])
if moment == "between the two files":
    (cache / "files.index").write_bytes(b"")
helper.open({"op": "open", "session": 1})
if moment == "during the search":
    search = helper.search.suggestions
    def suggestions(*arguments):
        rows = search(*arguments)
        built()
        gate.set()
        helper.workers["index"].finish(time.monotonic() + 10)
        return rows
    helper.search.suggestions = suggestions
if moment == "before the next opening":
    signature, looked, resume = module.index_signature, threading.Event(), threading.Event()
    def slow_signature():
        result = signature()
        if threading.current_thread().name == "query":
            looked.set()
            resume.wait(10)
        return result
    module.index_signature = slow_signature
if moment != "no query":
    helper.query({"op": "query", "session": 1, "gen": 1, "mode": "files", "text": "report"})
if moment == "before the next opening":
    assert looked.wait(10)
    built()
    helper.open({"op": "open", "session": 2})
    resume.set()
helper.workers["query"].finish(time.monotonic() + 10)
if moment == "all but the roots":
    (cache / "files.index").write_bytes(os.fsencode(home / "report-new.txt") + b"\\0")
if moment in ("after the answer", "between the two files"):
    built()
gate.set()
helper.workers["index"].finish(time.monotonic() + 10)
os._exit(helper.workers["index"].thread.is_alive())
"""


LOST_INDEX = """
import os, sys, threading, time
from pathlib import Path
from backend import helper as module
from backend.actions import actions_from_environment
from backend.helper import EventStream, Helper, Trace
trace = Trace()
helper = Helper(EventStream(1, trace), trace, actions_from_environment())
helper.start()
def ask(generation):
    helper.query({"op": "query", "session": 1, "gen": generation, "mode": "files", "text": "reporttxt"})
    reached("query")
def reached(worker):
    done = threading.Event()
    helper.workers[worker].submit(done.set)
    assert done.wait(10)
"""


# The opening finds the index in order, and it vanishes before that job has ended.
LOST_BEHIND_THE_LOOK = LOST_INDEX + """
look, looked, resume = module.engine.index_needs_refresh, threading.Event(), threading.Event()
def slow_look():
    result = look()
    looked.set()
    assert resume.wait(10)
    return result
module.engine.index_needs_refresh = slow_look
helper.open({"op": "open", "session": 1})
assert looked.wait(10)
(Path(sys.argv[1]) / "files.index").unlink()
ask(1)
module.engine.index_needs_refresh = look
resume.set()
reached("index")
build, gate = module.engine.refresh_file_index, threading.Event()
def held_build(cancelled):
    assert gate.wait(10)
    return build(cancelled)
module.engine.refresh_file_index = held_build
ask(2)
gate.set()
reached("index")
ask(3)
os._exit(0)
"""


# The caller holds the lock of the index, as another process that builds it does.
SHORT_WAIT = LOST_INDEX + """
module.INDEX_WAIT_LIMIT = 1
helper.open({"op": "open", "session": 1})
ask(1)
reached("index")
ask(2)
os._exit(0)
"""


FAILURE_AFTER_THE_CLOSE = LOST_INDEX + """
helper.open({"op": "open", "session": 1})
reached("index")
(Path(sys.argv[1]) / "files.index").unlink()
gate = threading.Event()
def failing_build(cancelled):
    assert gate.wait(10)
    raise ValueError("no build")
module.engine.refresh_file_index = failing_build
ask(1)
helper.close({"op": "close", "session": 1})
gate.set()
reached("index")
os._exit(0)
"""


# A close waits for the lock, so the point behind it is handled only after the release.
HELD_LOCK = """
import os, threading, time
from backend.actions import actions_from_environment
from backend.helper import EventStream, Helper, Trace, read_requests, serve
from queue import SimpleQueue
trace = Trace(os.environ["LAUNCHER_TRACE"])
helper = Helper(EventStream(1, trace), trace, actions_from_environment())
requests, writer = os.pipe()
lines, ended = SimpleQueue(), SimpleQueue()
with helper.lock:
    threading.Thread(target=read_requests, args=(requests, lines, ended), daemon=True).start()
    threading.Thread(target=serve, args=(helper, lines, ended), daemon=True).start()
    os.write(writer, b'{"op": "close", "session": 1}\\n{"op": "trace", "point": "hidden", "session": 1, "gen": 0}\\n')
    time.sleep(1)
    with open(os.environ["FAKE_CAPTURE"] + "/released", "w") as output:
        output.write(str(time.monotonic_ns()))
os.close(writer)
ended.get(timeout=10)
assert ended.get(timeout=10) == 0
os._exit(0)
"""


# Looks through every object of the process for a text, while the activation still waits in the queue.
QUEUED_CLIPBOARD = """
import gc, os, sys, threading, time
from backend.actions import actions_from_environment
from backend.helper import EventStream, Helper, Trace
wanted = bytes.fromhex(sys.argv[1])  # Not as text, or the search would find itself.
trace = Trace()
helper = Helper(EventStream(1, trace), trace, actions_from_environment())
helper.start()
gate = threading.Event()
helper.workers["actions"].submit(gate.wait, 10)
def remaining():
    gc.collect()
    found = 0
    for item in gc.get_objects():
        found += sum(isinstance(part, str) and wanted in part.encode(errors="replace") for part in gc.get_referents(item))
    return found
helper.open({"op": "open", "session": 1})
helper.query({"op": "query", "session": 1, "gen": 1, "mode": "clipboard", "text": ""})
helper.workers["query"].finish(time.monotonic() + 10)
before = remaining()
helper.activate({"op": "activate", "session": 1, "gen": 1, "row": 0, "key": "enter"})
helper.close({"op": "close", "session": 1})
print(before > 0, remaining(), file=sys.stderr)
gate.set()
helper.workers["actions"].finish(time.monotonic() + 10)
os._exit(helper.workers["actions"].thread.is_alive())
"""


# The gate keeps the quick action back until everything that happens before it has been handled.
QUICK_ACTION_WAIT = """
import os, sys, threading, time
from backend import helper as module
from backend.actions import actions_from_environment
from backend.helper import EventStream, Helper, Trace
moment, module.HIDE_LIMIT = sys.argv[1], float(sys.argv[2])
trace = Trace()
helper = Helper(EventStream(1, trace), trace, actions_from_environment())
helper.start()
gate = threading.Event()
helper.workers["actions"].submit(gate.wait, 10)
helper.open({"op": "open", "session": 1})
helper.query({"op": "query", "session": 1, "gen": 1, "mode": "quick:audio", "text": ""})
helper.workers["query"].finish(time.monotonic() + 10)
helper.activate({"op": "activate", "session": 1, "gen": 1, "row": 0, "key": "enter"})
if moment == "closed":
    helper.close({"op": "close", "session": 1})
elif moment == "replaced":
    helper.open({"op": "open", "session": 2})
elif moment == "another closed":
    helper.close({"op": "close", "session": 2})
elif moment == "opened again":
    helper.open({"op": "open", "session": 1})
gate.set()
helper.workers["actions"].finish(time.monotonic() + 10)
os._exit(helper.workers["actions"].thread.is_alive() or len(helper.activations))
"""


class QuietTestCase(HelperTestCase):
    """Fresh caches, so that opening finds nothing to refresh and only asked events arrive."""

    def setUp(self):
        super().setUp()
        self.provide_quick_actions()
        self.provide_qalc()
        self.store_rates()
        self.report = write_text(self.home / "report.txt", "")
        file_index(self.cache, [self.report, self.home / "reports-old"], [self.home])

    def store_rates(self, codes=engine.CURRENCIES, **changes):
        write_text(self.cache / "exchange-rates.json", json.dumps(rate_cache(codes, **changes)))

    def store_repositories(self, *paths):
        write_text(self.cache / "repositories.json", json.dumps({"paths": [str(path) for path in paths]}))

    def scan_root(self):
        # The scan leaves out paths with a part named tmp, so the usual temporary directory is no use.
        directory = tempfile.TemporaryDirectory(prefix=".repository-test-", dir=PROJECT)
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        if not engine.repository_path_allowed(str(root)):
            self.skipTest(f"the checkout is below a directory that the repository scan excludes: {root}")
        os.environ["LAUNCHER_REPO_ROOT"] = str(root)
        return root

    def usage(self):
        path = self.state / "submenu-usage.json"
        return json.loads(path.read_text()) if path.exists() else {}


class StartTests(QuietTestCase):
    def test_ready_is_the_only_line_before_a_request(self):
        helper = self.start()
        helper.fence()
        self.assertEqual(helper.events, [{"event": "ready", "protocol": 1},
                                         {"event": "error", "message": "Unknown request: fence"}])

    def test_no_child_can_inherit_a_protocol_descriptor(self):
        helper = self.start()
        directory = Path(f"/proc/{helper.process.pid}")
        targets = {path.name: os.readlink(path) for path in (directory / "fd").iterdir()}
        self.assertEqual((targets["0"], targets["1"]), ("/dev/null", "/dev/null"))
        pipes = {os.readlink(f"/proc/self/fd/{pipe.fileno()}") for pipe in (helper.process.stdin, helper.process.stdout)}
        copies = [number for number, target in targets.items() if target in pipes]
        self.assertEqual(len(copies), 2)
        for number in copies:
            flags = re.search(r"^flags:\s*(\d+)", (directory / "fdinfo" / number).read_text(), re.MULTILINE)
            self.assertTrue(int(flags[1], 8) & os.O_CLOEXEC, targets[number])

    def test_helper_has_its_own_session_and_works_in_the_home_directory(self):
        helper = self.start()
        self.assertEqual(os.getsid(helper.process.pid), helper.process.pid)
        self.assertEqual(os.readlink(f"/proc/{helper.process.pid}/cwd"), str(self.home))

    def test_open_answers_with_the_menus_and_then_the_applications(self):
        desktop_entry(self.system, "z", title="Zz Editor", extra="Exec=true\nComment=Edits text\nIcon=zz-icon\n")
        desktop_entry(self.system, "a", title="Aa Player")
        rows = self.start().open()
        self.assertEqual(titles(rows[:7]), MENUS)
        self.assertEqual([row["kind"] for row in rows], ["submenu"] * 7 + ["app"] * (len(rows) - 7))
        own = [row for row in rows if row["title"] in ("Zz Editor", "Aa Player")]
        self.assertEqual(own, [{"kind": "app", "title": "Aa Player"},
                               {"kind": "app", "title": "Zz Editor", "detail": "Edits text", "icon": "zz-icon"}])

    def test_new_desktop_entries_are_announced_after_an_opening(self):
        desktop_entry(self.system, "old", title="Old Program")
        helper = self.start()
        self.assertNotIn("New Program", titles(helper.open()))
        desktop_entry(self.system, "new", title="New Program")

        def announced():
            # GLib notices a new file with a delay of up to two seconds.
            helper.open()
            helper.fence()
            return any(event["event"] == "changed" for event in helper.events)
        wait_until(announced, timeout=10)
        self.assertEqual(helper.wait(event="changed"), {"event": "changed", "modes": ["main"]})
        self.assertIn("New Program", titles(helper.query("main")))

    def hold_start(self):
        """Start a helper that waits for the import lock; return it and the lock."""
        self.state.mkdir(parents=True, exist_ok=True)
        lock = (self.state / "import.lock").open("w")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)
        helper = HelperProcess(self.stderr)
        self.helpers.append(helper)
        opened = str(self.state / "import.lock")
        wait_until(lambda: opened in self.open_files(helper.process.pid), message="the helper does not wait")
        return helper, lock

    @staticmethod
    def open_files(pid):
        targets = []
        for path in Path(f"/proc/{pid}/fd").iterdir():
            try:
                targets.append(os.readlink(path))
            except OSError:
                continue  # Closed since the directory was read.
        return targets

    def test_end_of_input_ends_a_helper_whose_start_still_waits(self):
        helper, _ = self.hold_start()
        helper.process.stdin.close()
        status, seconds = helper.finish()
        self.assertEqual(status, 0)
        self.assertLess(seconds, 2)
        self.assertEqual(helper.events, [])

    def test_requests_received_during_the_start_are_handled_in_order_afterwards(self):
        helper, lock = self.hold_start()
        helper.send("open", session=1)
        helper.send("first")
        helper.send("second")
        self.assertEqual(helper.events, [])
        lock.close()
        helper.wait(event="error", message="Unknown request: second")
        self.assertEqual([event.get("message", event["event"]) for event in helper.events],
                         ["ready", "rows", "Unknown request: first", "Unknown request: second"])

    def test_malformed_action_adapter_ends_the_start(self):
        os.environ["LAUNCHER_ACTIONS"] = "live"
        result = subprocess.run([sys.executable, "-B", "-m", "backend.helper"], cwd=PROJECT, input=b"",
                                capture_output=True, timeout=10)
        self.assertEqual((result.returncode, result.stdout), (2, b""))
        self.assertIn(b"LAUNCHER_ACTIONS must be record:<file>", result.stderr)

    def test_wofi_histories_are_imported_and_a_failed_import_is_only_reported(self):
        write_text(self.wofi_state / "submenu-usage.json", json.dumps({"calculator": 5}))
        self.assertEqual(self.start().open()[0]["title"], "Calculate")

        write_text(self.state / "import.json", "damaged")
        self.assertEqual(titles(self.start().open())[0], "Calculate")
        self.assertIn("Launcher import: ", self.stderr.read_text())


class QueryTests(QuietTestCase):
    def test_every_mode(self):
        desktop_entry(self.system, "probe", title="Zebra Probe")
        clipboard_database(self.home / ".clipboard.sqlite", ["first note", "second note"])
        self.store_repositories("/opt/alpha", "/opt/beta")
        helper = self.start()
        helper.open()
        self.assertEqual(helper.query("main", "zebrap")[0], {"kind": "app", "title": "Zebra Probe"})
        self.assertEqual(helper.query("files", "reptxt"),
                         [{"kind": "path", "title": "File: report.txt", "detail": str(self.report)}])
        self.assertEqual(helper.query("web", "two words"), [{"kind": "web", "title": "Search the web: two words"}])
        self.assertEqual(helper.query("calculator", "6*10"), [{"kind": "copy", "title": "= 60", "detail": "6*10"}])
        self.assertEqual(helper.query("clipboard"), [{"kind": "clipboard", "title": "second note"},
                                                     {"kind": "clipboard", "title": "first note"}])
        self.assertEqual(titles(helper.query("clipboard", "first")), ["first note"])
        self.assertEqual(helper.query("repos", "beta")[0], {"kind": "repo", "title": "/opt/beta", "detail": "/opt/beta"})
        self.assertEqual(helper.query("quick-actions", "suspend")[0],
                         {"kind": "action", "title": "Suspend", "detail": "Put the system to sleep"})
        self.assertEqual(titles(helper.query("quick:audio")), ["Mute/unmute speakers", "Mute/unmute microphone"])
        self.assertEqual(titles(helper.query("conversions"))[:3], ["Currency", "Weight", "Length"])
        # 10 / 0.95, the rate of the support data.
        self.assertEqual(helper.query("conversions", "10 CHF to EUR")[0]["title"], "EUR — Euro: 10.53 EUR")

    @needs_qalc
    def test_unit_conversion(self):
        helper = self.start()
        helper.open()
        self.assertEqual(helper.query("convert:length", "1 km to m")[0]["title"], "m — Metre: 1000 m")

    def test_no_match_is_one_message_row(self):
        helper = self.start()
        helper.open()
        self.assertEqual(helper.query("main", "qqxxqqxx"), [{"kind": "message", "title": "No fuzzy matches"}])

    def test_file_names_that_are_not_unicode_are_shown_and_still_open(self):
        name = os.path.join(os.fsencode(self.home), b"caf\xe9.txt")
        with open(name, "wb"):
            pass
        write_text(self.state / "path-history.json", json.dumps({os.fsdecode(name): 1}))
        helper = self.start()
        helper.open()
        self.assertEqual(helper.query("files")[0]["title"], "File: caf?.txt")
        self.assertEqual(helper.activate(0), CLOSE)
        self.assertEqual(self.intents()[0]["argv"], ["xdg-open", os.fsdecode(name)])

    def test_queries_of_closed_and_older_sessions_are_ignored(self):
        helper = self.start()
        helper.send("query", session=1, gen=1, mode="web", text="before any opening")
        helper.open()
        helper.open()
        helper.send("query", session=1, gen=1, mode="web", text="older")
        self.assertEqual(titles(helper.query("web", "current")), ["Search the web: current"])
        helper.send("query", session=2, gen=1, mode="web", text="same generation again")
        helper.close()
        helper.send("query", session=2, gen=2, mode="web", text="closed")
        helper.open()
        helper.query("web", "fence")  # Queries are answered in order, so nothing can follow.
        self.assertEqual([titles(event["rows"])[0] for event in helper.events
                          if event["event"] == "rows" and event["gen"]],
                         ["Search the web: current", "Search the web: fence"])

    def test_superseded_query_is_never_answered_and_its_child_ends(self):
        self.hold("slow")
        desktop_entry(self.system, "probe", title="Zebra Probe")
        helper = self.start()
        helper.open()
        helper.send_query("main", "slow")
        child = self.wait_held("fzf", "slow")
        # The engine ends a search by itself after three seconds; a cancellation has to be faster.
        begin = time.monotonic()
        self.assertEqual(helper.query("main", "zebra")[0]["title"], "Zebra Probe")
        self.assertFalse(is_running(child))
        self.assertLess(time.monotonic() - begin, 1)
        helper.send_query("main", "slow")
        child = self.wait_held("fzf", "slow", count=2)
        helper.close()
        wait_until(lambda: not is_running(child), timeout=1, message="closing did not end the search")
        helper.open()
        helper.query("web", "fence")
        answered = [(event["session"], event["gen"]) for event in helper.events if event["event"] == "rows"]
        self.assertEqual(answered, [(1, 0), (1, 2), (2, 0), (2, 1)])

    def test_failing_query_is_one_error_row_and_the_helper_goes_on(self):
        helper = self.start()
        helper.open()
        self.assertEqual(helper.query("nowhere", "x"),
                         [{"kind": "message", "title": "Search unavailable",
                           "detail": "Unknown launcher mode: nowhere", "tone": "error"}])
        self.assertEqual(titles(helper.query("web", "x")), ["Search the web: x"])


class RequestTests(QuietTestCase):
    def test_requests_that_cannot_be_understood(self):
        helper = self.start()
        helper.open()
        for line, message in ((b"{not json\n", "Request is not valid JSON"),
                              (b"\xff\xfe\n", "Request is not valid JSON"),
                              (b"[1]\n", "Request must be a JSON object"),
                              (b'{"op": "frobnicate"}\n', "Unknown request: frobnicate"),
                              (b'{"op": "query", "session": 1, "gen": 1, "mode": "web"}\n', "query: missing field text"),
                              (b'{"op": "open", "session": "2"}\n', "open: session must be an integer")):
            with self.subTest(line=line):
                since = len(helper.events)
                helper.write(line)
                self.assertEqual(helper.wait(since), {"event": "error", "message": message})
        self.assertEqual(titles(helper.query("web", "still here")), ["Search the web: still here"])

    def test_oversized_request_is_refused_once_and_the_next_one_answered(self):
        helper = self.start()
        helper.open()
        since = len(helper.events)
        helper.send("query", session=1, gen=1, mode="web", text="x" * (3 * protocol.LINE_LIMIT))
        self.assertEqual(titles(helper.query("web", "still here")), ["Search the web: still here"])
        self.assertEqual([event["event"] for event in helper.events[since:]], ["error", "rows"])
        self.assertEqual(helper.events[since], {"event": "error", "message": "Request is too long"})

    def test_only_a_terminated_request_is_carried_out_at_the_end_of_input(self):
        desktop_entry(self.system, "probe", title="Zebra Probe")
        for ending, count in ((b"", 0), (b"\n", 1)):
            with self.subTest(ending=ending):
                helper = self.start()
                row = index_of(helper.open(), title="Zebra Probe")
                # The openings keep the helper busy, so the input ends before the activation's turn.
                requests = [{"op": "open", "session": session} for session in range(2, 302)]
                requests.append({"op": "activate", "session": 301, "gen": 0, "row": row, "key": "enter"})
                helper.write("\n".join(map(json.dumps, requests)).encode() + ending)
                helper.process.stdin.close()
                self.assertEqual(helper.finish()[0], 0)
                self.assertEqual(len(self.intents()), count)


class ActivationGuardTests(QuietTestCase):
    def test_everything_but_a_shown_row_of_the_newest_generation_gives_none(self):
        self.hold("slow")
        desktop_entry(self.system, "probe", title="Zebra Probe")
        helper = self.start()
        helper.open()
        count = len(helper.query("web", "words"))
        self.assertEqual(count, 1)
        for changes in ({"session": 2}, {"session": 0}, {"gen": 0}, {"gen": 2}, {"row": 1}, {"row": -1}):
            with self.subTest(changes):
                self.assertEqual(helper.activate(**{"row": 0, **changes}), NONE)
        self.assertEqual(helper.query("web")[0]["kind"], "message")
        self.assertEqual((helper.activate(0), helper.activate(0, "tab")), (NONE, NONE))

        helper.query("web", "words")
        helper.send_query("main", "slow")
        self.wait_held("fzf", "slow")
        self.assertEqual(helper.activate(0), NONE)  # Not answered yet.
        self.assertEqual(helper.activate(0, gen=helper.gen - 1), NONE)

        helper.query("web", "words")
        helper.close()
        self.assertEqual(helper.activate(0), NONE)
        self.assertEqual(self.intents(), [])
        self.assertEqual(self.usage(), {})


class ActivationTests(QuietTestCase):
    def intent(self):
        """Return the newest recorded intent without its time."""
        return {name: value for name, value in self.intents()[-1].items() if name != "ts"}

    def test_menus_and_sources_open_with_both_keys_and_count_as_used(self):
        helper = self.start()
        cases = (
            ("main", "", "Calculate", "calculator", "", "Calculate: 6*10 · sqrt(81)…", "← Back", {"calculator"}),
            ("conversions", "10", "Currency", "convert:currency", "10 ",
             "Currency: select a source, or type an amount and unit…", "← Conversions",
             {"convert:currency", "conversions"}),
            ("quick-actions", "", "Audio", "quick:audio", "", "Audio: search actions…", "← Quick Actions",
             {"quick:audio", "quick-actions"}),
            ("conversions", "2 swiss", "CHF — Swiss franc", "convert:currency", "2 CHF to ",
             "Currency: select a source, or type an amount and unit…", "← Conversions",
             {"convert:currency", "conversions"}),
        )
        for mode, text, title, target, completion, placeholder, back, used in cases:
            for key in ("enter", "tab"):
                with self.subTest(title=title, key=key):
                    (self.state / "submenu-usage.json").unlink(missing_ok=True)
                    helper.open()
                    rows = helper.query(mode, text)
                    self.assertEqual(helper.activate(index_of(rows, title=title), key),
                                     {"effect": "mode", "mode": target, "text": completion,
                                      "placeholder": placeholder, "back": back})
                    before = self.usage()
                    self.assertEqual(set(before), used)
                    # Going back is only a query for the earlier mode.
                    helper.query(target, completion)
                    helper.query(mode, text)
                    self.assertEqual(self.usage(), before)
        self.assertEqual(self.intents(), [])

    def test_activation_of_the_first_rows(self):
        helper = self.start()
        helper.open()
        self.assertEqual(helper.activate(3)["mode"], "calculator")

    def test_completions_only_fill_the_field(self):
        helper = self.start()
        helper.open()
        for key in ("enter", "tab"):
            row = index_of(helper.query("conversions", "10 CHR to EUR"), title="10 CHF to EUR", kind="complete")
            self.assertEqual(helper.activate(row, key), {"effect": "text", "text": "10 CHF to EUR"})
        self.assertEqual(self.intents(), [])

    def test_rows_with_an_action(self):
        desktop_entry(self.system, "probe", title="Zebra Probe")
        clipboard_database(self.home / ".clipboard.sqlite", ["copied text"])
        repository = self.root / "repos/project"
        (repository / ".git").mkdir(parents=True)
        self.store_repositories("/opt/unused")
        directory = self.home / "folder"
        directory.mkdir()
        file_index(self.cache, [self.report, directory], [self.home])

        def digest(text):
            return {"action": "copy", "argv": ["wl-copy", "--type", "text/plain"], "length": len(text.encode()),
                    "sha256": hashlib.sha256(text.encode()).hexdigest()}
        history = self.state / "path-history.json"

        def recorded():
            return len(self.intents()), history.read_text() if history.exists() else None
        cases = (
            ("main", "zebra", "Zebra Probe", {"action": "start-application", "id": "probe.desktop"}),
            ("calculator", "6*10", None, digest("60")),
            ("clipboard", "", None, digest("copied text")),
            ("files", "report", str(self.report),
             {"action": "open-path", "argv": ["xdg-open", str(self.report)]}),
            ("files", "folder", str(directory), {"action": "open-path", "argv": ["xdg-open", str(directory)]}),
            ("web", "a & b", None,
             {"action": "web-search", "argv": ["xdg-open", "https://duckduckgo.com/?q=a+%26+b"]}),
        )
        helper = self.start()
        helper.open()
        for mode, text, completion, intent in cases:
            with self.subTest(mode=mode, text=text):
                helper.query(mode, text)
                expected = {"effect": "text", "text": completion or text}
                before = recorded()
                self.assertEqual(helper.activate(0, "tab"), NONE if mode in ("clipboard", "web") else expected)
                self.assertEqual(recorded(), before)
                self.assertEqual(helper.activate(0), CLOSE)
                self.assertEqual((len(self.intents()), self.intent()), (before[0] + 1, intent))
        self.assertEqual(set(json.loads(history.read_text())),
                         {str(self.report), str(directory)})

    def test_repository(self):
        root = self.scan_root()
        repository = root / "project"
        (repository / ".git").mkdir(parents=True)
        self.store_repositories(repository)
        self.fake_programs("kitty", "nvim")
        helper = self.start()
        helper.open()
        helper.query("repos", "project")
        self.assertEqual(helper.activate(0, "tab"), NONE)
        self.assertEqual(helper.activate(0), CLOSE)
        self.assertEqual(self.intent(), {"action": "open-repository", "path": str(repository),
                                         "argv": ["kitty", "-e", "nvim", "."]})
        (repository / ".git").rmdir()
        self.assertEqual(helper.activate(0), {"effect": "error",
                                              "message": "This repository no longer exists; reopen to refresh"})
        self.assertEqual(len(self.intents()), 1)

    def test_vanished_targets_keep_the_window_open_and_record_nothing(self):
        clipboard = clipboard_database(self.home / ".clipboard.sqlite", ["old"])
        helper = self.start()
        helper.open()
        helper.query("files", "report.txt")
        self.report.unlink()
        self.assertEqual(helper.activate(0), {"effect": "error", "message":
                                              "This path no longer exists and is no longer suggested"})
        helper.query("clipboard")
        clipboard.unlink()
        clipboard_database(clipboard, [])
        self.assertEqual(helper.activate(0), {"effect": "error", "message":
                                              "This clipboard entry has expired; search again"})
        self.assertEqual(self.intents(), [])
        self.assertFalse((self.state / "path-history.json").exists())

    def test_a_completed_path_opens_and_not_its_neighbour(self):
        exact, neighbour = (self.home / name for name in ("Rare budget  double-space", "Rare budget double-space"))
        exact.mkdir()
        neighbour.mkdir()
        file_index(self.cache, [f"{neighbour}/", f"{exact}/"], [self.home])
        helper = self.start()
        helper.open()
        row = index_of(helper.query("files", "Rare budget"), detail=f"{exact}/")
        completed = helper.activate(row, "tab")
        self.assertEqual(completed, {"effect": "text", "text": f"{exact}/"})
        self.assertEqual([row["detail"] for row in helper.query("files", completed["text"])], [f"{exact}/", f"{neighbour}/"])
        self.assertEqual(helper.activate(0), CLOSE)
        self.assertEqual(self.intents()[0]["argv"], ["xdg-open", f"{exact}/"])

    def test_a_clipboard_entry_that_changed_is_not_copied(self):
        clipboard = clipboard_database(self.home / ".clipboard.sqlite", ["first", "meeting at ten"])
        helper = self.start()
        helper.open()

        def update():
            with sqlite3.connect(clipboard) as tracker:
                tracker.execute("UPDATE c SET contents = 'a password' WHERE id = 2")
            tracker.close()

        def replace_database():
            clipboard.unlink()
            clipboard_database(clipboard, ["another", "history"])
        for change in (update, replace_database):
            with self.subTest(change.__name__):
                helper.query("clipboard")
                change()
                self.assertEqual(helper.activate(0), {"effect": "error", "message":
                                                      "This clipboard entry has changed; search again"})
        self.assertEqual(self.intents(), [])
        helper.query("clipboard")
        self.assertEqual(helper.activate(0), CLOSE)
        self.assertEqual(self.intents()[0]["sha256"], hashlib.sha256(b"history").hexdigest())

    def test_quick_action_closes_first_and_runs_later(self):
        os.environ["LAUNCHER_TRACE"] = str(self.root / "trace.jsonl")
        helper = self.start()
        helper.open()
        row = index_of(helper.query("quick:audio"), title="Mute/unmute speakers")
        self.assertEqual(helper.activate(row, "tab"), NONE)
        self.assertEqual(helper.activate(row), CLOSE)
        helper.close()
        first, second = wait_until(lambda: self.intents() if len(self.intents()) == 2 else None)
        self.assertEqual((first["action"], first["name"]), ("quick-action", "mute-output"))
        self.assertEqual((second["action"], second["argv"]),
                         ("quick-action-command", ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"]))
        trace = [json.loads(line) for line in (self.root / "trace.jsonl").read_text().splitlines()]
        effect = [line["ts"] for line in trace if line.get("event") == "effect"][-1]
        closed, = (line["ts"] for line in trace if line.get("op") == "close")
        self.assertLess(effect, first["ts"])
        self.assertLess(closed, first["ts"])
        self.assertGreaterEqual(second["ts"] - first["ts"], 200_000_000)

    def test_quick_action_whose_program_was_removed_shows_an_error_in_the_open_window(self):
        script = self.config / "waybar/scripts/power_action.sh"
        wpctl = self.root / "fake bin/wpctl"
        os.environ["PATH"] = str(wpctl.parent)  # Without another wpctl behind the one that is removed.
        helper = self.start()
        helper.open()
        for mode, title, path, program in (("quick:session", "Suspend", script, str(script)),
                                           ("quick:audio", "Mute/unmute speakers", wpctl, "wpctl")):
            with self.subTest(program):
                row = index_of(helper.query(mode), title=title)
                path.unlink()
                self.assertEqual(helper.activate(row),
                                 {"effect": "error", "message": f"{program} is missing or not executable"})
        helper.fence()
        self.assertEqual(self.intents(), [])

    def choose_quick_action(self):
        """Activate one and return the helper, which has written the effect and waits for the window."""
        helper = self.start()
        helper.open()
        helper.query("quick:audio")
        self.assertEqual(helper.activate(0), CLOSE)
        return helper

    def test_quick_action_waits_until_the_window_is_hidden(self):
        for name, hide in (("close", HelperProcess.close), ("newer opening", HelperProcess.open)):
            with self.subTest(name):
                self.intents_file.unlink(missing_ok=True)
                helper = self.choose_quick_action()
                time.sleep(0.6)  # Three times the delay of the command.
                self.assertEqual(self.intents(), [])
                hide(helper)
                intents = wait_until(lambda: self.intents() if len(self.intents()) == 2 else None)
                self.assertEqual([intent["action"] for intent in intents], ["quick-action", "quick-action-command"])

    def test_quick_action_does_not_wait_for_a_session_that_has_ended(self):
        for moment in ("closed", "replaced"):
            with self.subTest(moment):
                self.intents_file.unlink(missing_ok=True)
                self.run_quick_action(moment, 0)
                self.assertEqual(self.intents()[0]["action"], "quick-action")
                wait_until(lambda: len(self.intents()) == 2)

    def test_quick_action_is_dropped_with_a_notification_if_the_window_stays(self):
        for moment in ("nothing", "another closed", "opened again"):
            with self.subTest(moment):
                self.intents_file.unlink(missing_ok=True)
                self.run_quick_action(moment, 0.2)
                self.assertEqual([intent["argv"] for intent in self.intents()], [
                    ["notify-send", "Launcher", "The launcher window did not close, so the action was not run"]])

    def run_quick_action(self, moment, limit):
        result = subprocess.run([sys.executable, "-B", "-c", QUICK_ACTION_WAIT, moment, str(limit)], cwd=PROJECT,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_exit_ends_the_wait_for_the_window(self):
        endings = {"end of input": lambda helper: helper.process.stdin.close(),
                   "SIGTERM": lambda helper: helper.process.terminate()}
        for name, end in endings.items():
            with self.subTest(name):
                self.stderr.unlink(missing_ok=True)
                helper = self.choose_quick_action()
                end(helper)
                status, seconds = helper.finish()
                self.assertEqual(status, 0)
                self.assertLess(seconds, 1)
                self.assertEqual(self.stderr.read_text(), "Launcher helper: dropped an activation that had not ended "
                                                          "at the exit: action, row 0 (session 1, gen 1)\n")
        self.assertEqual(self.intents(), [])

    def test_quick_action_runs_if_the_input_ends_after_the_close(self):
        helper = self.choose_quick_action()
        helper.close()
        helper.process.stdin.close()
        self.assertEqual(helper.finish()[0], 0)
        self.assertEqual(self.intents()[0]["action"], "quick-action")
        wait_until(lambda: len(self.intents()) == 2)
        self.assertEqual(self.stderr.read_text(), "")


class RateTests(QuietTestCase):
    def hold_downloads(self):
        """Make every download wait like for a server that does not answer; see held_download()."""
        self.source = self.root / "rates.fifo"
        os.mkfifo(self.source)
        del os.environ["LAUNCHER_OFFLINE"]
        os.environ["LAUNCHER_RATE_URLS"] = self.source.as_uri()

    def held_download(self):
        """Wait until a download has begun; closing the returned descriptor makes it fail."""
        def begun():
            try:
                return os.open(self.source, os.O_WRONLY | os.O_NONBLOCK)
            except OSError:
                return None  # Nobody reads yet.
        return wait_until(begun, message="no download began")

    def test_fetch_row_downloads_and_the_repeated_query_converts(self):
        self.store_rates({"EUR", "CHF"})
        del os.environ["LAUNCHER_OFFLINE"]
        # Fails at first, so the refresh on opening cannot deliver the missing rate.
        source = self.root / "rates.json"
        os.environ["LAUNCHER_RATE_URLS"] = source.as_uri()
        os.environ["LAUNCHER_ECB_URL"] = (self.root / "absent.xml").as_uri()
        helper = self.start()
        helper.open()
        helper.wait(event="status", **OFFLINE)
        for key, text in (("enter", "10 CHF to GBP"), ("tab", "10 CHF to USD")):
            self.store_rates({"EUR", "CHF"})
            source.unlink(missing_ok=True)
            helper.open()
            helper.wait(helper.events.index(helper.wait(event="rows", session=helper.session)), **OFFLINE)
            self.assertEqual(helper.query("conversions", text)[0]["kind"], "refresh")
            rate_source(source, engine.CURRENCIES)
            since = len(helper.events)
            self.assertEqual(helper.activate(0, key), {"effect": "text", "text": text})
            helper.wait(since, event="status", text="", tone="info")
            self.assertEqual([event["event"] for event in helper.events[since:]],
                             ["effect", "status", "changed", "status"])
            self.assertEqual(helper.events[since + 1]["text"], "Refreshing currency rates…")
            self.assertEqual(helper.events[since + 2]["modes"], RATE_MODES)
            row = helper.query("conversions", text)[0]
            # 10 / 0.95 * 0.80 and 10 / 0.95 * 1.10, the rates of the support data.
            self.assertEqual((row["kind"], row["title"]),
                             ("copy", {"enter": "GBP — British pound: 8.42 GBP", "tab": "USD — US dollar: 11.58 USD"}[key]))

    def test_offline_fetch_keeps_the_labelled_cached_rows(self):
        self.store_rates({"EUR", "CHF"})
        helper = self.start()
        helper.open()
        helper.wait(event="status", **OFFLINE)
        helper.query("conversions", "10 CHF to GBP")
        since = len(helper.events)
        self.assertEqual(helper.activate(0)["effect"], "text")
        helper.wait(since, event="changed", modes=RATE_MODES)
        helper.wait(since, event="status", **OFFLINE)
        row = helper.query("conversions", "10 CHF to EUR")[0]
        self.assertEqual((row["title"], row["detail"]),
                         ("EUR — Euro: 10.53 EUR", "10 CHF → EUR | Currency API 2026-01-02 | offline cache"))

    def test_a_cache_without_francs_still_converts_offline(self):
        self.store_rates(engine.CURRENCIES - {"CHF"})
        helper = self.start()
        helper.open()
        helper.wait(event="status", **OFFLINE)
        row, = helper.query("conversions", "10 GBP to EUR")
        self.assertEqual((row["kind"], row["title"], row["detail"]),
                         ("copy", "EUR — Euro: 12.50 EUR", "10 GBP → EUR | Currency API 2026-01-02 | offline cache"))
        self.assertEqual([row["kind"] for row in helper.query("conversions", "10 GBP to CHF")], ["refresh"])

    def test_failed_download_without_a_cache_is_an_error(self):
        (self.cache / "exchange-rates.json").unlink()
        helper = self.start()
        helper.open()
        helper.wait(event="status", text="Exchange rates unavailable; connect to the internet to refresh", tone="error")
        helper.wait(event="changed", modes=RATE_MODES)

    def test_opening_with_fresh_rates_reports_nothing(self):
        # Nothing outside the process shows that a silent job has ended, so its worker is joined.
        result = subprocess.run([sys.executable, "-B", "-c", FRESH_OPENING], cwd=PROJECT, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual([json.loads(line)["event"] for line in result.stdout.splitlines()], ["ready", "rows"])

    def test_typing_opening_and_ending_do_not_wait_for_a_download(self):
        def store(chf):
            # Without most currencies, so that opening starts a download.
            self.store_rates(rates={"EUR": "1", "CHF": chf})
        store("0.95")
        self.hold_downloads()
        helper = self.start()
        helper.open()
        download = self.held_download()
        begin = time.monotonic()
        self.assertEqual(titles(helper.query("calculator", "6*10")), ["= 60"])
        self.assertLess(time.monotonic() - begin, 1)
        self.assertEqual(helper.query("conversions", "10 CHF to EUR")[0]["title"], "EUR — Euro: 10.53 EUR")
        # Another process writes new rates; the next opening has them before any download ends.
        store("0.5")
        helper.open()
        self.assertEqual(helper.query("conversions", "10 CHF to EUR")[0]["title"], "EUR — Euro: 20.00 EUR")
        self.assertEqual({event["event"] for event in helper.events}, {"ready", "rows"})
        # The job of the first opening ends with the rates it read before the file changed.
        os.close(download)
        helper.wait(event="status", **OFFLINE)
        self.assertEqual(helper.query("conversions", "10 CHF to EUR")[0]["title"], "EUR — Euro: 20.00 EUR")
        helper.open()
        self.addCleanup(os.close, self.held_download())
        helper.process.terminate()
        status, seconds = helper.finish()
        self.assertEqual(status, 0)
        self.assertLess(seconds, 2)

    def test_nothing_is_written_into_the_status_of_a_closed_session(self):
        self.store_rates(fetched_at=0)
        self.hold("index")
        self.hold_downloads()
        (self.cache / "files.index").unlink()
        helper = self.start()
        helper.open()
        helper.close()
        helper.fence()
        os.close(self.held_download())
        helper.wait(event="changed", modes=RATE_MODES)
        # Both jobs report under one lock, so the index event follows any status of the rates.
        self.wait_held("fd", "index")
        self.release("index")
        helper.wait(event="changed", modes=["files"])
        helper.fence()
        self.assertEqual([event for event in helper.events if event["event"] == "status"], [])


class IndexTests(QuietTestCase):
    def test_typing_is_not_delayed_by_an_index_build(self):
        (self.cache / "files.index").unlink()
        self.hold("index")
        helper = self.start()
        helper.open()
        self.wait_held("fd", "index")
        begin = time.monotonic()
        self.assertEqual(titles(helper.query("calculator", "6*10")), ["= 60"])
        self.assertLess(time.monotonic() - begin, 1)
        self.assertEqual(titles(helper.query("files", "report"))[-1], "Building file suggestions…")
        # A second opening must not start a second build.
        helper.open()
        self.assertEqual(titles(helper.query("files", "report")), ["Building file suggestions…"])
        self.release("index")
        helper.wait(event="changed", modes=["files"])
        self.assertEqual(titles(helper.query("files", "reporttxt")), ["File: report.txt"])
        self.assertEqual(len(self.held("fd", "index")), 1)

    def test_index_built_by_another_process_is_announced(self):
        (self.cache / "files.index").unlink()
        self.hold("index")
        other = subprocess.Popen([sys.executable, "-B", "-c", "from backend import engine; engine.refresh_file_index()"],
                                 cwd=PROJECT)
        self.addCleanup(other.wait, 5)
        self.wait_held("fd", "index")
        helper = self.start()
        helper.open()
        self.assertEqual(titles(helper.query("files", "report")), ["Building file suggestions…"])
        self.release("index")
        helper.wait(event="changed", modes=["files"])
        self.assertEqual(titles(helper.query("files", "reporttxt")), ["File: report.txt"])
        self.assertEqual(len(self.held("fd", "index")), 1)

    def test_index_finished_elsewhere_before_the_first_look_is_announced(self):
        index, roots = self.cache / "files.index", self.cache / "files-roots.json"
        for moment, order in (("after the answer", ["rows", "changed"]),
                              ("between the two files", ["rows", "changed"]),
                              ("during the search", ["changed", "rows"])):
            with self.subTest(moment):
                index.unlink()
                roots.unlink()
                events = self.run_index_script(moment)
                self.assertEqual([event["event"] for event in events], ["ready", "rows", *order])
                self.assertEqual(titles(next(event for event in events if event.get("gen") == 1)["rows"]),
                                 ["Building file suggestions…"])
                self.assertEqual(next(event for event in events if event["event"] == "changed")["modes"], ["files"])

    def test_unchanged_index_is_not_announced(self):
        for moment, gens in (("no query", [0]), ("nothing built", [0, 1])):
            with self.subTest(moment):
                events = self.run_index_script(moment)
                self.assertEqual([event.get("gen") for event in events], [None, *gens])

    def test_index_whose_roots_are_not_replaced_yet_is_announced(self):
        os.utime(self.cache / "files.index", (0, 0))
        events = self.run_index_script("all but the roots")
        self.assertEqual([event["event"] for event in events], ["ready", "rows", "rows", "changed"])
        self.assertEqual(events[-1]["modes"], ["files"])

    def test_query_of_an_earlier_session_does_not_make_the_index_look_changed(self):
        events = self.run_index_script("before the next opening")
        self.assertEqual([(event["event"], event.get("session")) for event in events],
                         [("ready", None), ("rows", 1), ("rows", 2)])

    def run_index_script(self, moment):
        result = subprocess.run([sys.executable, "-B", "-c", INDEX_BUILT_ELSEWHERE, str(self.home), str(self.cache),
                                 moment], cwd=PROJECT, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                timeout=30)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_failed_build_is_reported(self):
        write_text(self.config / "quickshell-launcher/search-roots", "/does/not/exist\n")
        helper = self.start()
        helper.open()
        helper.wait(event="status", text="Invalid search root: /does/not/exist", tone="error")


class LostIndexTests(QuietTestCase):
    """The index stops being usable while the window is open, after the opening has looked at it."""

    BUILDING = {"kind": "message", "title": "Building file suggestions…",
                "detail": "The background file index will appear shortly"}
    FAILING_BUILD = "#!/bin/sh\necho start >> \"$FAKE_CAPTURE/builds\"\nexit 1\n"

    def unavailable(self, reason):
        return {"kind": "message", "title": "File suggestions unavailable", "detail": f"Reopen to try again · {reason}"}

    def open_and_build(self):
        """Open with an old index; its announced build proves that the opening's own look is over."""
        self.hold()
        os.utime(self.cache / "files.index", (0, 0))
        helper = self.start()
        helper.open()
        helper.wait(event="changed", modes=["files"])
        return helper

    def lose_index(self):
        (self.cache / "files.index").unlink()

    def use_other_roots(self, *roots):
        write_text(self.config / "quickshell-launcher/search-roots", "".join(f"{root}\n" for root in roots))

    def test_an_index_that_vanished_is_built_and_announced(self):
        helper = self.open_and_build()
        self.lose_index()
        surprise = write_text(self.home / "zigzag-surprise.md", "")
        self.hold("index")
        since = len(helper.events)
        for text in ("zig", "zigzag", "zigzag-surprise"):
            self.assertEqual(helper.query("files", text), [self.BUILDING])
        self.wait_held("fd", "index", count=2)
        begin = time.monotonic()
        self.assertEqual(titles(helper.query("calculator", "6*10")), ["= 60"])
        self.assertEqual(helper.query("files", "zigzag-surprise"), [self.BUILDING])
        self.assertLess(time.monotonic() - begin, 1)
        self.release("index")
        helper.wait(since, event="changed", modes=["files"])
        self.assertEqual([row.get("detail") for row in helper.query("files", "zigzag-surprise")], [str(surprise)])
        self.assertEqual(helper.activate(0), CLOSE)
        self.assertEqual(self.intents()[0]["argv"], ["xdg-open", str(surprise)])
        self.assertEqual(len(self.held("fd", "index")), 2)

    def test_an_index_for_edited_search_roots_is_built_and_announced(self):
        helper = self.open_and_build()
        other = write_text(self.root / "elsewhere/zigzag-surprise.md", "")
        self.use_other_roots(other.parent)
        since = len(helper.events)
        self.assertEqual(helper.query("files", "zigzag-surprise"), [self.BUILDING])
        helper.wait(since, event="changed", modes=["files"])
        self.assertEqual([row.get("detail") for row in helper.query("files", "zigzag-surprise")], [str(other)])

    def test_a_second_loss_waits_for_the_next_opening(self):
        helper = self.open_and_build()
        self.lose_index()
        since = len(helper.events)
        self.assertEqual(helper.query("files", "report"), [self.BUILDING])
        helper.wait(since, event="changed", modes=["files"])
        self.lose_index()
        for text in ("report", "reporttxt"):
            self.assertEqual(helper.query("files", text),
                             [self.unavailable("The file index is missing or out of date")])
        self.assertEqual(len(self.held("fd", "index")), 2)
        since = len(helper.events)
        helper.open()
        helper.wait(since, event="changed", modes=["files"])
        self.assertEqual(titles(helper.query("files", "reporttxt")), ["File: report.txt"])
        self.assertEqual(len(self.held("fd", "index")), 3)

    def test_a_failed_build_is_named_and_not_repeated_until_the_next_opening(self):
        helper = self.open_and_build()
        self.fake_programs("fd", script=self.FAILING_BUILD)
        self.lose_index()
        since = len(helper.events)
        self.assertEqual(helper.query("files", "report"), [self.BUILDING])
        status = helper.wait(since, event="status", tone="error")["text"]
        self.assertIn("returned non-zero exit status 1", status)
        helper.wait(since, event="changed", modes=["files"])
        for text in ("r", "re", "report", ""):
            self.assertEqual(helper.query("files", text), [self.unavailable(status)])
        builds = self.capture / "builds"
        self.assertEqual(len(builds.read_text().splitlines()), 1)
        since = len(helper.events)
        helper.open()
        helper.wait(since, event="status", tone="error")
        self.assertEqual(helper.query("files", "report"), [self.unavailable(status)])
        self.assertEqual(len(builds.read_text().splitlines()), 2)

    def test_a_missing_fd_is_named_below_the_recent_paths(self):
        write_text(self.state / "path-history.json", json.dumps({str(self.report): 1}))
        self.lose_index()
        programs = self.root / "only fzf"
        programs.mkdir()
        (programs / "fzf").symlink_to(shutil.which("fzf"))
        os.environ["PATH"] = str(programs)
        helper = self.start()
        helper.open()
        reason = "File indexing requires fd or fdfind"
        helper.wait(event="status", text=reason, tone="error")
        rows = helper.query("files")
        self.assertEqual(titles(rows[:-1]), ["File: report.txt"])
        self.assertEqual(rows[-1], self.unavailable(reason))

    def test_edited_search_roots_that_are_invalid_are_named(self):
        helper = self.open_and_build()
        self.use_other_roots("/does/not/exist")
        since = len(helper.events)
        self.assertEqual(helper.query("files", "report"), [self.BUILDING])
        helper.wait(since, event="changed", modes=["files"])
        self.assertEqual(helper.query("files", "report"), [self.unavailable("Invalid search root: /does/not/exist")])
        # The index still fits the roots it was built for.
        self.use_other_roots(self.home)
        self.assertEqual(titles(helper.query("files", "reporttxt")), ["File: report.txt"])

    def test_a_failure_after_the_close_is_not_announced(self):
        events = self.run_script(FAILURE_AFTER_THE_CLOSE)
        self.assertEqual([event["event"] for event in events], ["ready", "rows", "rows"])
        self.assertEqual(events[2]["rows"], [self.BUILDING])

    def test_a_loss_between_the_look_and_the_end_of_the_job_is_announced(self):
        events = self.run_script(LOST_BEHIND_THE_LOOK)
        self.assertEqual([event["event"] for event in events], ["ready", "rows", "rows", "changed", "rows", "changed", "rows"])
        self.assertEqual([titles(event["rows"]) for event in events if event.get("gen")],
                         [["Building file suggestions…"]] * 2 + [["File: report.txt"]])

    def test_the_end_of_the_wait_for_another_process_is_named(self):
        self.lose_index()
        with engine.open_lock(self.cache / "files.lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            events = self.run_script(SHORT_WAIT)
        self.assertEqual([event["event"] for event in events], ["ready", "rows", "rows", "status", "changed", "rows"])
        self.assertEqual(events[2]["rows"], [self.BUILDING])
        self.assertEqual(events[5]["rows"], [self.unavailable("The file index is still being built")])

    def run_script(self, script):
        result = subprocess.run([sys.executable, "-B", "-c", script, str(self.cache)], cwd=PROJECT,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return [json.loads(line) for line in result.stdout.splitlines()]


class GonePathTests(QuietTestCase):
    """A file that was deleted after it was listed. Its index is young, so no opening rebuilds it."""

    ERROR = {"effect": "error", "message": "This path no longer exists and is no longer suggested"}

    def setUp(self):
        super().setUp()
        self.other = write_text(self.home / "sub/old-report.txt", "")
        file_index(self.cache, [self.report, self.other], [self.home])

    def details(self, helper, text="report.txt"):
        return [row.get("detail") for row in helper.query("files", text)]

    def meet_the_error(self):
        helper = self.start()
        helper.open()
        self.assertEqual(self.details(helper), [str(self.report), str(self.other)])
        self.report.unlink()
        self.assertEqual(helper.activate(0), self.ERROR)
        self.assertEqual(self.intents(), [])
        return helper

    def test_the_next_opening_does_not_offer_it_again(self):
        helper = self.meet_the_error()
        helper.close()
        helper.open()
        self.assertEqual(self.details(helper), [str(self.other)])
        self.assertEqual(helper.activate(0), CLOSE)
        self.assertEqual(self.intents()[0]["argv"], ["xdg-open", str(self.other)])

    def test_the_same_text_does_not_offer_it_again(self):
        helper = self.meet_the_error()
        self.assertEqual(self.details(helper, "report"), [str(self.other)])
        self.assertEqual(self.details(helper), [str(self.other)])

    def test_the_list_is_asked_again_after_the_error(self):
        helper = self.meet_the_error()
        helper.wait(event="changed", modes=["files"])
        order = [event["event"] for event in helper.events]
        self.assertLess(order.index("effect"), order.index("changed"))

    def test_other_deleted_paths_go_with_it_and_a_path_that_is_back_returns(self):
        third = write_text(self.home / "sub/old/report.txt", "")
        file_index(self.cache, [self.report, self.other, third], [self.home])
        helper = self.start()
        helper.open()
        self.assertEqual(self.details(helper)[0], str(self.report))
        self.report.unlink()
        self.other.unlink()
        self.assertEqual(helper.activate(0), self.ERROR)
        self.assertEqual(self.details(helper), [str(third)])
        write_text(self.report, "")
        self.assertEqual(self.details(helper), [str(self.report), str(third)])

    def test_a_deleted_recent_path_leaves_the_list_as_well(self):
        write_text(self.state / "path-history.json", json.dumps({str(self.report): 2, str(self.other): 1}))
        helper = self.start()
        helper.open()
        self.assertEqual(self.details(helper, ""), [str(self.report), str(self.other)])
        self.report.unlink()
        self.assertEqual(helper.activate(0), self.ERROR)
        helper.wait(event="changed", modes=["files"])
        self.assertEqual(self.details(helper, ""), [str(self.other)])


class RepositoryTests(QuietTestCase):
    def test_a_deleted_repository_is_gone_after_the_scan_of_the_next_opening(self):
        root = self.scan_root()
        for name in ("one", "two"):
            (root / name / ".git").mkdir(parents=True)
        self.store_repositories(root / "one", root / "two")
        helper = self.start()
        helper.open()
        helper.query("repos")
        helper.wait(event="changed", modes=["repos"])
        self.assertEqual(len(helper.query("repos")), 2)
        shutil.rmtree(root / "one")
        self.assertEqual(helper.activate(0)["effect"], "error")
        helper.close()
        helper.open()
        since = len(helper.events)
        helper.query("repos")
        helper.wait(since, event="changed", modes=["repos"])
        self.assertEqual([row.get("detail") for row in helper.query("repos")], [str(root / "two")])

    def test_one_scan_per_session_updates_the_cached_rows(self):
        root = self.scan_root()
        (root / "found/.git").mkdir(parents=True)
        self.store_repositories("/opt/cached")
        self.hold("scan")
        helper = self.start()
        helper.open()
        self.assertEqual(titles(helper.query("repos")), ["/opt/cached", "Scanning repositories…"])
        self.wait_held("fd", "scan")
        self.release("scan")
        helper.wait(event="changed", modes=["repos"])
        self.assertEqual([row.get("detail") for row in helper.query("repos")], [str(root / "found")])
        helper.query("main")
        self.assertEqual([row["kind"] for row in helper.query("repos")], ["repo"])
        self.assertEqual(len(self.held("fd", "scan")), 1)

        helper.open()
        since = len(helper.events)
        helper.query("repos")
        helper.wait(since, event="changed", modes=["repos"])
        self.assertEqual(len(self.held("fd", "scan")), 2)

    def test_closing_ends_the_scan_and_the_next_session_gets_its_own(self):
        self.scan_root()
        self.hold("scan")
        helper = self.start()
        helper.open()
        helper.query("repos")
        first = self.wait_held("fd", "scan")
        helper.close()
        helper.open()
        self.assertEqual(titles(helper.query("repos")), ["Scanning repositories…"])
        second = self.wait_held("fd", "scan", count=2)
        self.assertFalse(is_running(first))
        self.assertTrue(is_running(second))
        self.release("scan")
        helper.wait(event="changed", modes=["repos"])
        self.assertEqual(titles(helper.query("repos")), ["No matching repositories"])
        self.assertEqual(len([event for event in helper.events if event["event"] == "changed"]), 1)

    def test_scan_error_is_gone_in_the_next_session(self):
        self.store_repositories("/opt/cached")
        directory = self.fake_programs("fd", script="#!/bin/sh\nexit 1\n")
        helper = self.start()
        helper.open()
        helper.query("repos")
        helper.wait(event="changed", modes=["repos"])
        self.assertEqual(helper.query("repos")[-1], {
            "kind": "message", "title": "Repository scan unavailable",
            "detail": "Repository scan failed; cached repositories remain available"})
        (directory / "fd").write_text("#!/bin/sh\nexec sleep 20\n")
        helper.open()
        self.assertEqual(titles(helper.query("repos")), ["/opt/cached", "Scanning repositories…"])


class ShutdownTests(QuietTestCase):
    def test_end_of_input_and_signals_end_the_helper_and_its_children(self):
        self.scan_root()
        self.hold("index", "scan", "slow")
        desktop_entry(self.system, "probe", title="Zebra Probe")
        endings = {"end of input": lambda helper: helper.process.stdin.close(),
                   "SIGTERM": lambda helper: helper.process.terminate(),
                   "SIGINT": lambda helper: helper.process.send_signal(signal.SIGINT)}
        for count, (name, end) in enumerate(endings.items(), start=1):
            with self.subTest(name):
                (self.cache / "files.index").unlink(missing_ok=True)
                helper = self.start()
                helper.open()
                helper.query("repos")
                helper.send_query("main", "slow")
                self.wait_held("fd", "index", count)
                self.wait_held("fd", "scan", count)
                self.wait_held("fzf", "slow", count)
                end(helper)
                status, seconds = helper.finish()
                self.assertEqual(status, 0)
                self.assertLess(seconds, 2)
                self.assertEqual(self.own_processes(), [])

    def test_children_that_ignore_sigterm_are_killed_in_time(self):
        (self.cache / "files.index").unlink()
        self.fake_programs("fd", script=STUBBORN_PROGRAM)
        helper = self.start()
        helper.open()
        wait_until((self.capture / "pid").exists)
        helper.process.terminate()
        status, seconds = helper.finish()
        self.assertEqual(status, 0)
        self.assertLess(seconds, 2)
        self.assertEqual(self.own_processes(), [])

    def test_idle_helper_ends_at_the_end_of_input(self):
        helper = self.start()
        helper.process.stdin.close()
        self.assertEqual(helper.finish()[0], 0)

    @staticmethod
    def unread_bytes(descriptor):
        return int.from_bytes(fcntl.ioctl(descriptor, termios.FIONREAD, bytes(4)), sys.byteorder)

    def pipe_is_full(self, descriptor):
        # Less than one page may stay free while a longer write waits.
        return self.unread_bytes(descriptor) > fcntl.fcntl(descriptor, fcntl.F_GETPIPE_SZ) - 4096

    def start_unread(self, stderr=None):
        """Start a helper whose events only read_event() reads."""
        with self.stderr.open("ab") as errors:
            process = subprocess.Popen([sys.executable, "-B", "-m", "backend.helper"], cwd=PROJECT, bufsize=0,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr or errors)
        for cleanup in (process.stdin.close, process.stdout.close, process.wait, process.kill):
            self.addCleanup(cleanup)
        self.assertEqual(self.read_event(process)["event"], "ready")
        return process

    def read_event(self, process):
        """Read one event with a deadline; none may follow it yet."""
        return json.loads(read_line(process.stdout))

    def test_full_event_pipe_does_not_delay_the_exit(self):
        for number in range(300):
            desktop_entry(self.system, f"entry-{number}", title=f"Entry {number} " + "x" * 300)
        query = b'{"op": "query", "session": 1, "gen": %d, "mode": "main", "text": ""}\n'
        endings = {"end of input": lambda process: process.stdin.close(), "SIGTERM": lambda process: process.terminate()}
        for blocked in ("requests", "query"):
            for name, end in endings.items():
                with self.subTest(name, blocked=blocked):
                    process = self.start_unread()
                    process.stdin.write(b'{"op": "open", "session": 1}\n')
                    if blocked == "query":
                        self.assertEqual(self.read_event(process)["event"], "rows")
                        process.stdin.write(query % 1)
                    wait_until(lambda: self.pipe_is_full(process.stdout.fileno()),
                               message="the event pipe did not fill")
                    # Waits for the lock that the blocked write holds, if the query worker is the writer.
                    process.stdin.write(query % 2)
                    begin = time.monotonic()
                    end(process)
                    self.assertEqual(process.wait(5), 0)
                    self.assertLess(time.monotonic() - begin, 2)

    def check_dropped(self, process, *names):
        """Close the input and check the exit and the activations named on standard error."""
        begin = time.monotonic()
        process.stdin.close()
        self.assertEqual(process.wait(5), 0)
        self.assertLess(time.monotonic() - begin, 2)
        self.assertEqual(self.stderr.read_text().splitlines(),
                         [f"Launcher helper: dropped an activation that had not ended at the exit: {name}"
                          for name in names])

    def test_activation_whose_effect_cannot_be_written_is_dropped_and_named(self):
        process = self.start_unread()
        process.stdin.write(b'{"op": "open", "session": 1}\n')
        self.read_event(process)
        query = '{"op": "query", "session": 1, "gen": %d, "mode": "%s", "text": "%s"}\n'
        process.stdin.write((query % (1, "quick:audio", "")).encode())
        length = len(read_line(process.stdout))
        process.stdin.write((query % (2, "web", "x")).encode())
        length += len(read_line(process.stdout))
        # The web rows leave exactly the room that the rows of the action need, so its effect finds none.
        size = fcntl.fcntl(process.stdout.fileno(), fcntl.F_SETPIPE_SZ, 4096)
        process.stdin.write((query % (3, "web", "x" * (size - length + 1))).encode())
        wait_until(lambda: self.unread_bytes(process.stdout.fileno()), message="the first rows were not sent")
        process.stdin.write((query % (4, "quick:audio", "")).encode())
        wait_until(lambda: self.unread_bytes(process.stdout.fileno()) == size, message="the event pipe did not fill")
        activation = b'{"op": "activate", "session": 1, "gen": 4, "row": %d, "key": "enter"}\n'
        process.stdin.write(activation % 0 + activation % 1)
        self.check_dropped(process, "action, row 0 (session 1, gen 4)", "action, row 1 (session 1, gen 4)")
        self.assertEqual(self.intents(), [])

    def test_quick_action_whose_close_cannot_be_written_does_not_run(self):
        process = self.start_unread()
        process.stdin.write(b'{"op": "open", "session": 1}\n')
        self.read_event(process)
        process.stdin.write(b'{"op": "query", "session": 1, "gen": 1, "mode": "quick:audio", "text": ""}\n')
        self.read_event(process)
        process.stdout.close()
        process.stdin.write(b'{"op": "activate", "session": 1, "gen": 1, "row": 0, "key": "enter"}\n')
        self.check_dropped(process, "action, row 0 (session 1, gen 1)")
        self.assertEqual(self.intents(), [])

    def test_activation_that_waits_for_the_history_is_dropped_and_named(self):
        self.state.mkdir(parents=True, exist_ok=True)
        with (self.state / "history.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            process = self.start_unread()
            process.stdin.write(b'{"op": "open", "session": 1}\n')
            row = index_of(self.read_event(process)["rows"], title="Calculate")
            process.stdin.write(b'{"op": "activate", "session": 1, "gen": 0, "row": %d, "key": "enter"}\n' % row)
            self.check_dropped(process, f"submenu, row {row} (session 1, gen 0)")
        self.assertEqual(process.stdout.read(), b"")
        self.assertEqual(self.usage(), {})

    def test_activations_that_were_never_dispatched_are_named(self):
        for number in range(300):
            desktop_entry(self.system, f"entry-{number}", title=f"Entry {number} " + "x" * 300)
        process = self.start_unread()
        process.stdin.write(b'{"op": "open", "session": 1}\n')
        wait_until(lambda: self.pipe_is_full(process.stdout.fileno()), message="the event pipe did not fill")
        process.stdin.write(b'{"op": "activate", "session": 1, "gen": 0, "row": 3, "key": "enter"}\n'
                            b'{"op": "frobnicate"}\n')
        self.check_dropped(process, "unknown, row 3 (session 1, gen 0)")

    def test_full_standard_error_does_not_delay_the_exit(self):
        self.state.mkdir(parents=True, exist_ok=True)
        with (self.state / "history.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            reading, writing = os.pipe()
            self.addCleanup(os.close, reading)
            self.addCleanup(os.close, writing)
            os.write(writing, b"x" * fcntl.fcntl(writing, fcntl.F_GETPIPE_SZ))
            process = self.start_unread(stderr=writing)
            process.stdin.write(b'{"op": "open", "session": 1}\n')
            self.read_event(process)
            process.stdin.write(b'{"op": "activate", "session": 1, "gen": 0, "row": 0, "key": "enter"}\n')
            begin = time.monotonic()
            process.stdin.close()
            self.assertEqual(process.wait(5), 0)
            self.assertLess(time.monotonic() - begin, 2)

    def test_rows_that_could_not_be_written_cannot_be_activated(self):
        trace = self.root / "trace.jsonl"
        os.environ["LAUNCHER_TRACE"] = str(trace)
        process = self.start_unread()
        process.stdout.close()
        process.stdin.write(b'{"op": "open", "session": 1}\n'
                            b'{"op": "query", "session": 1, "gen": 1, "mode": "web", "text": "words"}\n')
        # Traced under the lock that the activation needs as well.
        wait_until(lambda: '"event": "rows", "session": 1, "gen": 1' in trace.read_text())
        process.stdin.write(b'{"op": "activate", "session": 1, "gen": 1, "row": 0, "key": "enter"}\n')
        process.stdin.close()
        self.assertEqual(process.wait(5), 0)
        self.assertEqual(self.intents(), [])


class IsolationTests(QuietTestCase):
    """The live adapter, with nothing but fakes on PATH."""

    def noisy_pid(self):
        return int(wait_until(lambda: (self.capture / "noisy").exists() and (self.capture / "noisy").read_text()))

    def check_nothing_holds_the_pipe(self, helper, pid):
        helper.query("web", "still valid")
        helper.process.kill()
        with helper.changed:
            self.assertTrue(helper.changed.wait_for(lambda: helper.ended, 1), "the event pipe is still open")
        self.assertTrue(is_running(pid))
        self.assertEqual(helper.problems, [])
        self.assertNotIn("not a protocol line", self.stderr.read_text())

    def test_started_application_has_no_access_to_the_pipe(self):
        self.use_live_actions()
        program = write_executable(self.root / "noisy-program", NOISY_PROGRAM)
        desktop_entry(self.system, "noisy", title="Noisy", extra=f"Exec={program}\n")
        helper = self.start()
        self.assertEqual(helper.activate(index_of(helper.open(), title="Noisy")), CLOSE)
        pid = self.noisy_pid()
        self.assertEqual([os.readlink(f"/proc/{pid}/fd/{fd}") for fd in (0, 1, 2)], ["/dev/null"] * 3)
        self.check_nothing_holds_the_pipe(helper, pid)

    def test_clipboard_owner_has_no_access_to_the_pipe(self):
        self.use_live_actions()
        write_executable(self.root / "fake bin/wl-copy", SERVING_COPY)
        clipboard_database(self.home / ".clipboard.sqlite", ["exact\ntext "])
        helper = self.start()
        helper.open()
        helper.query("clipboard")
        self.assertEqual(helper.activate(0), CLOSE)
        pid = self.noisy_pid()
        self.assertEqual((self.capture / "copied").read_bytes(), b"exact\ntext ")
        self.check_nothing_holds_the_pipe(helper, pid)

    def test_exit_ends_a_copy_that_hangs(self):
        endings = {"end of input": lambda helper: helper.process.stdin.close(),
                   "SIGTERM": lambda helper: helper.process.terminate()}
        self.use_live_actions()
        write_executable(self.root / "fake bin/wl-copy", STUBBORN_PROGRAM)
        clipboard_database(self.home / ".clipboard.sqlite", ["text"])
        for name, end in endings.items():
            with self.subTest(name):
                (self.capture / "pid").unlink(missing_ok=True)
                helper = self.start()
                helper.open()
                helper.query("clipboard")
                helper.send("activate", session=1, gen=1, row=0, key="enter")
                wait_until((self.capture / "pid").exists)
                pid = int((self.capture / "pid").read_text())
                end(helper)
                status, seconds = helper.finish()
                self.assertEqual(status, 0)
                self.assertLess(seconds, 2)
                self.assertFalse(is_running(pid))
                self.assertEqual(self.stderr.read_text().splitlines()[-1],
                                 "Launcher helper: dropped an activation that had not ended at the exit: "
                                 "clipboard, row 0 (session 1, gen 1)")
                self.assertEqual([event for event in helper.events if event["event"] == "effect"], [])

    def test_clipboard_owner_outlives_a_normal_exit(self):
        self.use_live_actions()
        write_executable(self.root / "fake bin/wl-copy", SERVING_COPY)
        clipboard_database(self.home / ".clipboard.sqlite", ["text"])
        helper = self.start()
        helper.open()
        helper.query("clipboard")
        self.assertEqual(helper.activate(0), CLOSE)
        pid = self.noisy_pid()
        helper.process.stdin.close()
        self.assertEqual(helper.finish()[0], 0)
        self.assertTrue(is_running(pid))
        self.assertEqual(self.stderr.read_text(), "")

    def test_started_programs_outlive_a_normal_exit(self):
        self.use_live_actions()
        program = write_executable(self.root / "noisy-program", NOISY_PROGRAM)
        desktop_entry(self.system, "noisy", title="Noisy", extra=f"Exec={program}\n")
        helper = self.start()
        helper.activate(index_of(helper.open(), title="Noisy"))
        pid = self.noisy_pid()
        helper.process.stdin.close()
        self.assertEqual(helper.finish()[0], 0)
        self.assertTrue(is_running(pid))


class PrivacyTests(QuietTestCase):
    def test_clipboard_text_reaches_only_the_event_stream(self):
        canary = "canary-7f3a"
        trace = self.root / "trace.jsonl"
        os.environ["LAUNCHER_TRACE"] = str(trace)
        clipboard_database(self.home / ".clipboard.sqlite", [f"password {canary}", "other"])
        helper = self.start()
        helper.open()
        self.assertEqual(titles(helper.query("clipboard", canary)), [f"password {canary}"])
        self.assertEqual(helper.activate(0), CLOSE)
        helper.close()
        self.assertEqual(helper.activate(0), NONE)
        self.assertEqual(len(self.intents()), 1)
        helper.process.stdin.close()
        self.assertEqual(helper.finish()[0], 0)
        searched = [path for path in self.root.rglob("*") if path.is_file() and path.name != ".clipboard.sqlite"]
        self.assertLessEqual({trace, self.stderr, self.intents_file, self.state / "import.json",
                              self.cache / "exchange-rates.json"}, set(searched))
        self.assertEqual([path for path in searched if canary.encode() in path.read_bytes()], [])


    def test_waiting_activation_keeps_no_clipboard_text_after_the_close(self):
        text = "canary-7f3a"
        clipboard_database(self.home / ".clipboard.sqlite", [text])
        result = subprocess.run([sys.executable, "-B", "-c", QUEUED_CLIPBOARD, text.encode().hex()], cwd=PROJECT,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual((result.returncode, result.stderr), (0, "True 0\n"))
        self.assertEqual(json.loads(result.stdout.splitlines()[-1])["effect"], "close")
        self.assertEqual([intent["sha256"] for intent in self.intents()], [hashlib.sha256(text.encode()).hexdigest()])

    def test_clipboard_cache_is_invalidated_within_one_opening_and_cleared_on_close(self):
        path = clipboard_database(self.home / ".clipboard.sqlite", ["alpha note", "meeting at ten"], wal=True)
        helper = self.start()
        helper.open()
        self.assertEqual(titles(helper.query("clipboard", "meeting")), ["meeting at ten"])
        tracker = sqlite3.connect(path)
        try:
            tracker.execute("UPDATE c SET contents = 'meeting at two' WHERE id = 2")
            tracker.execute("INSERT INTO c (contents) VALUES ('added entry')")
            tracker.commit()
        finally:
            tracker.close()
        self.assertEqual(titles(helper.query("clipboard", "two")), ["meeting at two"])
        self.assertEqual(titles(helper.query("clipboard", "")), ["added entry", "meeting at two", "alpha note"])
        helper.close()


class TraceTests(QuietTestCase):
    def test_one_line_per_message_without_any_text(self):
        trace = self.root / "trace.jsonl"
        trace.write_text('{"side": "qml"}\n')
        os.environ["LAUNCHER_TRACE"] = str(trace)
        begin = time.monotonic_ns()
        helper = self.start()
        count = len(helper.open())
        helper.query("web", "secret words")
        helper.activate(0)
        helper.send("secret-operation")
        helper.wait(event="error")
        helper.close()
        helper.process.stdin.close()
        helper.finish()
        first, *lines = [json.loads(line) for line in trace.read_text().splitlines()]
        self.assertEqual(first, {"side": "qml"})
        stamps = [line.pop("ts") for line in lines]
        self.assertTrue(all(begin < stamp < time.monotonic_ns() for stamp in stamps))
        self.assertEqual({line.pop("side") for line in lines}, {"helper"})
        self.assertEqual([line for line in lines if "op" in line], [
            {"op": "open", "session": 1},
            {"op": "query", "session": 1, "gen": 1, "mode": "web"},
            {"op": "activate", "session": 1, "gen": 1},
            {"op": "invalid"},
            {"op": "close", "session": 1},
        ])
        self.assertEqual([line for line in lines if "event" in line], [
            {"event": "ready"},
            {"event": "rows", "session": 1, "gen": 0, "rows": count},
            {"event": "rows", "session": 1, "gen": 1, "rows": 1},
            {"event": "effect", "session": 1, "gen": 1},
            {"event": "error"},
        ])

    def test_unknown_fields_and_modes_are_not_copied(self):
        trace = self.root / "trace.jsonl"
        os.environ["LAUNCHER_TRACE"] = str(trace)
        canary = "canary-7f3a"
        unknown = {"mode": {"text": canary}, "gen": canary, "rows": [canary], "event": canary}
        helper = self.start()
        helper.send("open", session=1, **unknown)
        helper.wait(event="rows", session=1, gen=0)
        modes = (canary, f"convert:{canary}", f"quick:{canary}", "convert:weight", "quick:audio")
        for gen, mode in enumerate(modes, start=1):
            helper.send("query", session=1, gen=gen, mode=mode, text="", session_name=canary)
            helper.wait(event="rows", gen=gen)
        helper.send("activate", session=1, gen=len(modes), row=0, key="tab", mode=canary)
        helper.wait(event="effect")
        helper.send("close", session=1, **unknown)
        helper.send("trace", point="hidden", session=1, **{**unknown, "gen": 5}, op_name=canary, text=canary)
        helper.send("trace", point=canary, session=1, gen=5)
        helper.wait(event="error")
        helper.fence()
        self.assertNotIn(canary, trace.read_text())
        lines = [json.loads(line) for line in trace.read_text().splitlines()]
        self.assertEqual([{name: value for name, value in line.items() if name not in ("ts", "side")}
                          for line in lines if "op" in line], [
            {"op": "open", "session": 1},
            *({"op": "query", "session": 1, "gen": gen, "mode": mode} for gen, mode in
              enumerate(("other", "other", "other", "convert:weight", "quick:audio"), start=1)),
            {"op": "activate", "session": 1, "gen": len(modes)},
            {"op": "close", "session": 1},
            {"op": "invalid"},
            {"op": "invalid"},
        ])
        self.assertEqual([{name: value for name, value in line.items() if name != "ts"}
                          for line in lines if "point" in line],
                         [{"side": "qml", "point": "hidden", "session": 1, "gen": 5}])

    def test_points_of_the_interface(self):
        trace = self.root / "trace.jsonl"
        os.environ["LAUNCHER_TRACE"] = str(trace)
        helper = self.start()
        begin = time.monotonic_ns()
        helper.send("trace", point="shown", session=1, gen=0)  # Before the session exists.
        rows = helper.open()
        for point in ("rows", "painted", "visible", "hidden"):
            helper.send("trace", point=point, session=1, gen=0)
        helper.fence()
        end = time.monotonic_ns()
        for refused in ({"point": "started"}, {"point": None}, {}):
            since = len(helper.events)
            helper.send("trace", session=1, gen=0, **refused)
            helper.wait(since, event="error")
        # No point changed the session or was answered.
        self.assertEqual([event["event"] for event in helper.events], ["ready", "rows"] + ["error"] * 4)
        row = index_of(rows, title="Calculate")
        self.assertEqual(helper.activate(row)["mode"], "calculator")

        lines = [json.loads(line) for line in trace.read_text().splitlines()]
        points = [line for line in lines if "point" in line]
        stamps = [line.pop("ts") for line in points]
        self.assertEqual(points, [{"side": "qml", "point": point, "session": 1, "gen": 0}
                                  for point in ("shown", "rows", "painted", "visible", "hidden")])
        self.assertEqual(stamps, sorted(stamps))
        self.assertTrue(begin < stamps[0] and stamps[-1] < end)

    def test_a_request_is_stamped_when_it_is_read(self):
        trace = self.root / "trace.jsonl"
        os.environ["LAUNCHER_TRACE"] = str(trace)
        script = write_text(self.root / "held.py", HELD_LOCK)
        subprocess.run([sys.executable, "-B", str(script)], cwd=PROJECT, check=True, timeout=20,
                       env={**os.environ, "PYTHONPATH": str(PROJECT)}, stdout=subprocess.DEVNULL)
        line = next(line for line in map(json.loads, trace.read_text().splitlines()) if "point" in line)
        released = int((self.capture / "released").read_text())
        self.assertLess(line["ts"], released)

    def test_points_leave_nothing_without_a_trace(self):
        helper = self.start()
        helper.open()
        before = {path for path in self.root.rglob("*")}
        helper.send("trace", point="shown", session=1, gen=0)
        helper.fence()
        self.assertEqual({path for path in self.root.rglob("*")}, before)
        self.assertEqual([event["event"] for event in helper.events], ["ready", "rows", "error"])

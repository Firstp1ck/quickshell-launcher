"""The long-lived process behind the launcher window; docs/protocol.md is its contract.

Threads: "input" reads lines from the first moment, "requests" starts the helper and dispatches
them, "query" searches, "actions" activates rows, and each kind of background job has its own, so a
slow job never delays typing. "input" never waits for another thread and the main thread only waits
for the end, so neither can be held up by a start that waits or a QML that stopped reading.
`Helper.lock` guards the session and the engine's per-opening state, and events that depend on them
are sent while holding it.
"""

from dataclasses import dataclass, replace
import os
from queue import Empty, SimpleQueue
import signal
import sys
import threading
import time

# First: adds the Flatpak directories before anything else can make GLib read them.
from backend import apps
from backend import engine, migrate, protocol
from backend.actions import actions_from_environment, leave_caller_session
from backend.cli import report_import_failures
from backend.engine import Decision, Suggestion
from backend.paths import resolve_paths
from backend.quick_actions import require_quick_action
from backend.trace import Trace


# engine.stop_process gives a child one second before it kills it; the exit must stay below two.
SHUTDOWN_LIMIT = 1.7
# How much of it the start and requests received before the end of input get; the rest is for the children.
DISPATCH_LIMIT = 0.5
# The end of it, kept for a wl-copy that hangs: this long to end after a request, and as long after a kill.
COPY_END_LIMIT = 0.1
REPORT_LIMIT = 0.1  # After SHUTDOWN_LIMIT, for naming dropped activations; standard error can be a full pipe.
INPUT_ENDED = None  # Takes the place of an exit status: the dispatching thread reports that one.
HIDE_LIMIT = 2  # For the interface to report that the window is hidden, before a quick action is dropped.
INDEX_WAIT_LIMIT = 180  # The time engine.refresh_file_index allows a build, here one of another process.
INDEX_WAIT_STEP = 0.25
RATE_MODES = ["conversions", "convert:", "calculator"]
OFFLINE_STATUS = "Offline · using cached rates; connect and press Enter/Tab to retry missing rates"


def take_protocol_streams():
    """Move the protocol to descriptors no child can inherit; return (requests, events).

    Libraries and children that use descriptors 0 and 1 without asking then reach /dev/null.
    """
    requests, events = os.dup(0), os.dup(1)  # Python makes the copies close-on-exec.
    null = os.open(os.devnull, os.O_RDWR | os.O_CLOEXEC)
    os.dup2(null, 0)
    os.dup2(null, 1)
    os.close(null)
    return requests, events


class EventStream:
    """Writes whole events, one at a time."""

    def __init__(self, descriptor, trace):
        self.descriptor = descriptor
        self.trace = trace
        self.lock = threading.Lock()

    def send(self, event, **fields):
        """Write an event; return False if QML can no longer receive it."""
        message = {"event": event, **fields}
        data = memoryview(protocol.encode(message))
        with self.lock:
            self.trace.event(message)
            try:
                while data:
                    data = data[os.write(self.descriptor, data):]
            except BrokenPipeError:
                # QML is gone. The end of the requests follows and ends the helper; until then an
                # accepted activation must still be carried out, except one that runs after its event.
                return False
        return True


class Cancellation:
    """What the engine asks for `is_set`: true once cancelled, or once the helper stops."""

    def __init__(self, stopping):
        self.stopping = stopping
        self.event = threading.Event()

    def set(self):
        self.event.set()

    def is_set(self):
        return self.event.is_set() or self.stopping.is_set()


class Worker:
    """Runs tasks one after the other in a thread of its own."""

    def __init__(self, name):
        self.tasks = SimpleQueue()
        self.thread = threading.Thread(target=self._run, name=name, daemon=True)
        self.thread.start()

    def submit(self, task, *arguments):
        self.tasks.put((task, arguments))

    def _run(self):
        # The task and its arguments must not stay in a local variable while the thread
        # waits, because they may hold clipboard previews.
        while self._run_next(*self.tasks.get()):
            pass

    @staticmethod
    def _run_next(task, arguments):
        if task is None:
            return False
        try:
            task(*arguments)
        except Exception as error:
            # The text of an unexpected error could quote what the user typed or copied.
            print(f"Launcher helper: {task.__name__} failed: {type(error).__name__}", file=sys.stderr)
        return True

    def finish(self, deadline):
        self.tasks.put((None, ()))
        self.thread.join(max(0, deadline - time.monotonic()))


class Session:
    """One opening of the window."""

    def __init__(self, number, stopping):
        self.number = number
        self.hidden = False  # Whether the interface has reported that; guarded by Helper.hiding.
        self.generation = 0  # The newest one received; mode and rows belong to it.
        self.mode = "main"
        self.rows = None  # The suggestions once they were sent.
        self.query = Cancellation(stopping)
        self.scan = Cancellation(stopping)
        self.scan_started = False
        self.answered_index = index_signature()  # Of the file index the newest file rows came from.
        self.awaits_index = False  # Whether rows that announce a build were sent since the last one ended.
        self.index_requested = False  # Whether a query has started a build.
        self.index_error = ""  # Of the last build that failed.

    def cancel(self):
        self.query.set()
        self.scan.set()
        self.rows = None


@dataclass(eq=False)
class Activation:
    """A received activation that has not ended yet."""
    request: dict
    kind: str = "unknown"  # Of its row, once that was found.


def file_signature(path):
    try:
        status = path.stat()
        return status.st_ino, status.st_mtime_ns, status.st_size
    except OSError:
        return None


def index_signature():
    # A build replaces the roots last. Until then a search may already read the new index, if the
    # roots stayed the same, or still refuse it, so a change of either file can change the rows.
    paths = resolve_paths()
    return file_signature(paths.file_index), file_signature(paths.file_index_roots)


def row_message(suggestion, tone=None):
    row = {"kind": suggestion.kind, "title": suggestion.title}
    if suggestion.detail:
        row["detail"] = suggestion.detail
    if suggestion.kind == "app" and suggestion.icon:
        row["icon"] = suggestion.icon
    if tone and suggestion.kind == "message":
        row["tone"] = tone
    return row


class Helper:
    def __init__(self, stream, trace, actions):
        self.stream = stream
        self.trace = trace
        self.actions = actions
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        # Not the lock above: a quick action waits on it for the request that is handled under that one.
        self.hiding = threading.Condition()
        self.session = None
        self.activations = []  # Those that have not ended.
        self.abandoned = threading.Event()  # Set when the exit no longer waits for them.
        self.running = set()  # Kinds of background jobs.
        self.rates_announced = False
        self.signatures = {}
        self.search = None
        self.workers = {name: Worker(name) for name in
                        ("query", "actions", "applications", "index", "rates", "scan")}

    def start(self):
        try:
            report_import_failures(migrate.import_from_wofi()[0])
        except Exception as error:
            # Without the import the launcher only starts with fresh histories and caches.
            print(f"Launcher import: {error}", file=sys.stderr)
        # Before the engine reads the files, so a change in between is noticed later.
        for path in (resolve_paths().rate_cache, resolve_paths().repo_cache):
            self.cache_changed(path)
        self.search = engine.SearchEngine(apps.list_applications())
        self.stream.send("ready", protocol=protocol.VERSION)

    def shutdown(self, deadline):
        """End every child the helper waits for; programs started for the user keep running."""
        self.stopping.set()
        with self.hiding:
            self.hiding.notify_all()
        self.workers["actions"].finish(deadline - 2 * COPY_END_LIMIT)
        self.abandoned.set()
        self.actions.end_copy(COPY_END_LIMIT)
        # The other workers have no children, and a download cannot be interrupted.
        for name in ("query", "index", "scan"):
            self.workers[name].finish(deadline)

    def report_dropped(self, lines):
        """Name every activation that has not ended, also those among the lines not handled yet."""
        dropped = list(self.activations)
        while True:
            try:
                received = lines.get_nowait()
            except Empty:
                break
            try:
                request = protocol.decode_request(received[0]) if received else {}
            except protocol.ProtocolError:
                continue
            if request.get("op") == "activate":
                dropped.append(Activation(request))
        for activation in dropped:
            request = activation.request
            print(f"Launcher helper: dropped an activation that had not ended at the exit: {activation.kind}, "
                  f"row {request['row']} (session {request['session']}, gen {request['gen']})", file=sys.stderr)

    # Requests

    def handle(self, line, received):
        try:
            request = protocol.decode_request(line)
        except protocol.ProtocolError as error:
            self.trace.invalid_request(received)
            self.stream.send("error", message=str(error))
            return
        self.trace.request(request, received)
        if request["op"] == "trace":
            return
        operation = {"open": self.open, "query": self.query, "activate": self.activate, "close": self.close}
        operation[request["op"]](request)

    def open(self, request):
        with self.lock:
            if self.session:
                self.session.cancel()
                if request["session"] > self.session.number:
                    self.window_hidden(self.session)
            self.search.clear_session()
            session = self.session = Session(request["session"], self.stopping)
            self.search.repos_loading = False
            self.search.repo_error = ""
            self.search.rate_status = "cached"
            self.answer(session, 0, "main", "", session.query)
            self.reload_rates()
            if self.cache_changed(resolve_paths().repo_cache):
                self.search.repositories = engine.cached_repositories()
            self.start_job("applications", apps.list_applications, self.applications_listed)
            self.start_job("index", self.refresh_index, self.index_refreshed)
            self.start_job("rates", engine.exchange_rates, self.rates_refreshed)

    def query(self, request):
        with self.lock:
            session = self.session
            if not session or request["session"] != session.number or request["gen"] <= session.generation:
                return
            session.generation, session.mode = request["gen"], request["mode"]
            session.rows = None
            session.query.set()
            session.query = Cancellation(self.stopping)
            if request["mode"] == "repos" and not session.scan_started:
                session.scan_started = True
                self.search.repos_loading = True
                # Not through start_job(): the cancelled scan of the previous session may still be
                # ending, and this session must get its own afterwards.
                self.workers["scan"].submit(self.scan_repositories, session)
            self.workers["query"].submit(self.answer, session, request["gen"], request["mode"],
                                         request["text"], session.query)

    def activate(self, request):
        activation = Activation(request)
        # Before the lock, which a write to a full event pipe can hold until the exit.
        self.activations.append(activation)
        with self.lock:
            session, suggestion, mode = self.session, None, None
            # Rows exist only once those of the newest generation were sent.
            if (session and request["session"] == session.number and request["gen"] == session.generation
                    and session.rows is not None and 0 <= request["row"] < len(session.rows)):
                # Without its texts: the queue can outlive the session, and they may be clipboard previews.
                suggestion = replace(session.rows[request["row"]], title="", detail="", icon="")
                mode = session.mode
                activation.kind = suggestion.kind
        # Refusals go through the worker too, so effects keep the order of the requests.
        self.workers["actions"].submit(self.run_activation, activation, session, suggestion, mode)

    def close(self, request):
        with self.lock:
            if self.session and self.session.number == request["session"]:
                self.session.cancel()
                self.window_hidden(self.session)
                self.session = None
            self.search.clear_session()

    def window_hidden(self, session):
        with self.hiding:
            session.hidden = True
            self.hiding.notify_all()

    def wait_hidden(self, session):
        """Return whether the window of the session is hidden, at the latest after HIDE_LIMIT or at the exit."""
        with self.hiding:
            self.hiding.wait_for(lambda: session.hidden or self.stopping.is_set(), HIDE_LIMIT)
            return session.hidden

    # Queries and activations

    def answer(self, session, generation, mode, text, cancelled):
        if cancelled.is_set():
            return
        tone = None
        if mode == "files":
            # Before the search, so a build that ends during it is noticed as well.
            session.answered_index = index_signature()
        try:
            rows = self.search.suggestions(text, cancelled, mode) or [Suggestion("message", "No fuzzy matches")]
        except Exception as error:
            rows, tone = [Suggestion("message", "Search unavailable", str(error))], "error"
        with self.lock:
            # A newer query, a close and a newer session all cancel under the same lock.
            if cancelled.is_set():
                return
            if rows[-1] == engine.BUILDING_INDEX:
                rows[-1] = self.missing_index(session)
            if self.stream.send("rows", session=session.number, gen=generation,
                                rows=[row_message(row, tone) for row in rows]):
                session.rows = rows

    def missing_index(self, session):
        """Return the row for an index that cannot be used, with a build behind it if it promises one.

        A query starts at most one build per opening, and none after a failed one: every key asks
        again, and so does the end of every build.
        """
        if "index" not in self.running:
            if session.index_error or session.index_requested:
                reason = session.index_error or "The file index is missing or out of date"
                return Suggestion("message", "File suggestions unavailable", f"Reopen to try again · {reason}")
            session.index_requested = True
            self.start_job("index", self.refresh_index, self.index_refreshed)
        session.awaits_index = True
        return engine.BUILDING_INDEX

    def run_activation(self, activation, session, suggestion, mode):
        if self.abandoned.is_set():
            return
        ended = True  # Also if it fails, which the worker reports.
        try:
            ended = self.carry_out(activation.request, session, suggestion, mode)
        finally:
            # Otherwise it stays listed for the exit to name, which may also have kept back its effect.
            if ended and not self.abandoned.is_set():
                self.activations.remove(activation)

    def carry_out(self, request, session, suggestion, mode):
        """Do what the row does; return False if the exit dropped a quick action."""
        def send_effect(decision):
            if self.abandoned.is_set():
                return False
            fields = {name: getattr(decision, name) for name in protocol.EFFECTS[decision.effect]}
            return self.stream.send("effect", session=request["session"], gen=request["gen"],
                                    effect=decision.effect, **fields)

        if suggestion is None:
            send_effect(Decision("none"))
            return True
        decision = engine.decide(suggestion, request["key"], mode)
        if decision.after_close:
            try:
                # Before the close: afterwards only a notification could tell that the program was removed.
                require_quick_action(suggestion.value)
            except ValueError as error:
                send_effect(Decision("error", message=str(error)))
                return True
            # The window may still be there if the event was not written, and also while it is on its way.
            if not send_effect(decision):
                return False
            hidden = self.wait_hidden(session)
            # A write that waited until the exit comes too late as well.
            if self.abandoned.is_set() or (not hidden and self.stopping.is_set()):
                return False
            if not hidden:
                self.actions.notify("The launcher window did not close, so the action was not run")
                return True
            outcome = engine.carry_out(decision, self.actions)
            if outcome.effect == "error":
                # The window, and with it the status line, is already gone.
                self.actions.notify(outcome.message)
            return True
        outcome = engine.carry_out(decision, self.actions)
        if outcome.path_gone:
            self.search.check_paths = True  # Before the error, so that no query sent after it finds the path.
        send_effect(outcome)
        if outcome.path_gone:
            self.stream.send("changed", modes=["files"])
        if decision.refresh_rates:
            with self.lock:
                self.rates_announced = True
                self.send_status("Refreshing currency rates…")
                # A download that already runs answers this request as well.
                self.start_job("rates", lambda: engine.exchange_rates(force=True), self.rates_refreshed)
        return True

    # Background jobs

    def send_status(self, text, tone="info"):
        if self.session:
            self.stream.send("status", text=text, tone=tone)

    def start_job(self, kind, work, done):
        """Run work in the background unless a job of this kind runs; then done(result, error), locked."""
        with self.lock:
            if kind not in self.running:
                self.running.add(kind)
                self.workers[kind].submit(self.run_job, kind, work, done)

    def run_job(self, kind, work, done):
        result = failure = None
        try:
            result = work()
        except Exception as error:
            failure = error
        with self.lock:
            self.running.discard(kind)
            if not self.stopping.is_set():
                done(result, failure)

    def cache_changed(self, path):
        """Tell whether a file changed since the last call for it."""
        signature = file_signature(path)
        changed = self.signatures.get(path) != signature
        self.signatures[path] = signature
        return changed

    def reload_rates(self):
        if self.cache_changed(resolve_paths().rate_cache):
            self.search.rates = engine.read_rate_cache()

    def applications_listed(self, applications, error):
        if error:
            self.send_status(str(error), "error")
        elif sorted(applications) != sorted(self.search.applications):
            self.search.set_applications(applications)
            self.stream.send("changed", modes=["main"])

    def refresh_index(self):
        """Bring the file index up to date; return whether it changed."""
        if not engine.index_needs_refresh():
            return False
        deadline = time.monotonic() + INDEX_WAIT_LIMIT
        while (built := engine.refresh_file_index(self.stopping)) is not None:
            if built:
                # The search roots may have been edited while the index was built.
                current = engine.index_is_current()
            else:
                # Another process builds it. Nothing announces its end, and the list has to update by itself.
                self.stopping.wait(INDEX_WAIT_STEP)
                current = not engine.index_needs_refresh()
            if current:
                return True
            if time.monotonic() >= deadline:
                raise TimeoutError("The file index is still being built")
        return False

    def index_refreshed(self, changed, error):
        session = self.session
        # Rows that announce a build are asked again however it ended, or they would stay.
        awaited = session and session.awaits_index
        if session:
            session.awaits_index = False
        if error:
            if session:
                session.index_error = str(error)
            self.send_status(str(error), "error")
        elif session and index_signature() != session.answered_index:
            # Another process built it before this job looked, but after the rows were sent.
            changed = True
        if changed or awaited:
            self.stream.send("changed", modes=["files"])

    def rates_refreshed(self, result, error):
        announced, self.rates_announced = self.rates_announced, False
        before = self.search.rates
        # The job's own rates may be older than the file: another process can have written it, and
        # an opening can have read it, since the job did. A download is in the file as well.
        self.reload_rates()
        if error:
            self.search.rate_status = "offline cache" if self.search.rates else ""
        else:
            self.search.rate_status = result[1]
        if error:
            status = str(error), "error"
        elif self.search.rate_status == "offline cache":
            status = OFFLINE_STATUS, "warning"
        elif announced or self.search.rate_status != "cached" or self.search.rates != before:
            status = "", "info"
        else:
            return  # The rates were still fresh.
        self.stream.send("changed", modes=RATE_MODES)
        self.send_status(*status)

    def scan_repositories(self, session):
        if session.scan.is_set():
            return
        paths, failure = None, ""
        try:
            paths = engine.discover_repositories(session.scan)
        except Exception as error:
            failure = str(error)
        with self.lock:
            # Set by close and by a newer session, whose own state must stay untouched.
            if session.scan.is_set():
                return
            self.search.repos_loading = False
            self.search.repo_error = failure
            if paths is not None:
                self.search.repositories = paths
            self.stream.send("changed", modes=["repos"])


def read_requests(requests, lines, ended):
    """Pass on (line, time of receipt), and report the end of input before the last ones are handled.

    The time is taken here because the dispatching thread can be waiting for the lock.
    """
    try:
        with open(requests, "rb") as stream:
            for line in protocol.request_lines(stream):
                lines.put((line, time.monotonic_ns()))
    finally:
        ended.put(INPUT_ENDED)
        lines.put(None)


def serve(helper, lines, ended):
    """Start the helper and handle requests until the input ends; then report the exit status."""
    status = 1
    try:
        helper.start()
        while (received := lines.get()) is not None:
            helper.handle(*received)
        status = 0
    finally:
        ended.put(status)


def main():
    requests, events = take_protocol_streams()
    try:
        actions = actions_from_environment()
    except ValueError as error:
        print(f"Launcher helper: {error}", file=sys.stderr)
        return 2
    ended = SimpleQueue()  # Its put() is safe in a signal handler.
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: ended.put(0))
    lines = SimpleQueue()
    # Before everything that can wait, so the end of the input is noticed during the start as well.
    threading.Thread(target=read_requests, args=(requests, lines, ended), name="input", daemon=True).start()
    trace = Trace(os.environ.get("LAUNCHER_TRACE"))  # Before the working directory changes.
    leave_caller_session()
    helper = Helper(EventStream(events, trace), trace, actions)
    # The main thread does nothing else, so a blocked request or pipe cannot delay the exit.
    threading.Thread(target=serve, args=(helper, lines, ended), name="requests", daemon=True).start()
    status = ended.get()
    deadline = time.monotonic() + SHUTDOWN_LIMIT
    if status is INPUT_ENDED:
        try:
            status = ended.get(timeout=DISPATCH_LIMIT)
        except Empty:
            status = 0  # The start still waits, or QML keeps the pipe open but does not read.
    helper.shutdown(deadline)
    reporter = threading.Thread(target=helper.report_dropped, args=(lines,), name="report", daemon=True)
    reporter.start()
    reporter.join(REPORT_LIMIT)
    # A plain return would wait for a thread that still downloads or writes to a full pipe.
    os._exit(status)


if __name__ == "__main__":
    sys.exit(main())

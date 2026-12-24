#!/usr/bin/env python3
"""Use the launcher by hand in a nested session, for exploratory reviews.

The session is the one of tests/nested/session.py: a real Hyprland that cannot reach the desktop. This file adds
a home with made-up data and starts the launcher only with recorded actions, so nothing a reviewer activates
runs. Keys go through the compositor, as from a keyboard; there is no pointer.

    session=$(python3 -B tests/nested/review.py start --dir <folder>)
    python3 -B tests/nested/review.py launcher "$session" toggle
    python3 -B tests/nested/review.py type "$session" "qxal"
    python3 -B tests/nested/review.py key "$session" Down Return
    python3 -B tests/nested/review.py look "$session"
    python3 -B tests/nested/review.py shot "$session" <file.png>
    python3 -B tests/nested/review.py stop "$session"

A launcher that limits builds by holding a slot until every process of a command has ended, as t3-build does,
keeps that slot for the whole life of the session. Run only `start` through it, and the other commands plainly:
they only talk to the session, and a second command of that launcher would wait for the slot for ever.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import sys

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))

from backend.engine import CURRENCIES, repository_path_allowed  # noqa: E402
from tests.nested import session as nested  # noqa: E402
from tests.support import clipboard_database, desktop_entry, file_index, quick_action_scripts, rate_cache, write_text  # noqa: E402

LAUNCHER = PROJECT / "bin/quickshell-launcher"
CONFIG = PROJECT / "quickshell/launcher/shell.qml"
FIXTURES = Path(__file__).with_name("fixtures")
NAMESPACE = "quickshell-launcher"
SETTINGS = "review.json"

APPLICATIONS = (
    ("alpha", "Qxalpha Editor", "Exec=true\nComment=Edits text\n"),
    ("beta", "Qxbeta Monitor", "Exec=true\nTerminal=true\nComment=Shows processes in a terminal\n"),
    ("gamma", "Qxgamma Notes", "Exec=true\nComment=Keeps notes\n"),
    ("epsilon", "Qxepsilon Viewer with a very long name that does not fit into one row of the launcher window",
     "Exec=true\nComment=Shows pictures, documents and everything else that has a long description as well\n"),
    *((f"tool{number:02}", f"Qxtool {number:02}", f"Exec=true\nComment=Tool number {number}\n")
      for number in range(1, 13)),
)
DOCUMENTS = (
    "report.txt", "holiday.txt", "budget 2031.ods", "sub/budget.txt", "sub/meeting notes.md", "sub/deep/plan.pdf",
    "pictures/garden.png", "pictures/Zürich übersicht.jpg", ".hidden/settings.conf",
    "a file with a very long name that goes on and on to see how the launcher cuts and explains it.txt",
    *(f"archive/letter {number:02}.txt" for number in range(1, 16)),
)
CLIPBOARD = (
    "oldest entry", "a line\nand a second line\nand a third", "https://example.org/a/path?with=query",
    "repeated entry", "meeting at ten", "repeated entry", "Grüße aus Zürich", "x" * 400, "newest entry",
)
REPOSITORIES = ("github/garden-planner", "github/launcher-notes", "github/weather-station", "work/reports")


def build_home(home):
    """Fill the home of a session with applications, files, clipboard entries, repositories and rates."""
    system = home / "system"
    for name, title, extra in APPLICATIONS:
        desktop_entry(system, name, title=title, extra=extra)
    flatpak = home / ".local/share/flatpak/exports/share"
    desktop_entry(flatpak, "org.example.Delta", title="Qxdelta Flatpak", extra="Exec=true\nIcon=org.example.Delta\n")
    for source, target in (("index.theme", system / "icons/hicolor/index.theme"),
                           ("theme-icon.svg", flatpak / "icons/hicolor/scalable/apps/org.example.Delta.svg")):
        target.parent.mkdir(parents=True)
        shutil.copy(FIXTURES / source, target)

    documents = home / "documents"
    files = [write_text(documents / name, name) for name in DOCUMENTS]
    write_text(home / ".config/quickshell-launcher/search-roots", f"{documents}\n")
    quick_action_scripts(home / ".config")
    cache = home / ".cache/quickshell-launcher"
    file_index(cache, files, [documents])
    write_text(cache / "exchange-rates.json", json.dumps(rate_cache(CURRENCIES)))
    clipboard_database(home / ".clipboard.sqlite", list(CLIPBOARD))
    for name in REPOSITORIES:
        (home / "repos" / name / ".git").mkdir(parents=True)


def clear_home(home):
    # The compositors write their shader caches at any time; removing those while they are written fails.
    entries = [entry for entry in home.iterdir() if entry.name != ".cache"]
    if (cache := home / ".cache").is_dir():
        entries += [entry for entry in cache.iterdir() if not entry.name.startswith("mesa_shader_cache")]
    for entry in entries:
        shutil.rmtree(entry) if entry.is_dir() else entry.unlink()


def launcher_environment(home):
    return {
        "PATH": os.environ["PATH"],
        "XDG_DATA_DIRS": str(home / "system"),
        # Never without this one: it is what keeps an activation from running.
        "LAUNCHER_ACTIONS": f"record:{home / 'intents.jsonl'}",
        "LAUNCHER_TRACE": str(home / "trace.jsonl"),
        "LAUNCHER_OFFLINE": "1",
        "LAUNCHER_REPO_ROOT": str(home / "repos"),
    }


def read_lines(path):
    text = path.read_text() if path.exists() else ""
    return [json.loads(line) for line in text[:text.rfind("\n") + 1].splitlines()]


def launcher(session, *arguments):
    environment = json.loads((session.directory / SETTINGS).read_text())
    return session.run([LAUNCHER, *arguments], environment=environment)


def start(options):
    session = nested.NestedSession.start(options.dir, environment={"LC_ALL": "C.UTF-8", "LANGUAGE": "en"},
                                         detached=True)
    build_home(session.home)
    (session.directory / SETTINGS).write_text(json.dumps(launcher_environment(session.home)))
    if not repository_path_allowed(str(session.home / "repos")):
        print("review: the repository scan skips this session's folder; choose --dir outside a folder called tmp",
              file=sys.stderr)
    print(session.directory)


def look(session):
    """Print what a user could see and what the launcher would have done."""
    snapshot = session.run(["qs", "ipc", "-p", CONFIG, "call", "launcher", "snapshot"]).stdout.strip()
    try:
        snapshot = json.loads(snapshot)
    except ValueError:
        snapshot = None  # No instance, or one that is still loading.
    print(json.dumps({
        "status": launcher(session, "status").stdout.strip(),
        "windows": len(session.find_layers(NAMESPACE)),
        "snapshot": snapshot,
        "intents": read_lines(session.home / "intents.jsonl"),
    }, indent=2))


def reset(session):
    launcher(session, "stop")
    clear_home(session.home)
    build_home(session.home)


def main(arguments):
    command = []
    if "--" in arguments:
        split = arguments.index("--")
        arguments, command = arguments[:split], arguments[split + 1:]
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("start", help="start a session with made-up data and print its directory") \
        .add_argument("--dir", help="parent of the session directory; not below a folder called tmp")
    for name, text, rest in (
            ("launcher", "call bin/quickshell-launcher with recorded actions: toggle, open, close, stop, status …", "*"),
            ("key", 'press keys in order, such as Down, Return, Escape, Tab, BackSpace or "ctrl+z"', "+"),
            ("type", "type a text", 1),
            ("shot", "write a screenshot of the session to this PNG file", 1),
            ("look", "print the launcher's state and every recorded action as JSON", 0),
            ("run", "run a command inside the session: run SESSION -- COMMAND…", 0),
            ("reset", "stop the launcher and restore the made-up data", 0),
            ("stop", "stop the launcher and the session and delete its directory", 0)):
        added = commands.add_parser(name, help=text)
        added.add_argument("session")
        if rest:
            added.add_argument("values", nargs=rest)
    options = parser.parse_args(arguments)
    if (options.action == "run") != bool(command):
        parser.error("use: run SESSION -- COMMAND…")
    try:
        if options.action == "start":
            start(options)
            return 0
        session = nested.NestedSession(options.session)
        if options.action == "launcher":
            result = launcher(session, *options.values)
        elif options.action == "run":
            result = session.run(command)
        else:
            result = None
            if options.action == "key":
                session.press(*options.values)
            elif options.action == "type":
                session.type_text(options.values[0])
            elif options.action == "shot":
                print(session.screenshot(Path(options.values[0]).resolve()))
            elif options.action == "look":
                look(session)
            elif options.action == "reset":
                reset(session)
            elif options.action == "stop":
                launcher(session, "stop")
                session.stop()
                session.remove()
        if result is not None:
            sys.stdout.write(result.stdout)
            sys.stderr.write(result.stderr)
            return result.returncode if result.returncode >= 0 else 128 - result.returncode
        return 0
    except (nested.SessionError, ValueError, OSError) as error:
        print(f"review: {error}", file=sys.stderr)
        return 125


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

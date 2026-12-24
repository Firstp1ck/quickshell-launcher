"""Command line of the backend: python3 -m backend.cli <command>."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
import sys

from backend import engine, migrate
from backend.actions import actions_from_environment


def report(line):
    """Print a line; once nobody reads the output any more, discard it and the rest."""
    try:
        print(line, flush=True)
    except BrokenPipeError:
        # The unwritten line stays buffered and is flushed again at exit, which must not fail either.
        null = os.open(os.devnull, os.O_WRONLY | os.O_CLOEXEC)
        os.dup2(null, sys.stdout.fileno())
        os.close(null)


def refresh_data():
    """Refresh rates and the file index in parallel; the output is that of the Wofi launcher."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(engine.exchange_rates, force=True), pool.submit(engine.refresh_file_index)]
        failed = False
        for job in jobs:
            try:
                result = job.result()
                if isinstance(result, tuple):
                    data, status = result
                    report(f"Rates: {data.get('source', 'ECB')}, {data['date']}, {len(data['rates'])} currencies {status}")
                else:
                    report("File index refreshed" if result else "File indexing already in progress")
            except Exception as error:
                print(f"Launcher refresh: {error}", file=sys.stderr)
                failed = True
        return 1 if failed else 0


def report_import_failures(results):
    failures = {name: result for name, result in results.items() if result.startswith(migrate.FAILED)}
    for name, result in failures.items():
        print(f"Import of {name} {result}", file=sys.stderr)
    return bool(failures)


def import_wofi():
    results, imported = migrate.import_from_wofi()
    if not imported:
        report("Already imported; nothing changed. Recorded results:")
    for name, result in results.items():
        report(f"{name}: {result}")
    return 1 if report_import_failures(results) else 0


def main(arguments=None):
    parser = argparse.ArgumentParser(prog="python3 -m backend.cli", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("refresh-data", help="Refresh rates and the fuzzy file index")
    quick_action = commands.add_parser("quick-action", help="Wait until the launcher is hidden, then run an action")
    quick_action.add_argument("name", choices=engine.QUICK_ACTIONS)
    commands.add_parser("import-wofi", help="Import histories and caches of the Wofi launcher once")
    args = parser.parse_args(arguments)

    actions = None
    try:
        actions = actions_from_environment()
        if args.command == "quick-action":
            actions.run_quick_action(args.name)
            return 0
        if args.command == "import-wofi":
            return import_wofi()
        try:
            report_import_failures(migrate.import_from_wofi()[0])
        except Exception as error:
            # Without the import the launcher only starts with fresh caches.
            print(f"Launcher import: {error}", file=sys.stderr)
        return refresh_data()
    except Exception as error:
        message = f"{args.command} failed: {error}"
        print(f"quickshell-launcher: {message}", file=sys.stderr)
        if actions is not None:
            try:
                actions.notify(message)
            except OSError as notify_error:
                print(f"quickshell-launcher: notification failed: {notify_error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

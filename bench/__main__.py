"""Measures the launcher on generated data, or compares two results."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from bench import helper_level, stats, window_level
from bench.data import Data
from tests.nested import session as nested
from tests.support import PROJECT

WORK = Path("/mnt/SSD_NVME_4TB/Development/Build/tmp")
SKIPPED = 77
REPETITIONS = {
    "quick": {"helper": {"starts": 3, "cold": 1, "rounds": 1, "repeats": 5},
              "window": {"cold": 2, "warm": 5, "rounds": 1, "repeats": 5, "memory": 1}},
    "full": {"helper": {"starts": 20, "cold": 15, "rounds": 10, "repeats": 3},
             "window": {"cold": 15, "warm": 25, "rounds": 2, "repeats": 10, "memory": 5}},
}


def note(text):
    print(f"bench: {text}", file=sys.stderr, flush=True)


def output_of(*command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() or None if result.returncode == 0 else None


def versions():
    return {
        "quickshell": output_of("qs", "--version"),
        "qt": output_of("/usr/lib/qt6/bin/qtpaths", "--qt-version") or output_of("qtpaths6", "--qt-version"),
        "python": platform.python_version(),
        "fzf": output_of("fzf", "--version"),
    }


def commit():
    revision = output_of("git", "-C", str(PROJECT), "rev-parse", "HEAD")
    changed = output_of("git", "-C", str(PROJECT), "status", "--porcelain")
    return f"{revision}, with uncommitted changes" if changed else revision


def measure(mode):
    """Return the report and the missing tools of the window level."""
    repetitions = REPETITIONS[mode]
    report = {"format": 1, "commit": commit(), "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "mode": mode, "versions": versions(), "load_before": os.getloadavg()[0]}
    missing = nested.missing_tools()
    parent = WORK if WORK.is_dir() else None
    # The repository scan skips everything below a directory called tmp, so these lie in the checkout.
    with (tempfile.TemporaryDirectory(prefix="launcher-bench-", dir=parent) as directory,
          tempfile.TemporaryDirectory(prefix=".bench-repositories-", dir=PROJECT) as repositories):
        directory = Path(directory)
        note(f"generating the data in {directory}")
        data = Data(directory, Path(repositories))
        report["data"] = data.description()
        note("measuring the helper")
        home = data.home(directory / "helper")
        level = helper_level.HelperLevel(home)
        values = level.measure(**repetitions["helper"])
        data.verify_index(home)
        # Includes the Flatpak applications of this computer, which the launcher always adds.
        report["data"]["applications_listed"] = level.applications
        if not missing:
            note("measuring the window in a nested session")
            values |= window_level.run(data, directory, **repetitions["window"])
    report["load_after"] = os.getloadavg()[0]
    report["measures"] = {name: stats.summary(what, "MiB" if name.startswith("memory.") else "ms", numbers)
                          for (name, what), numbers in values.items()}
    return report, missing


def run(options):
    if missing := [tool for tool in helper_level.TOOLS if shutil.which(tool) is None]:
        print(f"skipped: missing {', '.join(missing)}")
        return SKIPPED
    mode = "quick" if options.quick else "full"
    target = options.out or Path(tempfile.gettempdir()) / f"launcher-bench-{mode}-{datetime.now():%Y%m%d-%H%M%S}.json"
    if not target.parent.is_dir():
        raise SystemExit(f"bench: no such directory: {target.parent}")
    begin = time.monotonic()
    report, missing = measure(mode)
    target.write_text(json.dumps(report, indent=2) + "\n")
    print(stats.report_table(report))
    print(f"\n{mode} run of {report['commit']}, {time.monotonic() - begin:.0f} s, "
          f"load {report['load_before']:.1f} to {report['load_after']:.1f}\n{target}")
    if missing:
        print(f"skipped: missing {', '.join(missing)} for the window level")
        return SKIPPED
    return 0


def compare(options):
    before, after = (json.loads(path.read_text()) for path in (options.before, options.after))
    print(f"before: {before['commit']}, {before['date']}\nafter:  {after['commit']}, {after['date']}\n")
    print(stats.comparison_table(before, after))
    for difference in stats.differences(before, after):
        print(f"\nnot the same in both: {difference}")
    print(f"\nMarked are changes of at least {stats.SMALLEST_CHANGE:.0%} where each median lies outside the p10 to p90 "
          f"range of the other run,\nwith at least {stats.FEWEST_VALUES} values each. Everything else can be noise.")
    return 0


def main(arguments):
    if arguments[:1] == ["compare"]:
        parser = argparse.ArgumentParser(prog="./dev.sh bench compare")
        parser.add_argument("before", type=Path)
        parser.add_argument("after", type=Path)
        return compare(parser.parse_args(arguments[1:]))
    parser = argparse.ArgumentParser(prog="./dev.sh bench", description=__doc__,
                                     epilog="./dev.sh bench compare BEFORE AFTER compares two results.")
    parser.add_argument("--quick", action="store_true", help="few repetitions, about a minute")
    parser.add_argument("--out", type=Path, help="the JSON file to write (default: a new one in the temporary directory)")
    return run(parser.parse_args(arguments))


if __name__ == "__main__":
    # An exception, unlike the default action, removes the temporary directories and ends the session.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    sys.exit(main(sys.argv[1:]))

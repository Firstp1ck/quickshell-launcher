#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

usage() {
    cat <<'EOF'
Usage: ./dev.sh <command>

  help                      Show this text.
  nested-smoke              Run the smoke test of the nested live session.
  nested start [options]    Start an isolated Hyprland session, print its directory.
  nested run <session> [--background] [--timeout SECONDS] -- <command…>
                            Run a command inside the session.
  nested status <session>   Say whether the session is up (exit status 0 or 1).
  nested stop <session> [--remove]
                            End the session and check that nothing is left.

"./dev.sh nested <command> --help" lists the options.
EOF
}

case "${1:-help}" in
    help | -h | --help)
        usage
        ;;
    nested-smoke)
        cd -- "$root"
        exec python3 -B -m unittest tests.nested.test_smoke -v
        ;;
    nested)
        shift
        exec python3 -B "$root/tests/nested/session.py" "$@"
        ;;
    *)
        printf 'Unknown command: %s\n\n' "$1" >&2
        usage >&2
        exit 2
        ;;
esac

#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
qt=/usr/lib/qt6/bin
# The exit status of a step whose tools are missing.
SKIPPED=77

usage() {
    cat <<'EOF'
Usage: ./dev.sh <command>

  help                      Show this text.
  check [--allow-skips]     Run lint, test, qml-test, nested-smoke and nested-live; stop at the first failure.
                            A step that lacks its tools counts as a failure in the end, unless skips are allowed.
  lint                      Check the QML files, the shell scripts and the syntax of the Python files.
  test                      Run all Python tests except the nested ones.
  qml-test                  Run the interface tests without a window.
  render <folder>           Draw the interface in every state to PNG files.
  bench [--quick] [--out <file>]
                            Time the launcher on generated data: the helper alone, then the window in a nested
                            session. Not part of check.
  bench compare <before.json> <after.json>
                            Compare two results of bench.
  nested-smoke              Run the smoke test of the nested live session.
  nested-live               Run the launcher's live tests in nested sessions.
                            LAUNCHER_EVIDENCE=<folder> keeps their screenshots.
  nested start [options]    Start an isolated Hyprland session, print its directory.
  nested run <session> [--background] [--timeout SECONDS] -- <command…>
                            Run a command inside the session.
  nested status <session>   Say whether the session is up (exit status 0 or 1).
  nested stop <session> [--remove]
                            End the session and check that nothing is left.

"./dev.sh nested <command> --help" lists the options.
EOF
}

misuse() {
    printf '%s\n\n' "$1" >&2
    usage >&2
    exit 2
}

# skip <missing tool…>
skip() {
    local tools
    printf -v tools '%s, ' "$@"
    printf 'skipped: missing %s\n' "${tools%, }"
    exit "$SKIPPED"
}

# The programs of Qt 6; those on PATH can be the ones of Qt 5.
qt_tool() {
    PATH=$qt:$PATH command -v "$1"
}

lint() {
    local qmllint cache status=0 missing=()
    qmllint=$(qt_tool qmllint) || missing+=("qmllint of Qt 6")
    command -v shellcheck >/dev/null || missing+=(shellcheck)
    ((${#missing[@]} == 0)) || skip "${missing[@]}"
    "$qmllint" quickshell/launcher/*.qml
    shellcheck dev.sh bin/quickshell-launcher
    cache=$(mktemp -d)
    PYTHONPYCACHEPREFIX=$cache python3 -m compileall -q backend bench tests || status=$?
    rm -r -- "$cache"
    return "$status"
}

python_tests() {
    local file modules=()
    for file in tests/test_*.py; do
        file=${file%.py}
        modules+=("${file//\//.}")
    done
    python3 -B -m unittest "${modules[@]}"
}

qml_tests() {
    local runner
    runner=$(qt_tool qmltestrunner) || skip "qmltestrunner of Qt 6"
    QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software "$runner" -input tests/qml
}

# nested_tests <module> <expression for the list of its missing tools>
nested_tests() {
    local missing
    missing=$(python3 -B -c "from tests.nested import session, test_live; print(', '.join($2))")
    if [[ -n $missing ]]; then
        skip "$missing"
    fi
    python3 -B -m unittest "$1" -v
}

check() {
    local allow_skips=$1 step status skipped=()
    for step in lint test qml-test nested-smoke nested-live; do
        printf '\n== %s\n' "$step"
        status=0
        # A process of its own: errexit is off inside a function whose status is tested.
        ./dev.sh "$step" || status=$?
        if ((status == SKIPPED)); then
            skipped+=("$step")
        elif ((status)); then
            printf '\ncheck: %s failed with status %s\n' "$step" "$status" >&2
            return 1
        fi
    done
    if ((${#skipped[@]})); then
        printf '\ncheck: passed, but did not run: %s\n' "${skipped[*]}" >&2
        [[ $allow_skips == yes ]]
        return
    fi
    printf '\ncheck: passed\n'
}

command=${1:-help}
case $command in
    help | -h | --help)
        usage
        exit
        ;;
    nested)
        shift
        exec python3 -B "$root/tests/nested/session.py" "$@"
        ;;
    bench)
        shift
        # -P keeps the working directory, where the paths in the arguments belong, out of the module search.
        PYTHONPATH=$root exec python3 -B -P -m bench "$@"
        ;;
    render)
        (($# == 2)) || misuse "render takes one folder"
        qt_tool qmltestrunner >/dev/null || skip "qmltestrunner of Qt 6"
        exec python3 -B "$root/tests/render_views.py" "$2"
        ;;
    check)
        (($# == 1)) || [[ $# -eq 2 && $2 == --allow-skips ]] || misuse "check takes only --allow-skips"
        ;;
    lint | test | qml-test | nested-smoke | nested-live)
        (($# == 1)) || misuse "$command takes no arguments"
        ;;
    *)
        misuse "Unknown command: $command"
        ;;
esac

cd -- "$root"
case $command in
    check) check "$([[ $# -eq 2 ]] && echo yes || echo no)" ;;
    lint) lint ;;
    test) python_tests ;;
    qml-test) qml_tests ;;
    nested-smoke) nested_tests tests.nested.test_smoke "session.missing_tools()" ;;
    nested-live) nested_tests tests.nested.test_live test_live.MISSING ;;
esac

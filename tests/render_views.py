#!/usr/bin/env python3
"""Draw the launcher in every named scene to PNG files, without opening a window.

Usage: tests/render_views.py FOLDER [SCENE...]
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SIZE, SMALL = (600, 500), (480, 360)
SECONDS = 60 # for one process
PROCESSES, PART = 4, 6 # scenes in one process
# The program on PATH can be the one of Qt 5.
RUNNER = shutil.which("qmltestrunner", path="/usr/lib/qt6/bin") or "qmltestrunner"

# scene: (sequence in tests/fixtures/protocol, what happens after it, window size, scale factor)
SCENES = {
    "main": ("main", "", SIZE, 1),
    "main-applications": ("main", "for (let i = 0; i < 9; i++) keyClick(Qt.Key_Down); mouseMove(stage.row(10))", SIZE, 1),
    "main-typing": ("main-typing", "", SIZE, 1),
    "main-first-opening": (None, "stage.app.show()", SIZE, 1),
    "files": ("files", "", SIZE, 1),
    "files-building": ("files-building", "", SIZE, 1),
    "calculator": ("calculator", "", SIZE, 1),
    "calculator-invalid": ("calculator-invalid", "", SIZE, 1),
    "conversions": ("conversions", "", SIZE, 1),
    "currency-offline": ("currency-offline", "", SIZE, 1),
    "clipboard": ("clipboard", "", SIZE, 1),
    "clipboard-tooltip": ("clipboard", "mouseMove(stage.row(0)); wait(700)", SIZE, 1),
    "repos-scanning": ("repos-scanning", "", SIZE, 1),
    "quick-actions": ("quick-actions", "", SIZE, 1),
    "quick-session": ("quick-session", "mouseMove(stage.findChild('back'))", SIZE, 1),
    "error-status": ("error-status", "", SIZE, 1),
    "helper-stopped": ("helper-stopped", "", SIZE, 1),
    "helper-unavailable": ("helper-stopped", "for (let i = 0; i < 2; i++) { stage.app.helperStarted(); stage.app.helperStopped() }", SIZE, 1),
    "currency-typo": ("currency-typo", "", SIZE, 1),
    "long-text": ("long-text", "", SIZE, 1),
    "long-text-tooltip": ("long-text", "mouseMove(stage.row(0)); wait(700)", SIZE, 1),
    "tooltip-at-the-bottom": ("long-text", "mouseMove(stage.row(2)); wait(700)", SMALL, 1),
    "status-tooltip": ("long-text", "mouseMove(stage.findChild('strip')); wait(700)", SMALL, 1),
    "updating": ("files", "stage.findChild('search').text = 'repo'", SIZE, 1),
    "small-main": ("main", "", SMALL, 1),
    "small-currency-offline": ("currency-offline", "", SMALL, 1),
    "small-long-text": ("long-text", "keyClick(Qt.Key_Up)", SMALL, 1),
    "main-scale-1.25": ("main", "", SIZE, 1.25),
    "main-scale-1.5": ("main", "", SIZE, 1.5),
    "main-scale-2": ("main", "", SIZE, 2),
}

PAGE = """
import QtQuick
import QtTest
import "%(tests)s"

TestCase {
    id: suite
    name: "Render"
    when: windowShown
    visible: true
    width: 600
    height: 500

    Component { id: stages; Stage { test: suite } }

    // Invented icons. The application without one shows the glyph.
    function icon(name) {
        const word = name.split("/").pop()
        const color = ["#f38ba8", "#a6e3a1", "#fab387", "#89b4fa", "#cba6f7"][word.length %% 5]
        return "data:image/svg+xml;utf8," + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
            + '<rect x="2" y="2" width="28" height="28" rx="7" fill="' + color + '"/><circle cx="16" cy="16" r="7" fill="#11111b"/></svg>')
    }

    function test_render_data() { return %(rows)s }
    function test_render(data) {
        // Tooltips stay inside the window, so it needs the size of the scene.
        suite.width = data.width
        suite.height = data.height
        mouseMove(suite, 1, 1)
        const stage = createTemporaryObject(stages, suite, {width: data.width, height: data.height})
        stage.app.iconSource = icon
        if (data.fixture) stage.play(data.fixture)
        waitForRendering(stage.app, 200)
        scenes[data.tag](stage)
        // Longer than the delay of the message about a long wait.
        wait(300)
        if (data.scale === 1) grabImage(stage).save(data.file)
        else {
            // grabImage() shrinks the picture to one pixel per unit, but it is the only one that has the tooltips.
            let saved = false
            stage.grabToImage(result => { result.saveToFile(data.file); saved = true })
            tryVerify(() => saved)
        }
    }
    readonly property var scenes: ({%(scenes)s})
}
"""


def draw(rows, scale):
    page = PAGE % {
        "tests": (ROOT / "tests/qml").as_uri(), "rows": json.dumps(rows),
        "scenes": ", ".join(f"{json.dumps(row['tag'])}: stage => {{ {SCENES[row['tag']][1]} }}" for row in rows)}
    with tempfile.TemporaryDirectory() as temporary:
        source = Path(temporary) / "tst_render.qml"
        source.write_text(page)
        done = subprocess.run([RUNNER, "-input", source], timeout=SECONDS, capture_output=True, text=True,
                              env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software",
                                   "QT_SCALE_FACTOR": str(scale)})
    missing = [row["file"] for row in rows if not Path(row["file"]).is_file()]
    if done.returncode or missing or "WARN" in done.stdout:
        sys.exit(done.stdout + done.stderr + "".join(f"\nmissing: {each}" for each in missing))
    return rows


def render(folder, scenes):
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    groups = {}
    for scene in dict.fromkeys(scenes):
        fixture, _, (width, height), scale = SCENES[scene]
        file = folder / f"{scene}.png"
        file.unlink(missing_ok=True)
        groups.setdefault(scale, []).append({"tag": scene, "fixture": fixture, "width": width, "height": height, "scale": scale, "file": str(file)})
    # The scale factor holds for a whole process. Most of the time is waiting, so a few processes run side by side.
    parts = [(rows[start:start + PART], scale) for scale, rows in groups.items() for start in range(0, len(rows), PART)]
    with ThreadPoolExecutor(PROCESSES) as pool:
        for rows in pool.map(lambda part: draw(*part), parts):
            print(*(row["file"] for row in rows), sep="\n")


if __name__ == "__main__":
    if len(sys.argv) < 2 or not set(sys.argv[2:]) <= set(SCENES):
        sys.exit(__doc__ + "\nScenes: " + ", ".join(SCENES))
    render(sys.argv[1], sys.argv[2:] or SCENES)

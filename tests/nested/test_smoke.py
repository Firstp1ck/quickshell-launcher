import struct
import time
import unittest
from pathlib import Path

from tests.nested import session as nested

SMOKE = Path(__file__).with_name("smoke.qml")


@unittest.skipIf(nested.missing_tools(), "missing tools: " + ", ".join(nested.missing_tools()))
class NestedSessionSmokeTest(unittest.TestCase):
    def wait_for(self, read, expected, timeout=10):
        deadline = time.monotonic() + timeout
        while (value := read()) != expected and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(value, expected)

    def test_session_drives_quickshell_and_leaves_nothing_behind(self):
        session = nested.NestedSession.start(
            environment={"SMOKE_VARIABLE": "kept"}, files={"fixtures/note.txt": "fixture"})
        self.addCleanup(session.stop)
        self.assertEqual(session.status(), (True, ""))
        self.assertTrue(session.processes())

        result = session.run(["sh", "-c", 'cat "$HOME/fixtures/note.txt"; echo "$SMOKE_VARIABLE" >&2; exit 3'])
        self.assertEqual((result.returncode, result.stdout, result.stderr), (3, "fixture", "kept\n"))
        self.assertEqual(session.run(["pgrep", "-c", "-x", "systemd"]).stdout.strip(), "0")
        with self.assertRaisesRegex(nested.SessionError, "killed after"):
            session.run(["sleep", "30"], timeout=0.2)

        quickshell = session.start_quickshell(SMOKE, "nested-smoke")
        self.assertEqual(len(session.find_layers("nested-smoke")), 1)
        session.type_text("Hello, nested -- 42")
        self.wait_for(lambda: session.read_file("typed.txt"), "Hello, nested -- 42")
        session.press("BackSpace")
        self.wait_for(lambda: session.read_file("typed.txt"), "Hello, nested -- 4")
        session.press("ctrl+a", "Delete")
        self.wait_for(lambda: session.read_file("typed.txt"), "")
        session.type_text("Zürich")
        self.wait_for(lambda: session.read_file("typed.txt"), "Zürich")

        png = session.screenshot(session.directory / "smoke.png").read_bytes()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", png[16:24]), nested.OUTPUT_SIZE)
        ppm = session.screenshot(session.directory / "smoke.ppm").read_bytes()
        pixels = ppm[-3 * nested.OUTPUT_SIZE[0] * nested.OUTPUT_SIZE[1]:]
        colors = {pixels[at:at + 3] for at in range(0, len(pixels), 3)}
        self.assertGreater(len(colors), 1)
        self.assertIn(bytes.fromhex("3050a0"), colors)

        added = session.add_output("HEADLESS-TEST")
        self.assertEqual((added["width"], added["height"], added["scale"]), (*nested.OUTPUT_SIZE, 1))
        session.move_cursor_to("HEADLESS-TEST")
        cursor = session.hyprctl_json("cursorpos")
        self.assertGreaterEqual(cursor["x"], added["x"])
        self.assertLess(cursor["x"], added["x"] + added["width"])

        self.assertIsNone(quickshell.poll())
        session.stop()
        self.assertEqual(session.processes(), [])
        self.assertFalse(session.status()[0])
        session.remove()
        self.assertFalse(session.directory.exists())

    def test_isolation_check_rejects_an_unprepared_environment(self):
        # Runs only the check, on the host, where at least the private directories are missing.
        problems = "\n".join(nested.isolation_problems(Path("/nonexistent"), "token"))
        self.assertIn("not the session's private runtime directory", problems)
        self.assertIn("HOME is not the session's private home", problems)


if __name__ == "__main__":
    unittest.main()

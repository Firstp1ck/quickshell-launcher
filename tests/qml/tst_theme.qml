import QtTest
import "../../quickshell/launcher"

// The values Quickshell Calendar uses. A change there is a decision for both.
TestCase {
    name: "Theme"
    Theme { id: theme }

    function test_colors() {
        const expected = {surface: "#11111b", primary: "#96d8ff", ink: "#cdd6f4", muted: "#a6adc8",
                          warning: "#f9e2af", error: "#ff7b92", hover: "#122646"}
        for (const name in expected) compare(theme[name].toString(), expected[name], name)
        verify(Qt.colorEqual(theme.selection, Qt.rgba(150 / 255, 216 / 255, 1, 0.12)))
        verify(Qt.colorEqual(theme.line, Qt.rgba(150 / 255, 216 / 255, 1, 0.22)))
    }
    function test_measures() {
        compare(theme.face, "JetBrainsMono Nerd Font")
        const expected = {unit: 6, radius: 10, inset: 16, body: 14, small: 12, button: 13, field: 34, gap: 10, bar: 3, icon: 32}
        for (const name in expected) compare(theme[name], expected[name], name)
        compare(theme.window, Qt.size(600, 500))
    }
}

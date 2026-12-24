import QtQuick

// The shared names and values are those of Quickshell Calendar; tests/qml/tst_theme.qml pins them.
QtObject {
    readonly property color surface: "#11111b"
    readonly property color primary: "#96d8ff"
    readonly property color ink: "#cdd6f4"
    readonly property color muted: "#a6adc8"
    readonly property color warning: "#f9e2af"
    readonly property color error: "#ff7b92"
    readonly property color hover: "#122646"
    readonly property color selection: Qt.alpha(primary, 0.12)
    readonly property color line: Qt.alpha(primary, 0.22)
    readonly property string face: "JetBrainsMono Nerd Font"
    readonly property int unit: 6
    readonly property int radius: 10
    readonly property int inset: 16
    readonly property int small: 12
    readonly property int button: 13
    readonly property int body: 14
    readonly property int field: 34
    readonly property int strip: 24 // the status line
    readonly property int gap: 10
    readonly property int bar: 3 // the accent beside the selected row

    readonly property size window: Qt.size(600, 500)
    readonly property int row: 46 // a title and a detail
    readonly property int icon: 32
    readonly property int glyph: 22 // drawn in place of a missing icon
    readonly property int tip: 440 // the widest tooltip

    function tone(name) { return name === "error" ? error : name === "warning" ? warning : muted }
}

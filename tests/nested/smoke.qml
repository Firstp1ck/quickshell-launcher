import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland

PanelWindow {
    implicitWidth: 600
    implicitHeight: 200
    color: "#3050a0"
    WlrLayershell.namespace: "nested-smoke"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

    FileView {
        id: typed
        path: Quickshell.env("HOME") + "/typed.txt"
        printErrors: false
    }

    TextInput {
        anchors.fill: parent
        anchors.margins: 40
        focus: true
        color: "white"
        font.pixelSize: 40
        onTextChanged: typed.setText(text)
    }
}

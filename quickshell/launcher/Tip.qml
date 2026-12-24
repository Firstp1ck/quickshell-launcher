import QtQuick
import QtQuick.Controls.Basic

// The full text of something that was cut. Its owner loads it while the pointer is over the text.
ToolTip {
    id: tip
    readonly property Theme theme: Theme {}
    visible: true
    delay: 500
    closePolicy: Popup.NoAutoClose
    // Below its owner, so the text it belongs to stays visible. Without room there it flips to above.
    x: 0
    y: parent ? parent.height + 3 : 0
    width: Math.min(implicitWidth, theme.tip)
    // The default one would show file names and clipboard text as rich text.
    contentItem: LabelText {
        text: tip.text
        font.pixelSize: tip.theme.small
        wrapMode: Text.WrapAtWordBoundaryOrAnywhere
    }
    background: Rectangle {
        radius: tip.theme.unit
        color: tip.theme.surface
        border.color: tip.theme.primary
    }
}

import QtQuick
import QtQuick.Controls.Basic

// The full text of something that was cut. Its owner loads it while the pointer is over the text.
ToolTip {
    id: tip
    required property Theme theme
    // The free height over the owner, from the top of the window, and under it, down to what must stay readable.
    required property real above
    required property real below
    readonly property int space: 3 // to its owner
    readonly property real roomAbove: above - space - margins
    readonly property real roomBelow: below - space
    readonly property real wanted: full.implicitHeight + topPadding + bottomPadding
    readonly property bool under: wanted <= roomBelow || roomBelow >= roomAbove
    visible: true
    delay: 500
    closePolicy: Popup.NoAutoClose
    // Beside its owner, so the text it belongs to stays visible. A text too long for both sides is cut.
    x: 0
    y: under ? (parent?.height ?? 0) + space : -height - space
    width: Math.min(implicitWidth, theme.tip)
    height: Math.min(wanted, Math.max(0, under ? roomBelow : roomAbove))
    // The default one would show file names and clipboard text as rich text.
    contentItem: LabelText {
        theme: tip.theme
        text: tip.text
        font.pixelSize: tip.theme.small
        wrapMode: Text.WrapAtWordBoundaryOrAnywhere

        // A text that was cut no longer says how high all of it is.
        LabelText {
            id: full
            theme: tip.theme
            visible: false
            width: parent.width
            text: tip.text
            font: parent.font
            wrapMode: parent.wrapMode
        }
    }
    background: Rectangle {
        radius: tip.theme.unit
        color: tip.theme.surface
        border.color: tip.theme.primary
    }
}

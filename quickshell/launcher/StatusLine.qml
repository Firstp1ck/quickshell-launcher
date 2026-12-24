pragma ComponentBehavior: Bound
import QtQuick

// One line in most cases. A long message wraps, so an error can be read without the pointer.
Item {
    id: strip
    required property Theme theme
    property string text
    property string tone: "info"
    // The text that stays once a passing one is gone. It sets the height, so the list does not jump while typing.
    property string lasting: text
    property real head: 0 // the height of the window over this line

    implicitHeight: Math.max(theme.strip, measure.implicitHeight + theme.unit)

    component Line: LabelText {
        theme: strip.theme
        width: strip.width
        wrapMode: Text.WrapAtWordBoundaryOrAnywhere
        maximumLineCount: 3
        font.pixelSize: strip.theme.small
    }
    Line { id: measure; text: strip.lasting; visible: false }
    Line {
        id: label
        objectName: "status"
        anchors.fill: parent
        text: strip.text
        color: strip.theme.tone(strip.tone)
        Accessible.role: Accessible.StaticText
        Accessible.name: text
    }
    HoverHandler { id: hover }
    Loader {
        active: label.truncated && hover.hovered
        sourceComponent: Tip {
            theme: strip.theme
            parent: strip
            objectName: "tip"
            above: strip.head
            below: 0
            text: strip.text
        }
    }
}

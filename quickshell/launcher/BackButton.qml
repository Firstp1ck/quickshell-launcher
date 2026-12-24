import QtQuick
import QtQuick.Controls.Basic

Button {
    id: control
    required property Theme theme
    implicitHeight: theme.field
    implicitWidth: contentItem.implicitWidth + 24
    padding: 0
    hoverEnabled: true
    focusPolicy: Qt.NoFocus // the search field keeps the keyboard
    contentItem: LabelText {
        theme: control.theme
        text: control.text
        horizontalAlignment: Text.AlignHCenter
        font.bold: true
        font.pixelSize: control.theme.button
        color: control.hovered ? control.theme.primary : control.theme.ink
    }
    background: Rectangle {
        radius: control.theme.unit
        color: control.down ? control.theme.line : control.hovered ? control.theme.hover : "transparent"
        border.color: control.theme.line
    }
}

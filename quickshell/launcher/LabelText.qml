import QtQuick

Text {
    required property Theme theme
    color: theme.ink
    font.family: theme.face
    font.pixelSize: theme.body
    textFormat: Text.PlainText
    elide: Text.ElideRight
    verticalAlignment: Text.AlignVCenter
}

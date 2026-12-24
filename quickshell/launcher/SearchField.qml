import QtQuick
import QtQuick.Controls.Basic

// The only item that takes the keyboard, so it also reads the keys of the list.
TextField {
    id: field
    readonly property Theme theme: Theme {}

    signal stepped(bool down)
    signal activated(string key)
    signal escaped()

    property bool forgetting: false // while the text changes only for forgetEdits()

    // Ends the undo history and keeps the text. Qt drops the history when a different text is assigned, and only then.
    function forgetEdits() {
        const kept = text
        forgetting = true
        text = kept + " "
        text = kept
        forgetting = false
    }

    implicitHeight: theme.field
    leftPadding: 10
    color: theme.ink
    font.family: theme.face
    font.pixelSize: theme.body
    placeholderTextColor: theme.muted
    selectByMouse: true
    selectionColor: theme.primary
    selectedTextColor: theme.surface
    Accessible.name: placeholderText
    background: Rectangle {
        radius: field.theme.unit
        color: "transparent"
        border.color: field.activeFocus ? field.theme.primary : field.theme.line
    }

    Keys.priority: Keys.BeforeItem
    Keys.onPressed: event => {
        const tab = event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab
        // An input method may rely on the other keys reaching the text input, but Tab would move the focus.
        if (inputMethodComposing) { event.accepted = tab; return }
        event.accepted = true
        if (event.key === Qt.Key_Up || event.key === Qt.Key_Down) stepped(event.key === Qt.Key_Down)
        else if (event.key === Qt.Key_Escape) escaped()
        else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
            // A held key must not walk through a submenu into one of its actions.
            if (!event.isAutoRepeat) activated("enter")
        } else if (tab) {
            if (event.key === Qt.Key_Tab && !event.isAutoRepeat) activated("tab")
        } else event.accepted = false
    }
}

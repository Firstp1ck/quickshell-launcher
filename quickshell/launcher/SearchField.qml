import QtQuick
import QtQuick.Controls.Basic

// The only item that takes the keyboard, so it also reads the keys of the list.
TextField {
    id: field
    readonly property Theme theme: Theme {}

    signal stepped(bool down)
    signal activated(string key)
    signal escaped()

    property bool adjusting: false // while the functions below change the text

    // Ends the undo history and keeps the text. Qt drops the history when a different text is assigned, and only then.
    function forgetEdits() {
        const kept = text
        adjusting = true
        text = kept + " "
        text = kept
        adjusting = false
    }

    // Puts one space in place of each run of line breaks, which only a paste can bring and one line cannot show.
    // Returns the text. Not by assigning it: that would lose the undo history and move the cursor to the end.
    function joinLines() {
        adjusting = true
        let cursor = cursorPosition
        for (let found; (found = /[\r\n]+/.exec(text));) {
            const end = found.index + found[0].length
            remove(found.index, end) // first, because Qt refuses an insertion into a full field
            insert(found.index, " ")
            cursor = cursor < end ? Math.min(cursor, found.index) : cursor - found[0].length + 1
        }
        cursorPosition = cursor // the insertion leaves a cursor at its place before the space
        adjusting = false
        return text
    }

    implicitHeight: theme.field
    leftPadding: 10
    color: theme.ink
    font.family: theme.face
    font.pixelSize: theme.body
    placeholderTextColor: theme.muted
    selectByMouse: true
    // Qt's own menu takes the keyboard from the field and does not give it back after the window was hidden.
    ContextMenu.menu: null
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
        else if (event.key === Qt.Key_Escape) {
            // A held key must not walk back through the menus and close the window.
            if (!event.isAutoRepeat) escaped()
        } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
            // A held key must not walk through a submenu into one of its actions.
            if (!event.isAutoRepeat) activated("enter")
        } else if (tab) {
            if (event.key === Qt.Key_Tab && !event.isAutoRepeat) activated("tab")
        } else event.accepted = false
    }
}

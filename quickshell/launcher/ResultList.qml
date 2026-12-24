pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import "scroll.js" as Scroll

ListView {
    id: list
    readonly property Theme theme: Theme {}
    property var rows: []
    property int selected: -1
    property var iconSource: () => ""

    signal clicked(int index)

    function selectable(index) { return !!rows[index] && rows[index].kind !== "message" }

    // Replaces all rows, selects the first one that can be selected and goes to the top.
    function fill(next) {
        cancelFlick()
        rows = next
        selected = next.findIndex(each => each.kind !== "message")
        forceLayout()
        positionViewAtBeginning()
    }

    function step(down) {
        const choices = rows.map((_, index) => index).filter(selectable)
        if (!choices.length) return
        const at = choices.indexOf(selected) + (down ? 1 : -1)
        selected = choices[(at + choices.length) % choices.length]
        cancelFlick()
        contentY = originY + Scroll.follow(contentY - originY, height, rows.length * theme.row, selected * theme.row, theme.row, down)
    }

    model: rows
    clip: true
    // The app keeps its own selection, because the view would scroll to its current item.
    currentIndex: -1
    keyNavigationEnabled: false
    boundsBehavior: Flickable.StopAtBounds
    // A press that moves a little is still a click. The wheel, the scroll bar and touch scroll the list.
    acceptedButtons: Qt.NoButton
    Accessible.role: Accessible.List
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

    delegate: ResultRow {
        width: ListView.view.width
        selected: index === list.selected
        iconUrl: modelData.kind === "app" && modelData.icon ? list.iconSource(modelData.icon) : ""
        onClicked: if (selectable) list.clicked(index)
    }
}

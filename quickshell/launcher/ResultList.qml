pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import "scroll.js" as Scroll

ListView {
    id: list
    required property Theme theme
    property var rows: []
    property int selected: -1
    property int revision: 0
    property var iconSource: () => ""
    property real head: 0 // the height of the window over the list

    signal clicked(int index)

    // Keeps delegates alive across queries by resizing the model in place instead of resetting a JS array model.
    ListModel { id: backing }

    function selectable(index) { return !!rows[index] && rows[index].kind !== "message" }

    // Replaces all rows, selects the first one that can be selected and goes to the top.
    // With `stay`, the selection follows its row to the new place and the list scrolls only as far as that needs.
    function fill(next, stay) {
        const top = contentY - originY
        const kept = stay ? find(next) : -1
        const inView = selected * theme.row < top + height && (selected + 1) * theme.row > top
        cancelFlick()
        rows = next
        const target = next.length
        const have = backing.count
        if (target < have) {
            backing.remove(target, have - target)
        } else if (target > have) {
            const added = new Array(target - have)
            for (let i = 0; i < added.length; i++) added[i] = {}
            backing.append(added)
        }
        revision += 1
        selected = kept >= 0 ? kept : next.findIndex(each => each.kind !== "message")
        if (target !== have) forceLayout()
        positionViewAtBeginning()
        if (kept >= 0) contentY = originY + (inView ? Scroll.reveal : Scroll.limit)(top, height, next.length * theme.row, kept * theme.row, theme.row)
    }

    // Where the selected row is in `next`, or -1. Rows have no id, and some look the same, as two clipboard entries
    // with one beginning do. The n-th of those stays the n-th, and without an n-th the selected row is gone.
    function find(next) {
        if (!selectable(selected)) return -1
        const wanted = rows[selected]
        const same = each => each.kind === wanted.kind && each.title === wanted.title && (each.detail ?? "") === (wanted.detail ?? "")
        const places = next.map((_, index) => index).filter(index => same(next[index]))
        return places[rows.slice(0, selected).filter(same).length] ?? -1
    }

    function step(down) {
        const choices = rows.map((_, index) => index).filter(selectable)
        if (!choices.length) return
        const at = choices.indexOf(selected) + (down ? 1 : -1)
        selected = choices[(at + choices.length) % choices.length]
        cancelFlick()
        contentY = originY + Scroll.follow(contentY - originY, height, rows.length * theme.row, selected * theme.row, theme.row, down)
    }

    model: backing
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
        theme: list.theme
        width: ListView.view.width
        modelData: list.revision >= 0 ? (list.rows[index] ?? ({kind: "message", title: ""})) : ({kind: "message", title: ""})
        selected: index === list.selected
        head: list.head
        iconUrl: modelData.kind === "app" && modelData.icon ? list.iconSource(modelData.icon) : ""
        onClicked: if (selectable) list.clicked(index)
    }
}

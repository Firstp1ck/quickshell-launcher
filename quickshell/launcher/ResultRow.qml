pragma ComponentBehavior: Bound
import QtQuick

Item {
    id: row
    required property Theme theme
    required property int index
    required property var modelData
    property bool selected: false
    property string iconUrl: ""
    readonly property bool selectable: modelData.kind !== "message"
    readonly property bool hovered: selectable && mouse.containsMouse
    readonly property bool cut: title.truncated || detail.truncated

    // The part of the window over the list, and where the row is in the list.
    property real head: 0
    readonly property real place: y - (ListView.view?.contentY ?? 0)

    signal clicked()

    implicitHeight: theme.row
    Accessible.role: Accessible.ListItem
    Accessible.name: detail.text ? title.text + ", " + detail.text : title.text
    Accessible.selected: selected

    Rectangle {
        objectName: "fill"
        anchors.fill: parent
        radius: row.theme.unit
        color: row.selected ? row.theme.selection : row.hovered ? row.theme.hover : "transparent"
    }
    Rectangle {
        objectName: "bar"
        visible: row.selected
        anchors { left: parent.left; top: parent.top; bottom: parent.bottom; topMargin: row.theme.unit; bottomMargin: row.theme.unit }
        width: row.theme.bar
        radius: width / 2
        color: row.theme.primary
    }
    Item {
        id: slot
        visible: row.modelData.kind === "app"
        x: row.theme.gap
        anchors.verticalCenter: parent.verticalCenter
        width: visible ? row.theme.icon : 0
        height: row.theme.icon
        Image {
            id: picture
            objectName: "icon"
            anchors.fill: parent
            asynchronous: true
            fillMode: Image.PreserveAspectFit
            source: row.iconUrl
            sourceSize: Qt.size(Math.ceil(width * Screen.devicePixelRatio), Math.ceil(height * Screen.devicePixelRatio))
        }
        LabelText {
            theme: row.theme
            objectName: "glyph"
            visible: picture.status === Image.Null || picture.status === Image.Error
            anchors.centerIn: parent
            text: "\uf2d0"
            font.pixelSize: row.theme.glyph
            color: row.theme.muted
        }
    }
    Column {
        x: slot.x + (slot.visible ? slot.width + row.theme.gap : 0)
        width: row.width - x - row.theme.gap
        anchors.verticalCenter: parent.verticalCenter
        LabelText {
            id: title
            theme: row.theme
            objectName: "title"
            width: parent.width
            maximumLineCount: 1
            text: row.modelData.title ?? ""
            color: row.selectable ? row.theme.ink : row.theme.tone(row.modelData.tone)
        }
        LabelText {
            id: detail
            theme: row.theme
            objectName: "detail"
            width: parent.width
            maximumLineCount: 1
            visible: text !== ""
            text: row.modelData.detail ?? ""
            // The end of a path holds the name.
            elide: row.modelData.kind === "path" || row.modelData.kind === "repo" ? Text.ElideMiddle : Text.ElideRight
            font.pixelSize: row.theme.small
            color: row.theme.muted
        }
    }
    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        onClicked: row.clicked()
    }
    Loader {
        active: row.cut && mouse.containsMouse
        sourceComponent: Tip {
            theme: row.theme
            parent: row
            objectName: "tip"
            above: row.head + row.place
            below: (row.ListView.view?.height ?? 0) - row.place - row.height
            text: [title.text, detail.text].filter(Boolean).join("\n")
        }
    }
}

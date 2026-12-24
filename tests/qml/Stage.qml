import QtQuick
import "../../quickshell/launcher"

// A launcher with a recorded helper. Steps come from tests/fixtures/protocol; each file is a list of
//   {"do": …}       something the user or the window does,
//   {"send": …}     the request App must send next,
//   {"receive": …}  an event of the helper.
Item {
    id: stage
    required property var test // the TestCase that provides the keys, the pointer and compare()
    property alias app: app
    readonly property var results: findChild("results")
    property var sent: []
    property int closings: 0
    property var restarts: [] // the delays App asked for
    width: 600
    height: 500

    App {
        id: app
        anchors.fill: parent
        onSend: message => stage.sent = stage.sent.concat([JSON.parse(JSON.stringify(message))])
        onCloseRequested: stage.closings += 1
        onRestartRequested: delay => stage.restarts = stage.restarts.concat([delay])
    }
    // Reads files without QML_XHR_ALLOW_FILE_READ, which XMLHttpRequest would need.
    TextEdit { id: reader; visible: false; textFormat: TextEdit.PlainText }

    function findChild(name) { return test.findChild(app, name) }

    function steps(name) {
        reader.textDocument.source = Qt.resolvedUrl("../fixtures/protocol/" + name + ".json")
        test.tryVerify(() => reader.text.length > 0, 2000, "fixture " + name)
        return JSON.parse(reader.text).steps
    }

    // The oldest request that was not looked at yet.
    function next() {
        test.tryVerify(() => sent.length > 0, 1000, "a request")
        const message = sent[0]
        sent = sent.slice(1)
        return message
    }

    function play(name) {
        steps(name).forEach((step, index) => {
            const place = name + ", step " + index
            if (step.send) test.compare(JSON.stringify(sorted(next())), JSON.stringify(sorted(step.send)), place)
            else if (step.receive) app.receive(step.receive)
            else perform(step, place)
        })
        test.compare(sent.length, 0, name + ": nothing else was sent")
    }

    function sorted(message) { return Object.keys(message).sort().map(key => [key, message[key]]) }

    function perform(step, place) {
        switch (step.do) {
        case "show": app.show(); break
        case "hide": app.hide(); break
        case "helper-stopped": app.helperStopped(); break
        case "helper-started": app.helperStarted(); break
        case "text": findChild("search").text = step.text; break
        case "key": test.keyClick(Qt["Key_" + step.key]); break
        case "back": test.waitForRendering(app); test.mouseClick(findChild("back")); break
        case "click":
            test.tryCompare(app, "clicksIgnored", false)
            click(step.row)
            break
        default: test.fail("Unknown step in " + place)
        }
    }

    function row(index) {
        results.forceLayout()
        return results.itemAtIndex(index)
    }
    function click(index) { test.mouseClick(row(index)) }
}

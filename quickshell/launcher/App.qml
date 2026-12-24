import QtQuick
import QtQuick.Layouts

// The whole launcher without its window and helper process. docs/protocol.md defines the messages.
//
// What shell.qml has to do:
//   - Give App the size of the window (its implicit size is 600 × 500) and make the window itself transparent;
//     App draws the rounded panel.
//   - Set `iconSource`: a function from an icon name or absolute path to a URL string ("" shows a glyph).
//   - Write every object of `send(message)` to the helper as one JSON line, and pass every parsed line of the
//     helper to receive(message). `ready` needs no special treatment; App ignores it.
//   - Call show() right before the window appears and hide() once it is hidden. Both only change state and send
//     messages; App never shows or hides a window. show() while shown starts a new session.
//   - On closeRequested(), hide the window and call hide().
//   - Call helperStopped() when the helper exits and helperStarted() when a new one accepts messages.
//   - When the window can be shown before the first helper accepts messages, create App with
//     `helperRunning: false`. It then holds its messages until helperStarted().
//   - Give the window the keyboard. The search field is the focused item from show() on; nothing else takes focus.
// Useful to read: `shown`, `session`, `generation`, `mode`, `text`, `rows`, `selected`, `waiting`.
Rectangle {
    id: app
    readonly property Theme theme: Theme {}

    property var iconSource: () => ""
    property bool helperRunning: true

    property bool shown: false
    property int session: 0
    property int generation: 0 // of the newest query; 0 is the answer to `open`
    property bool waiting: false // for the rows of the newest generation
    property bool slow: false // the wait is long enough to mention
    property bool crashed: false
    property bool opened: false // the helper got `open` for this session
    property var activation: null // {gen, mode, text} of an activation without its effect

    property string mode: "main"
    property string text: ""
    property string placeholder: mainPlaceholder
    property string backLabel: ""
    property var stack: [] // the earlier {mode, text, placeholder, back}
    property var notice: null // {text, tone} in place of the hint, until the mode changes

    property string rowsMode: "main" // the mode the visible rows came from
    property var mainRows: [] // the last ones of the main menu without a text
    readonly property alias rows: list.rows
    readonly property alias selected: list.selected

    readonly property string mainPlaceholder: "Search applications…"
    readonly property string hint: mode === "main" ? "Enter launches/opens submenu · Tab completes · Esc closes"
        : "Enter opens/copies · Tab completes · Esc goes back"
    readonly property int patience: 120 // ms

    signal send(var message)
    signal closeRequested()

    function debounce(mode) { return mode === "main" ? 0 : 100 }

    function show() {
        session += 1
        generation = 0
        shown = true
        opened = false
        activation = null
        pause.stop()
        stack = []
        enter({mode: "main", text: "", placeholder: mainPlaceholder, back: ""})
        fill(mainRows, "main")
        startWaiting()
        open()
        field.forceActiveFocus()
    }

    function hide() {
        if (!shown) return
        shown = false
        activation = null
        pause.stop()
        settle()
        if (rowsMode === "clipboard") fill([], "main")
        if (opened && helperRunning) send({op: "close", session: session})
    }

    function helperStopped() {
        helperRunning = false
        crashed = true
        activation = null // its effect will never come
    }

    function helperStarted() {
        if (helperRunning) return
        helperRunning = true
        const asked = opened || generation > 0
        crashed = false
        if (!shown) return
        open()
        // Without an earlier question the answer to `open` is all there is to wait for.
        if (asked) query(true)
    }

    function receive(message) {
        switch (message.event) {
        case "rows":
            if (!shown || message.session !== session || message.gen !== generation) return
            settle()
            fill(message.rows, mode)
            if (mode === "main" && !text) mainRows = message.rows
            break
        case "effect":
            if (shown && message.session === session && activation?.gen === message.gen) apply(message)
            break
        case "status":
            notice = message.text ? {text: message.text, tone: message.tone} : null
            break
        case "changed":
            if (shown && message.modes.some(each => each === "*" || each === mode || each.endsWith(":") && mode.startsWith(each)))
                query(true)
            break
        case "error":
            notice = {text: message.message, tone: "error"}
            break
        }
    }

    function apply(effect) {
        // An answer to an earlier input must not replace what the user typed since.
        const current = activation.mode === mode && activation.text === text
        activation = null
        if (effect.effect === "close") closeRequested()
        else if (effect.effect === "error") notice = {text: effect.message, tone: "error"}
        else if (effect.effect === "mode" && current) {
            stack = stack.concat({mode: mode, text: text, placeholder: placeholder, back: backLabel})
            enter(effect)
            query()
        } else if (effect.effect === "text" && current) {
            replaceText(effect.text)
            query()
        }
    }

    function goBack() {
        if (mode === "main") { closeRequested(); return }
        const earlier = stack[stack.length - 1]
        stack = stack.slice(0, -1)
        enter(earlier)
        query()
    }

    function enter(place) {
        mode = place.mode
        placeholder = place.placeholder ?? ""
        backLabel = place.back || "← Back"
        notice = null
        replaceText(place.text ?? "")
    }

    function replaceText(next) {
        text = next // first, so that edited() sees nothing new
        field.text = next
        field.cursorPosition = field.length
    }

    function edited(next) {
        if (next === text) return
        text = next
        query()
    }

    // A new generation makes the visible rows inactive at once, also while the pause for more keys lasts.
    function query(now) {
        generation += 1
        startWaiting()
        pause.interval = now ? 0 : debounce(mode)
        if (pause.interval) pause.restart()
        else sendQuery()
    }

    function sendQuery() {
        pause.stop()
        if (helperRunning) send({op: "query", session: session, gen: generation, mode: mode, text: text})
    }

    function open() {
        if (!helperRunning) return
        opened = true
        send({op: "open", session: session})
    }

    function activate(index, key) {
        const row = rows[index]
        if (!shown || !helperRunning || waiting || activation || !row || row.kind === "message") return
        activation = {gen: generation, mode: mode, text: text}
        send({op: "activate", session: session, gen: generation, row: index, key: key})
    }

    function startWaiting() {
        waiting = true
        patienceTimer.start() // keeps running when an earlier wait goes on
    }

    function settle() {
        waiting = false
        slow = false
        patienceTimer.stop()
    }

    function fill(next, from) {
        rowsMode = from
        list.fill(next)
    }

    implicitWidth: theme.window.width
    implicitHeight: theme.window.height
    color: theme.surface
    radius: theme.radius
    border.color: theme.primary

    Timer { id: pause; onTriggered: app.sendQuery() }
    Timer { id: patienceTimer; interval: app.patience; onTriggered: app.slow = true }

    ColumnLayout {
        anchors { fill: parent; margins: app.theme.inset; bottomMargin: app.theme.gap }
        spacing: app.theme.gap

        RowLayout {
            Layout.fillWidth: true
            spacing: app.theme.gap
            BackButton {
                objectName: "back"
                visible: app.mode !== "main"
                text: app.backLabel
                onClicked: app.goBack()
            }
            SearchField {
                id: field
                objectName: "search"
                Layout.fillWidth: true
                focus: true
                placeholderText: app.placeholder
                onTextChanged: app.edited(text)
                onStepped: down => list.step(down)
                onActivated: key => app.activate(list.selected, key)
                onEscaped: app.goBack()
            }
        }
        ResultList {
            id: list
            objectName: "results"
            Layout.fillWidth: true
            Layout.fillHeight: true
            iconSource: app.iconSource
            onClicked: index => app.activate(index, "enter")
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: app.theme.unit
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: app.theme.line
            }
            StatusLine {
                objectName: "strip"
                Layout.fillWidth: true
                readonly property bool updating: app.slow && !app.crashed
                text: app.crashed ? "Search stopped. Restarting…" : updating ? "Updating suggestions…" : lasting
                tone: app.crashed ? "warning" : updating ? "info" : app.notice?.tone ?? "info"
                lasting: app.notice?.text ?? app.hint
            }
        }
    }
}

import QtQuick
import QtQuick.Layouts

// The whole launcher without its window and helper process. docs/protocol.md defines the messages.
//
// What shell.qml has to do:
//   - Size the window with clamp(app.theme.window, screen) of size.js, let App fill it, and make the window itself
//     transparent; App draws the rounded panel.
//   - Set `iconSource`: a function from an icon name or absolute path to a URL string ("" shows a glyph).
//   - Write every object of `send(message)` to the helper as one JSON line, and pass every parsed line of the
//     helper to receive(message). `ready` needs no special treatment; App ignores it.
//   - Call show() right before the window appears and hide() once it is hidden. Both only change state and send
//     messages; App never shows or hides a window. show() while shown starts a new session.
//   - On closeRequested(), hide the window and call hide().
//   - Call helperStopped() each time the helper exits or cannot be started, and helperStarted() when a new one
//     accepts messages. Do both also while the window is hidden.
//   - On restartRequested(delay), start a new helper after `delay` milliseconds. This is the only reason to start one
//     after the first. App stops asking after three exits in a row and asks again, without a delay, in show().
//   - When the window can be shown before the first helper accepts messages, create App with
//     `helperRunning: false`. It then holds its messages until helperStarted().
//   - Set `tracing` once, before the first show(), to have the timing points of the protocol sent.
//   - Give the window the keyboard. The search field is the focused item from show() on; nothing else takes focus.
// Useful to read: `shown`, `session`, `generation`, `mode`, `text`, `rows`, `selected`, `status`, `waiting`, `helperUnavailable`.
Rectangle {
    id: app
    readonly property Theme theme: Theme {}

    property var iconSource: () => ""
    property bool helperRunning: true
    property int exits: 0 // of the helper in a row, without rows in between
    readonly property bool helperUnavailable: !helperRunning && exits >= 3
    readonly property int restartDelay: 3000 // ms

    property bool shown: false
    property int session: 0
    property int generation: 0 // of the newest query; 0 is the answer to `open`
    property bool waiting: false // for the rows of the newest generation
    property bool slow: false // the wait is long enough to mention
    property bool repeating: false // the wait is only for the same query on changed data
    property bool opened: false // the helper got `open` for this session
    property var activation: null // {gen, mode, text, clicked} of an activation without its effect
    property var abandoned: [] // generations of this session whose activation was left by going back, without its effect

    property string mode: "main"
    property string text: ""
    property string placeholder: mainPlaceholder
    property string backLabel: ""
    property var stack: [] // the earlier {mode, text, placeholder, back}
    property var notice: null // {text, tone, passing} in place of the hint, until the mode or, if passing, the text changes

    property bool tracing: false
    property var unpainted: [] // {point, gen, stage} of the points that wait for a frame

    property var mainRows: [] // the last ones of the main menu without a text
    readonly property alias rows: list.rows
    readonly property alias selected: list.selected
    readonly property alias status: strip.text
    readonly property alias clicksIgnored: clickGuard.running // shortly after other rows took the place of the clicked one

    readonly property string mainPlaceholder: "Search applications…"
    readonly property string hint: mode === "main" ? "Enter launches/opens submenu · Tab completes · Esc closes"
        : "Enter opens/copies · Tab completes · Esc goes back"
    readonly property int patience: 120 // ms

    signal send(var message)
    signal closeRequested()
    signal restartRequested(int delay)

    function debounce(mode) { return mode === "main" ? 0 : 100 }

    function show() {
        session += 1
        generation = 0
        shown = true
        opened = false
        activation = null
        pause.stop()
        // The window can still be shown, with a wait and points of the session that ends here.
        settle()
        unpainted = []
        reset()
        list.fill(mainRows)
        startWaiting()
        trace("shown", 0)
        traceFrame("visible")
        open()
        field.forceActiveFocus()
        if (helperUnavailable) {
            exits = 0
            restartRequested(0)
        }
    }

    function hide() {
        if (!shown) return
        shown = false
        activation = null
        pause.stop()
        settle()
        // Nothing that was typed or found stays in memory, except for `mainRows`.
        reset()
        list.fill([])
        unpainted = []
        trace("hidden", generation)
        if (opened && helperRunning) send({op: "close", session: session})
    }

    function helperStopped() {
        helperRunning = false
        exits += 1
        activation = null // its effect will never come
        if (!helperUnavailable) restartRequested(restartDelay)
    }

    function helperStarted() {
        if (helperRunning) return
        helperRunning = true
        const asked = opened || generation > 0
        if (!shown) return
        open()
        // Without an earlier question the answer to `open` is all there is to wait for.
        if (asked) query(true)
    }

    function reset() {
        stack = []
        abandoned = []
        clickGuard.stop()
        enter({mode: "main", text: "", placeholder: mainPlaceholder, back: ""})
        field.forgetEdits()
    }

    function receive(message) {
        switch (message.event) {
        case "rows":
            exits = 0
            if (!shown || message.session !== session || message.gen !== generation) return
            list.fill(message.rows, repeating)
            trace("rows", generation)
            traceFrame("painted")
            settle()
            if (mode === "main" && !text) mainRows = message.rows
            break
        case "effect":
            if (!shown || message.session !== session) break
            if (activation?.gen === message.gen) apply(message)
            else if (abandoned.includes(message.gen)) {
                abandoned = abandoned.filter(each => each !== message.gen)
                // The action of a mode that was left has started all the same. It needs the keyboard and the screen that
                // the window holds: a quick action runs right after this message and can take a screenshot.
                if (message.effect === "close") closeRequested()
            }
            break
        case "status":
            notice = message.text ? {text: message.text, tone: message.tone} : null
            break
        case "changed":
            if (shown && message.modes.some(each => each === "*" || each === mode || each.endsWith(":") && mode.startsWith(each)))
                repeat()
            break
        case "error":
            notice = {text: message.message, tone: "error"}
            break
        }
    }

    function apply(effect) {
        // An answer to an earlier input must not replace what the user typed since.
        const current = activation.mode === mode && activation.text === text
        const clicked = activation.clicked
        activation = null
        if (effect.effect === "close") closeRequested()
        else if (effect.effect === "error") {
            notice = {text: effect.message, tone: "error", passing: true}
            // A path that is gone leaves the list, and another one takes its place.
            if (clicked) clickGuard.restart()
        } else if (effect.effect === "mode" && current) {
            stack = stack.concat({mode: mode, text: text, placeholder: placeholder, back: backLabel})
            enter(effect)
            clickGuard.restart()
            query(true)
        } else if (effect.effect === "text" && current) {
            replaceText(effect.text)
            if (clicked) clickGuard.restart()
            query(true)
        }
    }

    function goBack() {
        if (mode === "main") { closeRequested(); return }
        const earlier = stack[stack.length - 1]
        stack = stack.slice(0, -1)
        // What it still answers belongs to the mode that is left.
        if (activation) abandoned = abandoned.concat(activation.gen)
        activation = null
        enter(earlier)
        clickGuard.restart()
        query(true)
    }

    function enter(place) {
        if (place.mode !== mode) list.fill([]) // rows of one mode must not stand under the placeholder of another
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
        next = field.joinLines()
        if (next === text) return
        text = next
        query()
    }

    // Asks the same again because the data changed. The user did not ask, so nothing on screen shows it.
    function repeat() {
        const quiet = !waiting || repeating
        query(true)
        if (!quiet) return
        repeating = true
        patienceTimer.stop()
    }

    // A new generation makes the visible rows inactive at once, also while the pause for more keys lasts.
    // Only typing can be followed by more keys, so everything else asks with `now`.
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

    function activate(index, key, clicked = false) {
        const row = rows[index]
        if (!shown || !helperRunning || waiting || activation || !row || row.kind === "message") return
        activation = {gen: generation, mode: mode, text: text, clicked: clicked}
        send({op: "activate", session: session, gen: generation, row: index, key: key})
    }

    // The second click of a double-click must not hit a row of the list that the first one brought.
    function click(index) {
        if (!clickGuard.running) activate(index, "enter", true)
    }

    function startWaiting() {
        waiting = true
        repeating = false
        patienceTimer.start() // keeps running when an earlier wait goes on
    }

    function settle() {
        waiting = false
        repeating = false
        slow = false
        patienceTimer.stop()
    }

    function trace(point, gen) {
        if (tracing && helperRunning) send({op: "trace", point: point, session: session, gen: gen})
    }

    // Sends `point` with the first frame that is drawn from now on.
    function traceFrame(point) {
        if (tracing) unpainted = unpainted.concat({point: point, gen: generation, stage: 0})
    }

    // A frame passes the stages 1 (it begins), 2 (it took over the items) and 3 (the compositor has it).
    // Rendering has its own thread, so the end of an earlier frame can arrive after a point was set.
    // Only a point that saw all three in order is in the frame.
    function frameReached(stage) {
        if (!unpainted.length) return
        const next = unpainted.map(each => each.stage === stage - 1 ? Object.assign({}, each, {stage: stage}) : each)
        unpainted = next.filter(each => each.stage < 3)
        for (const each of next) {
            if (each.stage === 3) trace(each.point, each.point === "visible" ? generation : each.gen)
        }
    }

    onTextChanged: if (notice?.passing) notice = null

    Connections {
        target: app.tracing ? app.Window.window : null
        function onAfterAnimating() { app.frameReached(1) }
        function onAfterSynchronizing() { app.frameReached(2) }
        function onFrameSwapped() { app.frameReached(3) }
    }

    implicitWidth: theme.window.width
    implicitHeight: theme.window.height
    color: theme.surface
    radius: theme.radius
    border.color: theme.primary

    Timer { id: pause; onTriggered: app.sendQuery() }
    Timer { id: patienceTimer; interval: app.patience; onTriggered: app.slow = true }
    Timer { id: clickGuard; interval: 400 }

    ColumnLayout {
        id: column
        anchors { fill: parent; margins: app.theme.inset; bottomMargin: app.theme.gap }
        spacing: app.theme.gap

        RowLayout {
            Layout.fillWidth: true
            spacing: app.theme.gap
            BackButton {
                objectName: "back"
                theme: app.theme
                visible: app.mode !== "main"
                text: app.backLabel
                onClicked: app.goBack()
            }
            SearchField {
                id: field
                objectName: "search"
                theme: app.theme
                Layout.fillWidth: true
                focus: true
                placeholderText: app.placeholder
                onTextChanged: if (!adjusting) app.edited(text)
                onStepped: down => list.step(down)
                onActivated: key => app.activate(list.selected, key)
                onEscaped: app.goBack()
            }
        }
        ResultList {
            id: list
            theme: app.theme
            head: column.y + y
            objectName: "results"
            Layout.fillWidth: true
            Layout.fillHeight: true
            iconSource: app.iconSource
            onClicked: index => app.click(index)
        }
        ColumnLayout {
            id: foot
            Layout.fillWidth: true
            spacing: app.theme.unit
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: app.theme.line
            }
            StatusLine {
                id: strip
                theme: app.theme
                head: column.y + foot.y + y
                objectName: "strip"
                Layout.fillWidth: true
                readonly property bool stopped: !app.helperRunning && app.exits > 0
                readonly property bool updating: app.slow && !stopped
                text: app.helperUnavailable ? "Search is unavailable. Reopen the launcher to retry."
                    : stopped ? "Search stopped. Restarting…" : updating ? "Updating suggestions…" : lasting
                tone: app.helperUnavailable ? "error" : stopped ? "warning" : updating ? "info" : app.notice?.tone ?? "info"
                lasting: app.notice?.text ?? app.hint
            }
        }
    }
}

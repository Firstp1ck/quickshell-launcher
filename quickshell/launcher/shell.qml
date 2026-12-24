//@ pragma AppId quickshell.launcher
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import "size.js" as Size

// The window, the helper process and the commands of bin/quickshell-launcher. App.qml says what it needs from here.
PanelWindow {
    id: window
    // Without a screen of its own yet, the window has the size it wants.
    readonly property var size: screen ? Size.clamp(app.theme.window, screen) : app.theme.window

    visible: false
    color: "transparent"
    implicitWidth: size.width
    implicitHeight: size.height
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.namespace: "quickshell-launcher"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive
    // An update replaces the files of the running instance. Loading them half-written would break it.
    Component.onCompleted: Quickshell.watchFiles = false
    onVisibleChanged: if (!visible) Qt.callLater(window.settle)

    // Without a known name the compositor chooses the monitor.
    function screenNamed(name) { return Quickshell.screens.find(each => each.name === name) ?? null }

    function show(monitor) {
        screen = screenNamed(monitor)
        app.show()
        visible = true
    }

    function hide() {
        visible = false
        app.hide()
    }

    // The compositor closes the surface when its monitor goes away. Without hide() the next opening would reuse
    // the remains as an ordinary window over the whole screen. Later, because a move to another monitor also
    // turns `visible` off, and on again at once.
    function settle() { if (!visible) hide() }

    App {
        id: app
        anchors.fill: parent
        helperRunning: false // until it says `ready`
        tracing: !!Quickshell.env("LAUNCHER_TRACE")
        iconSource: icon => icon.startsWith("/") ? "file://" + icon.split("/").map(encodeURIComponent).join("/")
            : Quickshell.iconPath(icon, true)
        onSend: message => helper.write(JSON.stringify(message) + "\n")
        onCloseRequested: window.hide()
        onRestartRequested: delay => {
            restart.interval = delay
            restart.restart()
        }
    }

    IpcHandler {
        target: "launcher"

        function toggle(monitor: string): void {
            if (window.visible) window.hide()
            else window.show(monitor)
        }

        // An open window only moves, so nothing that was typed is lost.
        function open(monitor: string): void {
            const wanted = window.screenNamed(monitor)
            if (!window.visible) window.show(monitor)
            else if (wanted && wanted !== window.screen) window.screen = wanted
        }

        function close(): void { window.hide() }
        function state(): string { return window.visible ? "open" : "closed" }
        function ready(): bool { return app.helperRunning }

        // For the live tests: what the window shows and whether keys reach it. Only with a trace, and the typed text
        // only as a hash, because the answer must not hand it to other programs.
        function snapshot(): string {
            if (!app.tracing) return ""
            return JSON.stringify({session: app.session, gen: app.generation, mode: app.mode, text: Qt.md5(app.text),
                rows: app.rows.length, selected: app.selected, waiting: app.waiting, status: app.status,
                focused: window.visible && app.Window.active})
        }
    }

    Process {
        id: helper
        command: ["python3", "-u", "-B", "-m", "backend.helper"]
        workingDirectory: Quickshell.shellPath("../..")
        // The mark of bin/quickshell-launcher on what it starts must not reach the programs the user starts.
        environment: ({QUICKSHELL_LAUNCHER_START: null}) // qmllint disable incompatible-type
        stdinEnabled: true
        running: true
        stdout: SplitParser { onRead: line => window.receive(line) }
        stderr: SplitParser { onRead: line => console.warn("Helper:", line) }
        // Also reached when python3 cannot be started, unlike onExited.
        onRunningChanged: if (!running) app.helperStopped()
    }
    Timer {
        id: restart
        onTriggered: helper.running = true
    }

    function receive(line) {
        let message
        try {
            message = JSON.parse(line)
        } catch (error) {}
        if (typeof message !== "object" || message === null || Array.isArray(message)) {
            // Not the line itself: it can hold clipboard text.
            console.warn(`Helper: dropped a line of ${line.length} characters that is not a JSON object`)
            return
        }
        // The last lines of a helper can arrive after its end, and a dead one is not ready.
        if (message.event === "ready" && helper.running) app.helperStarted()
        app.receive(message)
    }
}

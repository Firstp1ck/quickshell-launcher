import QtQuick
import QtTest

TestCase {
    id: suite
    name: "App"
    when: windowShown
    width: 600
    height: 500
    visible: true

    property var stage
    property var app
    readonly property var paths: names(["/home/robin/a", "/home/robin/b", "/home/robin/c"])

    Component { id: stages; Stage { test: suite } }

    function init() {
        mouseMove(suite, 1, 1)
        stage = createTemporaryObject(stages, suite)
        app = stage.app
    }

    function names(list, kind) { return list.map(each => ({kind: kind ?? "path", title: each})) }
    function many(count) { return names(Array.from({length: count}, (_, index) => "/home/robin/" + index)) }
    function rows(list, more) {
        app.receive(Object.assign({event: "rows", session: app.session, gen: app.generation, rows: list}, more))
    }
    function effect(name, more) {
        app.receive(Object.assign({event: "effect", session: app.session, gen: app.generation, effect: name}, more))
    }
    // Shows the launcher with these rows in the main menu and forgets what it sent.
    function start(list) { app.show(); rows(list ?? paths); stage.sent = [] }
    // Continues in a submenu.
    function enter(mode, list, text) {
        keyClick(Qt.Key_Return)
        effect("mode", {mode: mode, text: text ?? "", placeholder: "In " + mode, back: "← From " + mode})
        tryCompare(app, "waiting", true)
        rows(list ?? paths)
        wait(110)
        stage.sent = []
    }
    function status() { return stage.findChild("status") }
    function field() { return stage.findChild("search") }
    function ops() { return stage.sent.map(each => each.op) }

    // Opening and closing

    function test_show_starts_a_new_session() {
        start()
        field().text = "abc"
        rows(names(["filtered"]))
        app.hide()
        stage.sent = []
        app.show()
        compare(stage.sent, [{op: "open", session: 2}])
        compare(app.mode, "main")
        compare(field().text, "")
        compare(app.rows, paths) // of the main menu without a text
        keyClick(Qt.Key_Return)
        compare(ops(), ["open"]) // the kept rows are not active yet
        rows(names(["new"]))
        compare(app.rows[0].title, "new")
        verify(field().activeFocus)
        verify(!stage.findChild("back").visible)
        compare(field().placeholderText, "Search applications…")
    }
    function test_show_leaves_a_submenu() {
        start()
        enter("files", names(["x"]))
        app.hide()
        app.show()
        compare(app.mode, "main")
        compare(app.rows, paths)
        rows(paths)
        keyClick(Qt.Key_Escape)
        compare(stage.closings, 1) // the earlier mode is forgotten
    }
    function test_hide_empties_rows_and_text_data() {
        return ["clipboard", "files", "calculator"].map(mode => ({tag: mode}))
    }
    function test_hide_empties_rows_and_text(data) {
        start()
        enter(data.tag, names(["private"]), "")
        field().text = "secret"
        rows(names(["private"]))
        stage.sent = []
        app.hide()
        compare(stage.sent, [{op: "close", session: 1}])
        compare([app.rows, stage.results.count, app.text, field().text, app.stack], [[], 0, "", "", []])
        verify(!JSON.stringify(app.mainRows).includes("private"))
        keyClick(Qt.Key_Z, Qt.ControlModifier)
        compare(field().text, "") // undo does not bring it back
        rows(names(["late"]))
        compare(app.rows, [])
        app.hide()
        compare(stage.sent.length, 1)
        app.show()
        compare(app.rows, paths)
    }
    function test_hide_empties_a_filtered_main_menu() {
        start()
        field().text = "abc"
        rows(names(["filtered"]))
        app.hide()
        compare([app.rows, field().text, app.mainRows], [[], "", paths])
    }
    function test_hide_stops_a_paused_query() {
        start()
        enter("files")
        field().text = "abc"
        app.hide()
        wait(150)
        compare(ops(), ["close"])
    }

    // Timing points

    function points() {
        return stage.sent.map(each => each.op === "trace" ? each.point + " " + each.session + "." + each.gen : each.op)
    }
    function test_points_over_an_opening_and_a_query() {
        app.tracing = true
        app.show()
        compare(points(), ["shown 1.0", "open"])
        tryVerify(() => points().length === 3)
        rows(paths)
        compare(points(), ["shown 1.0", "open", "visible 1.0", "rows 1.0"])
        tryVerify(() => points().length === 5)
        compare(points()[4], "painted 1.0")
        waitForRendering(app)
        compare(points().length, 5) // each point once, whatever is drawn later

        stage.sent = []
        field().text = "abc"
        rows(names(["late"]), {gen: 0}) // of an earlier question
        compare(points(), ["query"])
        rows(names(["found"]))
        compare(points(), ["query", "rows 1.1"])
        tryVerify(() => points().length === 3)
        compare(points()[2], "painted 1.1")

        stage.sent = []
        app.hide()
        app.hide()
        compare(points(), ["hidden 1.1", "close"])
        compare(stage.sent[0], {op: "trace", point: "hidden", session: 1, gen: 1})
    }
    function test_a_point_waits_for_a_whole_frame_of_its_own() {
        app.tracing = true
        app.show()
        app.unpainted = []
        stage.sent = []
        rows(paths)
        // The end of a frame that began before the rows arrived.
        app.frameReached(2)
        app.frameReached(3)
        compare(points(), ["rows 1.0"])
        app.frameReached(1)
        app.frameReached(3)
        compare(points(), ["rows 1.0"])
        app.frameReached(2)
        app.frameReached(3)
        compare(points(), ["rows 1.0", "painted 1.0"])
    }
    function test_hiding_drops_a_point_without_its_frame() {
        app.tracing = true
        app.show()
        rows(paths)
        app.hide()
        compare(points(), ["shown 1.0", "open", "rows 1.0", "hidden 1.0", "close"])
        compare(app.unpainted, [])
    }
    function test_no_points_without_a_helper() {
        app.tracing = true
        app.helperStopped()
        app.show()
        app.hide()
        compare(stage.sent, [])
    }
    function test_no_points_without_tracing() {
        app.show()
        rows(paths)
        field().text = "abc"
        rows(paths)
        waitForRendering(app)
        app.hide()
        compare(ops(), ["open", "query", "close"])
        compare(app.unpainted, [])
    }

    // Selection and keys

    function test_selection_skips_messages_and_wraps() {
        const note = {kind: "message", title: "note"}
        start([note, paths[0], note, paths[1], note])
        compare(app.selected, 1)
        keyClick(Qt.Key_Down)
        compare(app.selected, 3)
        keyClick(Qt.Key_Down)
        compare(app.selected, 1)
        keyClick(Qt.Key_Up)
        compare(app.selected, 3)
        compare(stage.sent, [])
    }
    function test_first_selection_behind_a_message() {
        start()
        enter("conversions", [{kind: "message", title: "Unknown currency code: CHR"}].concat(names(["10 CHF to EUR", "10 CHF to USD"], "complete")))
        compare(app.selected, 1)
        keyClick(Qt.Key_Return)
        compare(stage.next().row, 1)
    }
    function test_only_messages() {
        start([{kind: "message", title: "nothing"}])
        compare(app.selected, -1)
        for (const key of [Qt.Key_Down, Qt.Key_Up, Qt.Key_Return, Qt.Key_Tab]) keyClick(key)
        stage.click(0)
        compare(app.selected, -1)
        compare(stage.sent, [])
    }
    function test_enter_and_tab_activate_data() {
        return [{tag: "return", key: Qt.Key_Return, name: "enter"}, {tag: "keypad", key: Qt.Key_Enter, name: "enter"},
                {tag: "tab", key: Qt.Key_Tab, name: "tab"}]
    }
    function test_enter_and_tab_activate(data) {
        start()
        keyClick(Qt.Key_Down)
        keyClick(data.key)
        compare(stage.sent, [{op: "activate", session: 1, gen: 0, row: 1, key: data.name}])
        verify(field().activeFocus)
    }
    function test_one_activation_until_its_effect() {
        start()
        keyClick(Qt.Key_Return)
        keyClick(Qt.Key_Return)
        compare(stage.sent.length, 1)
        effect("none")
        keyClick(Qt.Key_Return)
        compare(stage.sent.length, 2)
    }
    function test_other_keys_type() {
        start()
        for (const key of ["q", "2"]) keyClick(key)
        compare(field().text, "q2")
        keyClick(Qt.Key_Backtab)
        verify(field().activeFocus)
        compare(ops(), ["query", "query"])
    }
    function test_new_rows_select_the_first_and_go_to_the_top() {
        start(many(40))
        for (let count = 0; count < 20; count++) keyClick(Qt.Key_Down)
        verify(stage.results.contentY > 0)
        field().text = "x"
        compare(app.selected, 20) // the old rows stay as they are
        rows(many(30))
        compare(app.selected, 0)
        compare(stage.results.contentY, stage.results.originY)
    }

    // Scrolling. A row is 46 px high; the middle of the list is at half its height.

    function test_list_follows_the_selection_from_the_middle() {
        start(many(40))
        const list = stage.results
        const middle = list.height / 2
        for (let row = 1; row < 40; row++) {
            keyClick(Qt.Key_Down)
            compare(app.selected, row)
            compare(list.contentY, Math.max(0, Math.min(row * 46 + 23 - middle, 40 * 46 - list.height)), "down to " + row)
        }
        for (let row = 38; row >= 0; row--) {
            keyClick(Qt.Key_Up)
            compare(list.contentY, Math.max(0, Math.min(row * 46 + 23 - middle, 40 * 46 - list.height)), "up to " + row)
        }
    }
    function test_list_stays_until_the_middle_after_turning() {
        start(many(40))
        for (let row = 0; row < 39; row++) keyClick(Qt.Key_Down)
        const end = stage.results.contentY
        keyClick(Qt.Key_Up)
        keyClick(Qt.Key_Up)
        compare(stage.results.contentY, end)
    }
    function test_wrapping_reveals_the_row() {
        start(many(40))
        keyClick(Qt.Key_Up)
        compare(app.selected, 39)
        compare(stage.results.contentY, 40 * 46 - stage.results.height)
        keyClick(Qt.Key_Down)
        compare(app.selected, 0)
        compare(stage.results.contentY, 0)
    }

    // Mouse

    function test_hover_does_not_select() {
        start()
        mouseMove(stage.row(2))
        tryCompare(stage.row(2), "hovered", true)
        compare(app.selected, 0)
        verify(!Qt.colorEqual(findChild(stage.row(2), "fill").color, findChild(stage.row(0), "fill").color))
        keyClick(Qt.Key_Return)
        compare(stage.next().row, 0)
    }
    function test_click_activates_without_scrolling() {
        start(many(40))
        stage.click(7)
        compare(stage.sent, [{op: "activate", session: 1, gen: 0, row: 7, key: "enter"}])
        compare(stage.results.contentY, 0)
        verify(field().activeFocus)
    }
    function test_wheel_scrolls() {
        start(many(40))
        mouseWheel(stage.results, 50, 50, 0, -240)
        tryVerify(() => stage.results.contentY > 0)
        compare(app.selected, 0)
        compare(stage.sent, [])
    }

    // Queries

    function test_main_asks_at_once_and_others_pause() {
        start()
        field().text = "a"
        compare(stage.sent, [{op: "query", session: 1, gen: 1, mode: "main", text: "a"}])
        rows(paths)
        enter("files")
        field().text = "b"
        field().text = "bc"
        compare(stage.sent, [])
        const message = stage.next()
        compare([message.mode, message.text, message.gen], ["files", "bc", app.generation])
        wait(120)
        compare(stage.sent, [])
    }
    function test_pending_query_blocks_activation() {
        start()
        field().text = "a"
        stage.sent = []
        compare(app.rows, paths) // no flash
        keyClick(Qt.Key_Return)
        keyClick(Qt.Key_Tab)
        stage.click(1)
        compare(stage.sent, [])
        rows(paths)
        compare(stage.sent, []) // and nothing is caught up on
        keyClick(Qt.Key_Return)
        compare(ops(), ["activate"])
    }
    function test_pause_blocks_activation() {
        start()
        enter("calculator")
        const gen = app.generation
        keyClick("1")
        keyClick(Qt.Key_Return)
        keyClick(Qt.Key_Tab)
        stage.click(1)
        compare(app.generation, gen + 1) // before anything is sent
        compare(stage.sent, [])
        compare(stage.next(), {op: "query", session: 1, gen: gen + 1, mode: "calculator", text: "1"})
        keyClick(Qt.Key_Return)
        compare(stage.sent, [])
        rows(paths)
        keyClick(Qt.Key_Return)
        compare(ops(), ["activate"])
    }
    function test_text_is_not_trimmed() {
        start()
        for (const key of [" ", "a", " "]) keyClick(key)
        compare(stage.sent.map(each => each.text), [" ", " a", " a "])
        rows(paths)
        enter("clipboard")
        field().text = "  "
        compare(stage.next().text, "  ")
    }
    function test_click_after_a_mode_change() {
        start()
        stage.click(0)
        effect("mode", {mode: "quick:session", text: "", placeholder: "", back: "← Quick Actions"})
        stage.next()
        stage.next()
        rows(paths)
        stage.click(0)
        compare(stage.sent, [])
        wait(150)
        stage.click(0)
        compare(stage.sent, []) // an ignored click does not extend the time
        tryCompare(app, "clicksIgnored", false, 390)
        stage.click(0)
        compare(ops(), ["activate"])
    }
    function test_click_after_going_back() {
        start()
        enter("files")
        tryCompare(app, "clicksIgnored", false)
        keyClick(Qt.Key_Escape)
        stage.next()
        rows(paths)
        stage.click(0)
        compare(stage.sent, [])
        keyClick(Qt.Key_Return)
        compare(ops(), ["activate"])
    }
    function test_keyboard_after_a_mode_change() {
        start()
        keyClick(Qt.Key_Return)
        effect("mode", {mode: "quick:session", text: "", placeholder: "", back: "← Quick Actions"})
        stage.next()
        stage.next()
        rows(paths)
        verify(app.clicksIgnored)
        keyClick(Qt.Key_Return)
        compare(ops(), ["activate"])
    }
    function test_old_rows_are_ignored() {
        start()
        field().text = "a"
        field().text = "ab"
        rows(names(["old"]), {gen: 1})
        compare(app.rows, paths)
        rows(names(["other session"]), {session: 0})
        compare(app.rows, paths)
        rows(names(["new"]))
        compare(app.rows[0].title, "new")
    }
    function test_long_wait_is_mentioned() {
        start()
        const hint = status().text
        field().text = "a"
        wait(60)
        compare(status().text, hint)
        tryCompare(status(), "text", "Updating suggestions…", 500)
        rows(paths)
        compare(status().text, hint)
    }

    // Effects

    function test_mode_effect_and_back() {
        start()
        compare(status().text, "Enter launches/opens submenu · Tab completes · Esc closes")
        field().text = "abc"
        rows(paths)
        keyClick(Qt.Key_Return)
        effect("mode", {mode: "convert:currency", text: "1 CHF to ", placeholder: "Currency…", back: "← Conversions"})
        compare([app.mode, field().text, field().cursorPosition], ["convert:currency", "1 CHF to ", 9])
        compare(field().placeholderText, "Currency…")
        compare(status().text, "Enter opens/copies · Tab completes · Esc goes back")
        const back = stage.findChild("back")
        verify(back.visible)
        compare(back.text, "← Conversions")
        tryVerify(() => ops().length === 3)
        rows(paths)
        stage.sent = []
        waitForRendering(app)
        mouseClick(back)
        compare(stage.sent, [{op: "query", session: 1, gen: 3, mode: "main", text: "abc"}])
        compare([app.mode, field().text, back.visible], ["main", "abc", false])
        compare(field().placeholderText, "Search applications…")
        verify(field().activeFocus)
    }
    function test_escape_goes_back_one_level_at_a_time() {
        start()
        enter("conversions")
        enter("convert:currency", paths, "1 CHF to ")
        keyClick(Qt.Key_Escape)
        compare([app.mode, app.backLabel, field().placeholderText], ["conversions", "← From conversions", "In conversions"])
        keyClick(Qt.Key_Escape)
        compare(app.mode, "main")
        verify(!ops().includes("activate"))
        compare(stage.closings, 0)
        keyClick(Qt.Key_Escape)
        compare(stage.closings, 1)
    }
    function test_three_levels() {
        const search = "Search all conversions, or choose a category…"
        start()
        keyClick(Qt.Key_Return)
        effect("mode", {mode: "conversions", text: "", placeholder: search, back: "← Back"})
        tryVerify(() => ops().includes("query"))
        rows(paths)
        field().text = "franc"
        tryVerify(() => stage.sent.filter(each => each.op === "query").length === 2)
        rows(paths)
        keyClick(Qt.Key_Return)
        effect("mode", {mode: "convert:currency", text: "1 CHF to ", placeholder: "Currency: select a source…", back: "← Conversions"})
        const back = stage.findChild("back")
        compare(back.text, "← Conversions")
        stage.sent = []
        keyClick(Qt.Key_Escape)
        compare([app.mode, field().text, field().placeholderText, back.text], ["conversions", "franc", search, "← Back"])
        verify(back.visible)
        compare([stage.next().text, stage.sent.length], ["franc", 0])
        rows(paths)
        keyClick(Qt.Key_Escape)
        compare([app.mode, field().text, field().placeholderText, back.visible], ["main", "", "Search applications…", false])
        compare(status().text, "Enter launches/opens submenu · Tab completes · Esc closes")
    }
    function test_text_effect() {
        start()
        enter("calculator")
        keyClick(Qt.Key_Tab)
        stage.sent = []
        effect("text", {text: "6*10"})
        compare([field().text, field().cursorPosition, app.mode], ["6*10", 4, "calculator"])
        compare(stage.next().text, "6*10")
        rows(paths)
        keyClick(Qt.Key_Tab)
        stage.next()
        effect("text", {text: "6*10"}) // the same text is asked again
        compare(stage.next().op, "query")
    }
    function test_close_error_and_none_effects() {
        start()
        keyClick(Qt.Key_Return)
        effect("none")
        compare([stage.closings, app.generation, app.rows], [0, 0, paths])
        keyClick(Qt.Key_Return)
        effect("error", {message: "This path is gone"})
        compare([stage.closings, status().text], [0, "This path is gone"])
        verify(Qt.colorEqual(status().color, app.theme.error))
        keyClick(Qt.Key_Return)
        effect("close")
        compare(stage.closings, 1)
    }
    function test_effect_of_an_earlier_input() {
        start()
        keyClick(Qt.Key_Return)
        field().text = "typed since"
        effect("mode", {gen: 0, mode: "files", text: ""})
        compare([app.mode, field().text], ["main", "typed since"])
        rows(paths)
        keyClick(Qt.Key_Return)
        const gen = app.generation
        field().text = "and more"
        effect("close", {gen: gen}) // the action has started
        compare(stage.closings, 1)
    }
    function test_effect_of_another_session() {
        start()
        keyClick(Qt.Key_Return)
        app.hide()
        app.show()
        effect("close", {session: 1})
        effect("mode", {mode: "files"})
        compare([stage.closings, app.mode], [0, "main"])
    }

    // Events

    function test_status() {
        start()
        const hint = status().text
        app.receive({event: "status", text: "Offline", tone: "warning"})
        compare(status().text, "Offline")
        verify(Qt.colorEqual(status().color, app.theme.warning))
        field().text = "a"
        rows(paths)
        compare(status().text, "Offline")
        app.receive({event: "status", text: "", tone: "info"})
        compare(status().text, hint)
        app.receive({event: "error", message: "Unknown request: x"})
        compare(status().text, "Unknown request: x")
        enter("files")
        compare(status().text, "Enter opens/copies · Tab completes · Esc goes back")
    }
    function test_changed_data() {
        return [{tag: "listed", modes: ["files", "convert:currency"], asks: true}, {tag: "prefix", modes: ["convert:"], asks: true},
                {tag: "all", modes: ["*"], asks: true}, {tag: "other", modes: ["files", "convert:weight", "quick:"], asks: false},
                {tag: "not a prefix", modes: ["convert"], asks: false}]
    }
    function test_changed(data) {
        start()
        enter("convert:currency", paths, "1 CHF")
        const gen = app.generation
        app.receive({event: "changed", modes: data.modes})
        compare(stage.sent, data.asks ? [{op: "query", session: 1, gen: gen + 1, mode: "convert:currency", text: "1 CHF"}] : [])
        compare(field().text, "1 CHF")
        compare(app.rows, paths)
    }
    function test_changed_is_quiet_and_inactive() {
        start()
        enter("files")
        const hint = status().text
        app.receive({event: "changed", modes: ["files"]})
        keyClick(Qt.Key_Return)
        stage.click(1)
        compare(ops(), ["query"])
        wait(200)
        compare([status().text, app.rows], [hint, paths])
        rows(paths)
        keyClick(Qt.Key_Return)
        compare(ops(), ["query", "activate"])
    }
    function test_changed_during_a_query_of_the_user() {
        start(many(5))
        keyClick(Qt.Key_Down)
        field().text = "a"
        app.receive({event: "changed", modes: ["*"]})
        tryCompare(status(), "text", "Updating suggestions…", 500)
        rows(paths)
        compare(app.selected, 0) // these are the rows of a new text
        app.receive({event: "changed", modes: ["*"]})
        field().text = "ab"
        tryCompare(status(), "text", "Updating suggestions…", 500)
    }
    function test_changed_keeps_the_selection_data() {
        const note = {kind: "message", title: "note"}
        return [{tag: "still there", rows: many(6), selected: 3},
                {tag: "shorter", rows: many(3), selected: 0},
                {tag: "now a message", rows: [note, ...many(2), note, ...many(2)], selected: 1},
                {tag: "only messages", rows: [note], selected: -1}]
    }
    function test_changed_keeps_the_selection(data) {
        start(many(5))
        for (let count = 0; count < 3; count++) keyClick(Qt.Key_Down)
        app.receive({event: "changed", modes: ["main"]})
        rows(data.rows)
        compare(app.selected, data.selected)
    }
    function test_changed_keeps_the_position() {
        start(many(40))
        for (let count = 0; count < 20; count++) keyClick(Qt.Key_Down)
        const top = stage.results.contentY
        verify(top > 0)
        app.receive({event: "changed", modes: ["main"]})
        rows(many(41))
        compare([app.selected, stage.results.contentY], [20, top])
        app.receive({event: "changed", modes: ["main"]})
        rows(many(21))
        compare([app.selected, stage.results.contentY], [20, 21 * 46 - stage.results.height])
    }
    function test_changed_while_hidden() {
        start()
        app.hide()
        stage.sent = []
        app.receive({event: "changed", modes: ["*"]})
        compare(stage.sent, [])
    }

    // The helper

    function test_helper_stops_and_starts() {
        start()
        enter("files", paths, "abc")
        const gen = app.generation
        app.helperStopped()
        compare(status().text, "Search stopped. Restarting…")
        verify(Qt.colorEqual(status().color, app.theme.warning))
        compare(app.rows, paths)
        keyClick(Qt.Key_Return)
        stage.click(1)
        field().text = "abcd"
        wait(120)
        compare(stage.sent, [])
        app.helperStarted()
        compare(stage.sent, [{op: "open", session: 1}, {op: "query", session: 1, gen: gen + 2, mode: "files", text: "abcd"}])
        rows(names(["main"]), {gen: 0})
        compare(app.rows, paths)
        keyClick(Qt.Key_Return)
        compare(stage.sent.length, 2)
        rows(names(["found"]))
        compare(app.rows[0].title, "found")
        verify(status().text !== "Search stopped. Restarting…")
        keyClick(Qt.Key_Return)
        compare(stage.sent.length, 3)
    }
    function test_helper_dies_during_an_activation() {
        start()
        keyClick(Qt.Key_Return)
        app.helperStopped()
        app.helperStarted()
        rows(paths)
        stage.sent = []
        keyClick(Qt.Key_Return)
        compare(ops(), ["activate"])
    }
    function test_helper_stops_while_hidden() {
        start()
        app.hide()
        stage.sent = []
        app.helperStopped()
        app.helperStarted()
        compare(stage.sent, [])
        app.show()
        compare(ops(), ["open"])
    }
    function test_helper_restarts_after_the_window_closed() {
        start()
        app.helperStopped()
        compare(stage.restarts, [3000])
        app.hide()
        app.helperStarted()
        compare(stage.sent, []) // no `close` to the dead helper, no `open` for the closed session
        app.show()
        compare(stage.sent, [{op: "open", session: 2}])
    }
    function test_three_exits_in_a_row() {
        start()
        const exit = () => { app.helperStarted(); app.helperStopped() }
        app.helperStopped()
        exit()
        compare([stage.restarts, status().text], [[3000, 3000], "Search stopped. Restarting…"])
        exit()
        compare(stage.restarts, [3000, 3000])
        compare([app.helperUnavailable, status().text], [true, "Search is unavailable. Reopen the launcher to retry."])
        verify(Qt.colorEqual(status().color, app.theme.error))
        compare(app.rows, paths)
        app.hide()
        compare(stage.restarts.length, 2)
        stage.sent = []
        app.show()
        compare(stage.restarts, [3000, 3000, 0])
        verify(!app.helperUnavailable)
        compare(stage.sent, [])
        app.helperStarted()
        compare(stage.sent, [{op: "open", session: 2}])
        app.helperStopped() // counts from the start again
        compare(stage.restarts, [3000, 3000, 0, 3000])
    }
    function test_rows_between_exits() {
        start()
        for (let count = 0; count < 5; count++) {
            app.helperStopped()
            compare(status().text, "Search stopped. Restarting…")
            app.helperStarted()
            rows(paths)
        }
        compare(stage.restarts, [3000, 3000, 3000, 3000, 3000])
    }
    function test_exits_while_hidden() {
        for (let count = 0; count < 3; count++) app.helperStopped()
        compare(stage.restarts, [3000, 3000])
        app.show()
        compare(stage.restarts, [3000, 3000, 0])
    }
    function test_shown_before_the_first_helper() {
        app.helperRunning = false
        app.show()
        compare(stage.sent, [])
        verify(status().text !== "Search stopped. Restarting…")
        app.helperStarted()
        compare(stage.sent, [{op: "open", session: 1}])
        rows(paths)
        compare(app.rows, paths)
    }

    // Looks that carry meaning

    function test_plain_text_and_full_text_on_hover() {
        const long = "/home/robin/" + "folder/".repeat(40) + "<b>end</b>"
        start([{kind: "path", title: "File: <b>end</b>", detail: long}])
        const detail = findChild(stage.row(0), "detail")
        compare(detail.elide, Text.ElideMiddle)
        verify(stage.row(0).cut)
        verify(!findChild(stage.row(0), "title").truncated)
        mouseMove(stage.row(0))
        let tip = null
        tryVerify(() => { tip = findChild(stage.row(0), "tip"); return tip?.opened }, 1500)
        compare(tip.contentItem.textFormat, Text.PlainText)
        verify(tip.text.endsWith(long))
        keyClick(Qt.Key_Escape)
        compare(stage.closings, 1) // the tooltip does not take the key
    }
    function test_icons() {
        const asked = []
        app.iconSource = name => { asked.push(name); return name === "good" ? Qt.resolvedUrl("dot.svg") : name === "bad" ? Qt.resolvedUrl("missing.svg") : "" }
        ignoreWarning(/Cannot open: .*missing\.svg/)
        start([{kind: "app", title: "a", icon: "good"}, {kind: "app", title: "b", icon: "bad"},
               {kind: "app", title: "c", icon: "unknown"}, {kind: "app", title: "d"}, paths[0]])
        const glyph = index => findChild(stage.row(index), "glyph").visible
        tryCompare(findChild(stage.row(0), "icon"), "status", Image.Ready)
        tryCompare(findChild(stage.row(1), "icon"), "status", Image.Error)
        compare([0, 1, 2, 3, 4].map(glyph), [false, true, true, true, false])
        compare(asked.sort(), ["bad", "good", "unknown"])
    }
    function test_small_window() {
        stage.width = 480
        stage.height = 360
        start(many(40))
        app.receive({event: "status", text: "A long message about the index. ".repeat(12), tone: "error"})
        waitForRendering(app)
        const strip = stage.findChild("strip")
        verify(strip.mapToItem(app, 0, strip.height).y <= 360)
        verify(stage.results.height >= 3 * 46)
        keyClick(Qt.Key_Up)
        const bottom = 40 * 46 - stage.results.contentY
        fuzzyCompare(bottom, stage.results.height, 0.5) // the last row is in full view
    }
    function test_passing_message_keeps_the_height() {
        start()
        app.receive({event: "status", text: "A long message about the index. ".repeat(6), tone: "warning"})
        waitForRendering(app)
        const height = stage.results.height
        field().text = "a"
        tryCompare(status(), "text", "Updating suggestions…", 500)
        wait(30)
        compare(stage.results.height, height)
    }
}

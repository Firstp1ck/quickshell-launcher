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
    TextEdit { id: source; visible: false; textFormat: TextEdit.PlainText }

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
        rows(list ?? paths)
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
    function test_undo_after_reopening_does_not_bring_back_deleted_text() {
        start()
        for (const key of ["a", "b"]) keyClick(key)
        for (let count = 0; count < 2; count++) keyClick(Qt.Key_Backspace)
        compare(field().text, "")
        keyClick(Qt.Key_Z, Qt.ControlModifier)
        verify(field().text !== "") // within one opening undo works
        while (field().text) keyClick(Qt.Key_Backspace)
        app.hide()
        app.show()
        rows(paths)
        stage.sent = []
        keySequence(StandardKey.Undo)
        keyClick(Qt.Key_Z, Qt.ControlModifier)
        compare(field().text, "")
        keyClick(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
        compare([field().text, app.text], ["", ""])
        compare(stage.sent, [])
        keyClick("c")
        compare([field().text, app.text], ["c", "c"])
    }
    function test_hide_stops_a_paused_query() {
        start()
        enter("files")
        field().text = "abc"
        app.hide()
        wait(150)
        compare(ops(), ["close"])
    }

    function test_showing_again_ends_the_wait_of_the_earlier_session() {
        start()
        const hint = status().text
        field().text = "a"
        tryCompare(status(), "text", "Updating suggestions…", 500)
        app.show()
        compare(status().text, hint)
        wait(60)
        compare(status().text, hint)
        tryCompare(status(), "text", "Updating suggestions…", 500) // the new session waits on its own
        rows(paths)
        compare(status().text, hint)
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
    function test_showing_again_drops_the_points_of_the_earlier_session() {
        app.tracing = true
        app.show()
        rows(paths)
        field().text = "a"
        rows(paths)
        app.show()
        stage.sent = []
        for (const stage of [1, 2, 3]) app.frameReached(stage)
        compare(points(), ["visible 2.0"])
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
    function test_a_right_click_leaves_the_keyboard_in_the_field() {
        start()
        const opened = () => {
            mouseClick(field(), 50, 10, Qt.RightButton)
            verify(field().activeFocus)
            keyClick(Qt.Key_Menu)
            verify(field().activeFocus)
        }
        opened()
        keyClick("a")
        compare(app.text, "a")
        opened()
        app.hide()
        app.show()
        rows(paths)
        verify(field().activeFocus)
        keyClick("b")
        compare(app.text, "b")
        rows(paths)
        stage.sent = []
        keyClick(Qt.Key_Down)
        keyClick(Qt.Key_Return)
        compare(stage.next().row, 1)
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
    function test_click_after_a_completion() {
        start()
        enter("calculator")
        tryCompare(app, "clicksIgnored", false)
        stage.click(1)
        compare(stage.next().row, 1)
        effect("text", {text: "6*10"})
        stage.next()
        rows(paths)
        stage.click(1)
        compare(stage.sent, [])
        tryCompare(app, "clicksIgnored", false)
        stage.click(1)
        compare(ops(), ["activate"])
    }
    function test_click_after_the_error_of_a_deleted_path() {
        start()
        enter("files")
        tryCompare(app, "clicksIgnored", false)
        stage.click(0)
        compare(stage.next().op, "activate")
        effect("error", {message: "gone"})
        app.receive({event: "changed", modes: ["files"]})
        compare(stage.next().op, "query")
        rows(paths.slice(1))
        compare(app.status, "gone")
        stage.click(0)
        compare(stage.sent, [])
        tryCompare(app, "clicksIgnored", false)
        stage.click(0)
        compare(ops(), ["activate"])
    }
    function test_click_after_a_completion_by_keyboard() {
        start()
        enter("calculator")
        tryCompare(app, "clicksIgnored", false)
        keyClick(Qt.Key_Tab)
        effect("text", {text: "6*10"})
        rows(paths)
        stage.sent = []
        stage.click(1)
        compare(stage.sent, [{op: "activate", session: 1, gen: app.generation, row: 1, key: "enter"}])
    }
    function test_only_typing_pauses() {
        start()
        keyClick(Qt.Key_Return)
        effect("mode", {mode: "calculator", text: "", placeholder: "", back: "← Back"})
        compare(ops(), ["activate", "query"])
        rows(paths)
        keyClick(Qt.Key_Tab)
        stage.sent = []
        effect("text", {text: "6*10"})
        compare(stage.sent, [{op: "query", session: 1, gen: 2, mode: "calculator", text: "6*10"}])
        rows(paths)
        keyClick(Qt.Key_Return)
        effect("mode", {mode: "files", text: "", placeholder: "", back: "← Back"})
        rows(paths)
        keyClick("a")
        stage.sent = []
        keyClick(Qt.Key_Escape) // during the pause for the typed key
        compare(stage.sent, [{op: "query", session: 1, gen: 5, mode: "calculator", text: "6*10"}])
        wait(120)
        compare(stage.sent.length, 1)
    }
    function test_pasted_line_breaks_become_spaces_data() {
        // The text before and after the pasted one is "ab", with the cursor between the two letters.
        return [{tag: "each kind", pasted: "1\r\n2\n3\r4", text: "a1 2 3 4b", cursor: 8},
                {tag: "several in a row", pasted: "1\n\n\r\n2", text: "a1 2b", cursor: 4},
                {tag: "at the end", pasted: "1\n", text: "a1 b", cursor: 3},
                {tag: "at the beginning", pasted: "\n1", text: "a 1b", cursor: 3},
                {tag: "spaces stay", pasted: "  1 \n 2  ", text: "a  1   2  b", cursor: 10},
                {tag: "none", pasted: " 1 ", text: "a 1 b", cursor: 4}]
    }
    function test_pasted_line_breaks_become_spaces(data) {
        start()
        field().text = "ab"
        rows(paths)
        field().cursorPosition = 1
        stage.sent = []
        source.text = data.pasted
        source.selectAll()
        source.copy()
        keySequence(StandardKey.Paste)
        compare([field().text, field().cursorPosition, app.text], [data.text, data.cursor, data.text])
        compare(stage.sent.map(each => each.text), [data.text]) // asked once, never with a line break
        keySequence(StandardKey.Undo)
        compare([field().text, app.text], ["ab", "ab"])
        keySequence(StandardKey.Redo)
        compare([field().text, app.text], [data.text, data.text])
    }
    function test_a_paste_that_fills_the_field_keeps_the_words_apart_data() {
        // Qt cuts the pasted text at the limit. The field held "ab", with the cursor between the two letters.
        return [{tag: "one break", pasted: "b\nc", limit: 5, text: "ab cb", cursor: 4},
                {tag: "cut", pasted: "1\n2\n345", limit: 6, text: "a1 2 b", cursor: 5},
                {tag: "several in a row", pasted: "1\r\n2", limit: 6, text: "a1 2b", cursor: 4}]
    }
    function test_a_paste_that_fills_the_field_keeps_the_words_apart(data) {
        start()
        field().maximumLength = data.limit
        field().text = "ab"
        rows(paths)
        field().cursorPosition = 1
        stage.sent = []
        source.text = data.pasted
        source.selectAll()
        source.copy()
        keySequence(StandardKey.Paste)
        compare([field().text, field().cursorPosition, app.text], [data.text, data.cursor, data.text])
        compare(stage.sent.map(each => each.text), [data.text])
        keySequence(StandardKey.Undo)
        compare([field().text, app.text], ["ab", "ab"])
        keySequence(StandardKey.Redo)
        compare([field().text, app.text], [data.text, data.text])
    }
    function test_a_completion_stays_as_the_helper_sent_it() {
        start()
        keyClick(Qt.Key_Tab)
        stage.sent = []
        effect("text", {text: "/home/robin/two\nlines"})
        compare(stage.sent.map(each => each.text), ["/home/robin/two\nlines"])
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
    function test_a_mode_change_empties_the_list() {
        start()
        keyClick(Qt.Key_Return)
        effect("mode", {mode: "clipboard", text: "", placeholder: "", back: "← Back"})
        compare([app.rows, stage.results.count, app.selected], [[], 0, -1])
        tryVerify(() => ops().includes("query"))
        rows(names(["private"], "clipboard"))
        keyClick(Qt.Key_Escape)
        compare([app.mode, app.rows, stage.results.count], ["main", [], 0])
        rows(paths)
        compare([app.rows, app.selected], [paths, 0])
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
    function test_leaving_a_mode_ends_the_wait_for_its_activation_data() {
        return [{tag: "error", more: {message: "This path is gone"}}, {tag: "text", more: {text: "late"}},
                {tag: "mode", more: {mode: "clipboard", text: "late"}}, {tag: "none"}]
    }
    function test_leaving_a_mode_ends_the_wait_for_its_activation(data) {
        start()
        const hint = status().text
        enter("files")
        const left = app.generation
        keyClick(Qt.Key_Return)
        keyClick(Qt.Key_Escape)
        rows(paths)
        stage.sent = []
        keyClick(Qt.Key_Return)
        compare(stage.sent, [{op: "activate", session: 1, gen: app.generation, row: 0, key: "enter"}])
        effect(data.tag, Object.assign({gen: left}, data.more))
        compare([app.mode, app.text, status().text, app.rows, stage.sent.length], ["main", "", hint, paths, 1])
        keyClick(Qt.Key_Return)
        compare(stage.sent.length, 1) // the activation of this mode still waits for its own effect
        effect("mode", {mode: "web", text: ""})
        compare(app.mode, "web")
    }
    function test_a_late_close_of_a_left_mode_still_closes() {
        start()
        enter("files")
        const left = app.generation
        keyClick(Qt.Key_Return)
        keyClick(Qt.Key_Escape)
        rows(paths)
        effect("close", {gen: left})
        compare(stage.closings, 1)
    }
    function test_a_close_that_nobody_waits_for_closes_nothing() {
        start()
        effect("close") // without any activation
        enter("files")
        const left = app.generation
        effect("close", {gen: left - 1})
        keyClick(Qt.Key_Return)
        keyClick(Qt.Key_Escape)
        rows(paths)
        effect("close", {gen: left + 1}) // of the mode that was gone back to
        effect("none", {gen: left})
        effect("close", {gen: left}) // its activation has had its effect
        compare(stage.closings, 0)
    }
    function test_a_left_activation_is_forgotten_with_its_session() {
        start()
        enter("files")
        const left = app.generation
        keyClick(Qt.Key_Return)
        keyClick(Qt.Key_Escape)
        app.show()
        rows(paths)
        effect("close", {gen: left})
        compare(stage.closings, 0)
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
    function test_the_error_of_an_activation_ends_with_the_text_data() {
        return [{tag: "typing", change: () => keyClick("a")}, {tag: "deleting", change: () => keyClick(Qt.Key_Backspace)},
                {tag: "pasting", change: () => field().text = "one\ntwo"},
                {tag: "completing", change: () => { keyClick(Qt.Key_Tab); effect("text", {text: "/home/robin/a"}) }}]
    }
    function test_the_error_of_an_activation_ends_with_the_text(data) {
        start()
        enter("files", paths, "report")
        const hint = status().text
        keyClick(Qt.Key_Return)
        effect("error", {message: "gone"})
        app.receive({event: "changed", modes: ["files"]})
        rows(paths.slice(1))
        compare(status().text, "gone")
        keyClick(Qt.Key_Down)
        compare(status().text, "gone")
        data.change()
        compare(status().text, hint)
        rows(paths)
        compare(status().text, hint)
    }
    function test_other_notices_outlive_the_text_data() {
        return [{tag: "status", message: {event: "status", text: "Offline", tone: "warning"}, text: "Offline"},
                {tag: "error", message: {event: "error", message: "Unknown request: x"}, text: "Unknown request: x"}]
    }
    function test_other_notices_outlive_the_text(data) {
        start()
        enter("files")
        keyClick(Qt.Key_Return)
        effect("error", {message: "gone"})
        app.receive(data.message)
        keyClick("a")
        rows(paths)
        compare(status().text, data.text)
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
    function test_changed_follows_the_selected_row_data() {
        const [a, b, c, d] = many(4)
        const twin = {kind: "clipboard", title: "same"}
        const app1 = {kind: "app", title: "Editor", detail: "One"}
        const app2 = {kind: "app", title: "Editor", detail: "Two"}
        return [{tag: "a row above is gone", before: [a, b, c, d], down: 2, after: [a, c, d], selected: 1},
                {tag: "a new row above", before: [a, b, c], down: 1, after: [d, a, b, c], selected: 2},
                {tag: "it is gone", before: [a, b, c, d], down: 2, after: [a, b, d], selected: 0},
                {tag: "another detail", before: [app1, app2], down: 1, after: [app2, app1], selected: 0},
                {tag: "the second of two alike", before: [twin, a, twin], down: 2, after: [b, twin, a, twin], selected: 3},
                {tag: "the second of two alike is gone", before: [a, twin, twin], down: 2, after: [a, twin], selected: 0},
                {tag: "the first of two alike, with one left", before: [a, twin, twin], down: 1, after: [a, twin], selected: 1}]
    }
    function test_changed_follows_the_selected_row(data) {
        start(data.before)
        for (let count = 0; count < data.down; count++) keyClick(Qt.Key_Down)
        app.receive({event: "changed", modes: ["main"]})
        rows(data.after)
        compare(app.selected, data.selected)
        stage.sent = []
        keyClick(Qt.Key_Return)
        compare(stage.next().row, data.selected)
    }
    function test_changed_keeps_a_moved_row_in_view() {
        start(many(40))
        for (let count = 0; count < 8; count++) keyClick(Qt.Key_Down)
        const list = stage.results
        const top = list.contentY
        app.receive({event: "changed", modes: ["main"]})
        rows(names(["x", "y", "z", "u", "v", "w"]).concat(many(40)))
        compare(app.selected, 14)
        compare(list.contentY, 15 * 46 - list.height) // no further than needed
        app.receive({event: "changed", modes: ["main"]})
        rows(many(40))
        compare(app.selected, 8)
        compare(list.contentY, Math.min(8 * 46, 15 * 46 - list.height))
        verify(top !== list.contentY)
    }
    function test_changed_does_not_scroll_to_a_row_out_of_view() {
        start(many(40))
        stage.results.contentY = 1000
        app.receive({event: "changed", modes: ["main"]})
        rows(names(["x"]).concat(many(40)))
        compare([app.selected, stage.results.contentY], [1, 1000])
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
    function test_tip_covers_neither_its_row_nor_the_status_line_data() {
        const rows = []
        for (const length of [6, 40, 400])
            for (const index of [0, 2, 4]) rows.push({tag: length + " folders, row " + index, length: length, index: index})
        return rows
    }
    function test_tip_covers_neither_its_row_nor_the_status_line(data) {
        suite.width = stage.width = 480
        suite.height = stage.height = 360
        const long = "/home/robin/" + "folder/".repeat(data.length) + "end"
        start(Array.from({length: 9}, () => ({kind: "path", title: "File: end " + "x".repeat(60), detail: long})))
        app.receive({event: "status", text: "A long message about the index. ".repeat(5), tone: "error"})
        waitForRendering(app)
        const row = stage.row(data.index)
        mouseMove(row, 50, 5)
        let tip = null
        tryVerify(() => { tip = findChild(row, "tip"); return tip?.opened }, 1500)
        const frame = tip.background.mapToItem(app, 0, 0, tip.background.width, tip.background.height)
        const own = row.mapToItem(app, 0, 0, row.width, row.height)
        const strip = stage.findChild("strip").mapToItem(app, 0, 0)
        const place = [frame.top, frame.bottom, own.top, own.bottom, strip.y].join(" ")
        verify(frame.left >= 0 && frame.right <= 480 && frame.top >= 0, place)
        verify(frame.bottom <= own.top || frame.top >= own.bottom, place)
        verify(frame.bottom <= strip.y, place)
        verify(frame.height > 30, place)
        verify(tip.contentItem.height >= tip.contentItem.contentHeight, place) // no line is drawn over the frame
        if (data.length !== 40) compare(tip.contentItem.truncated, data.length === 400)
        suite.width = 600
        suite.height = 500
    }
    function test_status_tip_stays_over_its_line() {
        suite.width = stage.width = 480
        suite.height = stage.height = 360
        start()
        app.receive({event: "status", text: "A long message about the index. ".repeat(60), tone: "error"})
        waitForRendering(app)
        const strip = stage.findChild("strip")
        mouseMove(strip)
        let tip = null
        tryVerify(() => { tip = findChild(strip, "tip"); return tip?.opened }, 1500)
        const frame = tip.background.mapToItem(app, 0, 0, tip.background.width, tip.background.height)
        verify(frame.top >= 0 && frame.bottom <= strip.mapToItem(app, 0, 0).y, frame.top + " " + frame.bottom)
        suite.width = 600
        suite.height = 500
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
    function test_reused_delegates_update_all_row_fields() {
        app.iconSource = name => name ? Qt.resolvedUrl("dot.svg") : ""
        start([
            {kind: "app", title: "Editor", detail: "Text editor", icon: "edit"},
            {kind: "message", title: "Warning note", detail: "Check disk", tone: "warning"},
        ])
        const first = stage.row(0)
        const second = stage.row(1)
        tryCompare(findChild(first, "icon"), "status", Image.Ready)
        compare(findChild(first, "title").text, "Editor")
        compare(findChild(second, "title").text, "Warning note")
        verify(Qt.colorEqual(findChild(second, "title").color, app.theme.warning))

        field().text = "x"
        rows([
            {kind: "message", title: "Error note", detail: "Failed", tone: "error"},
            {kind: "path", title: "File: notes.txt", detail: "/home/robin/notes.txt"},
        ])
        compare(stage.row(0), first)
        compare(stage.row(1), second)
        compare(findChild(first, "title").text, "Error note")
        compare(findChild(first, "detail").text, "Failed")
        verify(Qt.colorEqual(findChild(first, "title").color, app.theme.error))
        compare(findChild(first, "icon").source.toString(), "")
        compare(findChild(second, "title").text, "File: notes.txt")
        compare(findChild(second, "detail").text, "/home/robin/notes.txt")
        compare(app.selected, 1)
    }
}

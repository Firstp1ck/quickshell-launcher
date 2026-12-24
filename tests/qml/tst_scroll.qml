import QtTest
import "../../quickshell/launcher/scroll.js" as Scroll

// A view of 200 px over ten rows of 40 px (400 px), so the list can scroll from 0 to 200.
// The numbers are worked out by hand from the rule.
TestCase {
    name: "Scroll"

    function test_follow_data() {
        return [
            {tag: "down, middle 60 is above the middle 100", top: 0, row: 40, down: true, to: 0},
            {tag: "down, middle 100 is the middle", top: 0, row: 80, down: true, to: 0},
            {tag: "down, middle 140 passed it", top: 0, row: 120, down: true, to: 40},
            {tag: "down, already scrolled, keeps the row in the middle", top: 40, row: 160, down: true, to: 80},
            {tag: "down, stops at the end", top: 200, row: 320, down: true, to: 200},
            {tag: "down, middle 340 would need 240", top: 180, row: 320, down: true, to: 200},
            {tag: "up, middle 340 is below the middle 300", top: 200, row: 320, down: false, to: 200},
            {tag: "up, middle 300 is the middle", top: 200, row: 280, down: false, to: 200},
            {tag: "up, middle 260 passed it", top: 200, row: 240, down: false, to: 160},
            {tag: "up, stops at the start", top: 20, row: 40, down: false, to: 0},
            {tag: "wrapped down to the first row", top: 200, row: 0, down: true, to: 0},
            {tag: "wrapped up to the last row", top: 0, row: 360, down: false, to: 200},
            {tag: "down, the row is above after the wheel", top: 200, row: 120, down: true, to: 40},
            {tag: "up, the row is cut at the bottom after the wheel", top: 10, row: 200, down: false, to: 120},
            {tag: "all rows fit", top: 0, row: 80, down: true, content: 120, to: 0}
        ]
    }
    function test_follow(data) {
        compare(Scroll.follow(data.top, 200, data.content ?? 400, data.row, 40, data.down), data.to)
    }
}

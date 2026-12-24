import QtQuick
import QtTest

// Every recorded sequence plays through: App sends exactly the requests of the file, in this order.
TestCase {
    id: suite
    name: "Fixtures"
    when: windowShown
    width: 600
    height: 500
    visible: true

    Component { id: stages; Stage { test: suite } }

    function test_sequence_data() {
        return ["main", "main-typing", "main-tab", "launch", "files", "files-building", "files-ready", "calculator",
                "calculator-invalid", "conversions", "currency-offline", "back", "clipboard", "repos-scanning",
                "quick-actions", "quick-session", "currency-typo", "currency-typo-corrected", "fetch-rate", "helper-restarted-hidden", "error-status", "none", "unknown-request", "helper-stopped",
                "helper-restarted", "long-text"].map(name => ({tag: name}))
    }
    function test_sequence(data) {
        createTemporaryObject(stages, suite).play(data.tag)
    }
}

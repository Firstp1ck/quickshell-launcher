import QtTest
import "../../quickshell/launcher"
import "../../quickshell/launcher/size.js" as Size

TestCase {
    name: "Size"
    Theme { id: theme }

    function test_clamp_data() {
        return [
            {tag: "large screen", screen: {width: 2560, height: 1440}, to: {width: 600, height: 500}},
            {tag: "same size", screen: {width: 600, height: 500}, to: {width: 600, height: 500}},
            {tag: "narrow", screen: {width: 480, height: 800}, to: {width: 480, height: 500}},
            {tag: "low", screen: {width: 1024, height: 400}, to: {width: 600, height: 400}},
            {tag: "both", screen: {width: 480, height: 360}, to: {width: 480, height: 360}}
        ]
    }
    function test_clamp(data) { compare(Size.clamp(theme.window, data.screen), data.to) }
}

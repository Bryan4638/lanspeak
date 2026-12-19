import QtQuick
import QtQuick.Controls

Slider {
    id: s
    implicitHeight: 24
    background: Rectangle {
        x: s.leftPadding
        y: s.topPadding + s.availableHeight / 2 - height / 2
        width: s.availableWidth; height: 4; radius: 2
        color: Theme.surfaceAlt
        Rectangle { width: s.visualPosition * parent.width; height: parent.height; radius: 2; color: Theme.accent }
    }
    handle: Rectangle {
        x: s.leftPadding + s.visualPosition * (s.availableWidth - width)
        y: s.topPadding + s.availableHeight / 2 - height / 2
        width: 16; height: 16; radius: 8
        color: s.pressed ? Qt.lighter(Theme.accent, 1.2) : "white"
        border.color: Theme.accent; border.width: 2
        scale: s.hovered || s.pressed ? 1.15 : 1
        Behavior on scale { NumberAnimation { duration: 100 } }
    }
}

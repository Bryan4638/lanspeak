import QtQuick

// Medidor de nivel de micro con marca de umbral (0..1).
Rectangle {
    id: m
    property real level: 0
    property real threshold: -1   // <0 = sin marca
    property bool active: false
    implicitHeight: 8
    radius: height / 2
    color: Theme.surfaceAlt
    clip: true

    Rectangle {
        width: parent.width * m.level
        height: parent.height
        radius: parent.radius
        color: m.active ? Theme.online : Theme.textFaint
        Behavior on width { NumberAnimation { duration: 60 } }
    }
    Rectangle {
        visible: m.threshold >= 0
        x: parent.width * m.threshold - 1
        width: 2; height: parent.height
        color: Theme.accent
    }
}

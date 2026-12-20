import QtQuick
import LanSpeak

// Un video (cámara o pantalla) con nombre; avatar mientras llega el primer frame.
Rectangle {
    id: tile
    property string stream
    property string name
    property string kind: "camera"
    property color tint: Theme.accent
    property string peerId: ""
    property bool speaking: false
    property bool compact: false
    signal clicked()

    radius: compact ? 10 : 14
    color: "#08090C"
    border.width: speaking ? 3 : 1
    border.color: speaking ? Theme.online : "#2A2E38"
    Behavior on border.color { ColorAnimation { duration: 120 } }

    VideoView {
        id: vv
        anchors.fill: parent
        anchors.margins: tile.border.width
        streamId: tile.stream
        cover: tile.kind === "camera"
    }

    Column {
        anchors.centerIn: parent
        visible: !vv.hasFrame
        spacing: 10
        Avatar { anchors.horizontalCenter: parent.horizontalCenter; size: tile.compact ? 36 : 56; name: tile.name; tint: tile.tint; peerId: tile.peerId }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            visible: !tile.compact
            text: tile.kind === "screen" ? "Conectando pantalla…" : "Conectando cámara…"
            color: Theme.textMuted; font.pixelSize: 12
        }
    }

    Rectangle {
        anchors.left: parent.left; anchors.bottom: parent.bottom
        anchors.margins: tile.compact ? 6 : 10
        height: tile.compact ? 20 : 26
        width: labelRow.implicitWidth + (tile.compact ? 12 : 18)
        radius: height / 2
        color: "#B0000000"
        Row {
            id: labelRow
            anchors.centerIn: parent
            spacing: 5
            Icon { visible: tile.kind === "screen"; name: "monitor"; size: tile.compact ? 11 : 13; color: "white"; anchors.verticalCenter: parent.verticalCenter }
            Text {
                id: label
                text: tile.name
                color: "white"
                font.pixelSize: tile.compact ? 11 : 12; font.weight: Font.Medium
            }
        }
    }

    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: tile.clicked() }
}

import QtQuick
import QtQuick.Controls

ItemDelegate {
    id: d
    required property string peerId
    required property string name
    required property string status
    required property bool connected
    required property int latency
    required property string avatarColor
    required property string fingerprint
    required property string address
    required property int unread
    property bool selected: false

    height: 56
    hoverEnabled: true
    padding: 0

    background: Rectangle {
        anchors.fill: parent
        anchors.leftMargin: 8; anchors.rightMargin: 8
        radius: Theme.radius
        color: d.selected ? Theme.accentSoft : d.hovered ? Theme.surfaceHover : "transparent"
        Behavior on color { ColorAnimation { duration: 120 } }
    }

    contentItem: Item {
        Avatar {
            id: av
            x: 20
            anchors.verticalCenter: parent.verticalCenter
            size: 36
            name: d.name
            tint: d.avatarColor
            peerId: d.peerId
            status: d.status
            opacity: d.connected ? 1 : 0.45
        }
        Column {
            anchors.left: av.right; anchors.leftMargin: 12
            anchors.right: badge.visible ? badge.left : lat.left; anchors.rightMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2
            Text {
                width: parent.width
                text: d.name
                color: Theme.text
                elide: Text.ElideRight
                font.pixelSize: 14; font.family: Theme.font; font.weight: Font.Medium
            }
            Text {
                text: d.connected ? Theme.statusLabel(d.status)
                      : d.status === "offline" ? "Desconectado" : "Conectando…"
                color: Theme.textMuted
                font.pixelSize: 12; font.family: Theme.font
            }
        }
        Rectangle {
            id: badge
            visible: d.unread > 0
            anchors.right: parent.right; anchors.rightMargin: 18
            anchors.verticalCenter: parent.verticalCenter
            height: 20; radius: 10
            width: Math.max(20, badgeText.implicitWidth + 12)
            color: Theme.accent
            Text {
                id: badgeText
                anchors.centerIn: parent
                text: d.unread > 99 ? "99+" : d.unread
                color: "white"
                font.pixelSize: 11; font.weight: Font.Bold
            }
        }
        Text {
            id: lat
            anchors.right: parent.right; anchors.rightMargin: 20
            anchors.verticalCenter: parent.verticalCenter
            visible: d.latency >= 0 && !badge.visible
            text: d.latency + " ms"
            color: d.latency < 30 ? Theme.online : d.latency < 100 ? Theme.away : Theme.busy
            font.pixelSize: 11; font.family: Theme.font
        }
    }
}

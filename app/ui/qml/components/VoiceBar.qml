import QtQuick
import QtQuick.Layouts

// Barra compacta en la barra lateral mientras hay una llamada (estilo TeamSpeak).
Rectangle {
    id: bar
    signal openChat(string peerId)
    signal openRoom()
    readonly property bool inRoom: rooms.myRoomId !== "" && voice.callState === ""
    implicitHeight: 64
    color: Theme.surfaceAlt

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 14; anchors.rightMargin: 10
        spacing: 8

        Column {
            Layout.fillWidth: true
            spacing: 2
            Text {
                text: bar.inRoom ? "● Voz de sala" : voice.callState === "active" ? "● Voz conectada" : "● Llamando…"
                color: bar.inRoom || voice.callState === "active" ? Theme.online : Theme.away
                font.pixelSize: 12; font.weight: Font.DemiBold
            }
            Text {
                width: parent.width
                elide: Text.ElideRight
                text: bar.inRoom ? rooms.myRoomName
                      : voice.callPeerName + (voice.callState === "active" ? " · " + voice.callDuration : "")
                color: Theme.textMuted
                font.pixelSize: 12
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: bar.inRoom ? bar.openRoom() : bar.openChat(voice.callPeerId) }
            }
        }
        RoundIcon { size: 34; glyph: voice.muted ? "mic-off" : "mic"; active: voice.muted; tip: "Micrófono"; onClicked: voice.toggleMute() }
        RoundIcon { size: 34; glyph: voice.deafened ? "headphone-off" : "headphones"; active: voice.deafened; tip: "Audio"; onClicked: voice.toggleDeafen() }
        RoundIcon {
            size: 34; glyph: bar.inRoom ? "log-out" : "phone-off"; danger: true
            tip: bar.inRoom ? "Salir de la sala" : "Colgar"
            onClicked: bar.inRoom ? rooms.leave() : voice.hangup()
        }
    }
}

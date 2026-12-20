import QtQuick
import QtQuick.Controls

// Modo compacto (llamada o sala): ventana pequeña, sin marco y siempre encima con
// quién habla y los controles de voz. Se arrastra y recuerda dónde la dejaste.
Window {
    id: cw
    property var anchorWindow
    signal expandRequested()

    readonly property bool inCall: voice.callState === "active" || voice.callState === "outgoing"
    readonly property bool inRoom: rooms.myRoomId !== ""
    property bool avatarsOnly: app.uiSetting("compact.avatarsOnly", "0") === "1"

    // Participantes: [{peerId, name, color, me, muted, deafened, speaking}]
    readonly property var people: {
        if (inRoom) {
            return rooms.myRoomMembers.map(m => ({
                peerId: m.peerId, name: m.me ? "Tú" : m.name, color: m.color, me: m.me,
                muted: m.muted, deafened: m.deafened,
                speaking: m.me ? voice.transmitting : rooms.speakingPeers.indexOf(m.peerId) >= 0 }))
        }
        if (inCall) {
            return [{ peerId: "me", name: "Tú", color: app.avatarColor, me: true, muted: voice.muted,
                      deafened: voice.deafened, speaking: voice.transmitting && voice.callState === "active" },
                    { peerId: voice.callPeerId, name: voice.callPeerName, color: voice.callPeerColor, me: false,
                      muted: voice.peerMuted, deafened: voice.peerDeafened, speaking: voice.remoteSpeaking }]
        }
        return []
    }
    readonly property string titleText: inRoom ? rooms.myRoomName
                                       : voice.callState === "outgoing" ? "Llamando a " + voice.callPeerName + "…"
                                       : inCall ? voice.callPeerName : ""

    width: avatarsOnly ? Math.max(208, people.length * 44 + 24) : 248
    height: card.implicitHeight + 16
    color: "transparent"
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | (Qt.platform.os === "osx" ? Qt.Window : Qt.Tool)
    title: "LanSpeak — " + titleText

    function placeInitial() {
        if (anchorWindow && anchorWindow.screen) screen = anchorWindow.screen
        const sx = parseInt(app.uiSetting("compact.x", "-1")), sy = parseInt(app.uiSetting("compact.y", "-1"))
        if (sx >= 0 && sy >= 0) { x = sx; y = sy } else {
            x = screen.virtualX + screen.width - width - 24
            y = screen.virtualY + screen.height - height - 72
        }
    }
    function savePos() { app.setUiSetting("compact.x", String(x)); app.setUiSetting("compact.y", String(y)) }

    Rectangle {
        id: card
        x: 8; y: 8
        width: parent.width - 16
        implicitHeight: col.implicitHeight + 20
        radius: 16
        color: Theme.surface
        border.color: Theme.border

        // Arrastrar la ventana desde cualquier zona libre
        DragHandler {
            target: null
            onActiveChanged: if (active) cw.startSystemMove(); else cw.savePos()
        }

        Column {
            id: col
            x: 10; y: 10
            width: parent.width - 20
            spacing: 8

            // Cabecera: título · solo avatares · expandir
            Row {
                width: parent.width
                spacing: 4
                Icon { name: cw.inRoom ? "volume-2" : "phone"; size: 13; color: Theme.online; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    width: parent.width - 13 - 2 * 26 - 12
                    text: cw.titleText
                    color: Theme.text; font.pixelSize: 12; font.weight: Font.DemiBold
                    elide: Text.ElideRight
                    anchors.verticalCenter: parent.verticalCenter
                }
                RoundIcon {
                    size: 26; glyph: cw.avatarsOnly ? "list" : "users"
                    tip: cw.avatarsOnly ? "Mostrar nombres" : "Solo avatares"
                    onClicked: { cw.avatarsOnly = !cw.avatarsOnly; app.setUiSetting("compact.avatarsOnly", cw.avatarsOnly ? "1" : "0") }
                }
                RoundIcon { size: 26; glyph: "maximize-2"; tip: "Volver a la ventana completa"; onClicked: cw.expandRequested() }
            }

            // Participantes: lista con nombres…
            Column {
                visible: !cw.avatarsOnly
                width: parent.width
                spacing: 4
                Repeater {
                    model: cw.avatarsOnly ? [] : cw.people.slice(0, 8)
                    delegate: Row {
                        required property var modelData
                        spacing: 8
                        height: 30
                        Item {
                            width: 30; height: 30
                            Rectangle { anchors.fill: parent; radius: 15; color: "transparent"; border.width: 2
                                        border.color: Theme.online; opacity: modelData.speaking ? 1 : 0
                                        Behavior on opacity { NumberAnimation { duration: 100 } } }
                            Avatar { anchors.centerIn: parent; size: 24; name: modelData.name === "Tú" ? app.nickname : modelData.name; tint: modelData.color; peerId: modelData.me ? avatars.myId : modelData.peerId }
                        }
                        Text {
                            width: col.width - 30 - 8 - 40
                            text: modelData.name
                            color: modelData.speaking ? Theme.text : Theme.textMuted
                            font.pixelSize: 12; font.weight: modelData.speaking ? Font.DemiBold : Font.Normal
                            elide: Text.ElideRight
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Icon {
                            visible: modelData.muted || modelData.deafened
                            name: modelData.deafened ? "headphone-off" : "mic-off"; size: 13; color: Theme.busy
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }
                }
                Text {
                    visible: cw.people.length > 8
                    text: "y " + (cw.people.length - 8) + " más"
                    color: Theme.textFaint; font.pixelSize: 11
                }
            }

            // …o solo avatares
            Row {
                visible: cw.avatarsOnly
                spacing: 6
                anchors.horizontalCenter: parent.horizontalCenter
                Repeater {
                    model: cw.avatarsOnly ? cw.people : []
                    delegate: Item {
                        required property var modelData
                        width: 38; height: 38
                        Rectangle { anchors.fill: parent; radius: 19; color: "transparent"; border.width: 2.5
                                    border.color: Theme.online; opacity: modelData.speaking ? 1 : 0
                                    Behavior on opacity { NumberAnimation { duration: 100 } } }
                        Avatar { anchors.centerIn: parent; size: 31; name: modelData.name === "Tú" ? app.nickname : modelData.name; tint: modelData.color; peerId: modelData.me ? avatars.myId : modelData.peerId }
                        Rectangle {
                            visible: modelData.muted || modelData.deafened
                            anchors.right: parent.right; anchors.bottom: parent.bottom
                            width: 15; height: 15; radius: 7.5; color: Theme.busy
                            Icon { anchors.centerIn: parent; name: modelData.deafened ? "headphone-off" : "mic-off"; size: 9; color: "white" }
                        }
                        MouseArea { id: aMa; anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.NoButton }
                        ToolTip.visible: aMa.containsMouse
                        ToolTip.text: modelData.name
                    }
                }
            }

            // Controles
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 8
                RoundIcon {
                    size: 34; glyph: voice.muted ? "mic-off" : "mic"; danger: voice.muted
                    tip: voice.muted ? "Activar micrófono" : "Silenciar micrófono"
                    onClicked: voice.toggleMute()
                }
                RoundIcon {
                    size: 34; glyph: voice.deafened ? "headphone-off" : "headphones"; danger: voice.deafened
                    tip: voice.deafened ? "Volver a oír" : "Ensordecer"
                    onClicked: voice.toggleDeafen()
                }
                RoundIcon {
                    size: 34; glyph: cw.inRoom ? "log-out" : "phone-off"; danger: true
                    tip: cw.inRoom ? "Salir de la sala" : "Colgar"
                    onClicked: cw.inRoom ? rooms.leave() : voice.hangup()
                }
            }
        }
    }
}

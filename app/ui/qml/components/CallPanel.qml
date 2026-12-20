import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Panel de llamada dentro de la conversación (cuando la llamada es con este colega).
Rectangle {
    id: panel
    property bool expanded: false
    readonly property var callTiles: video.context === "call" ? video.tiles : []
    readonly property var remoteTile: callTiles.find(t => !t.me)
    readonly property var myTile: callTiles.find(t => t.me)
    readonly property var mainTile: remoteTile || myTile
    readonly property bool hasVideo: callTiles.length > 0
    onHasVideoChanged: if (!hasVideo) expanded = false
    property bool popped: false   // vídeo en una ventana aparte
    implicitHeight: col.implicitHeight + 40
    color: Theme.surface
    gradient: Gradient {
        GradientStop { position: 0; color: "#1A1633" }
        GradientStop { position: 1; color: Theme.surface }
    }

    component SpeakerAvatar: Item {
        id: sa
        property string name
        property color tint
        property bool speaking: false
        property bool mutedIcon: false
        property string label
        property string peerId
        implicitWidth: 120; implicitHeight: 120
        Rectangle {  // anillo verde al hablar
            anchors.centerIn: av
            width: av.width + 12; height: width; radius: width / 2
            color: "transparent"
            border.width: 3
            border.color: Theme.online
            opacity: sa.speaking ? 1 : 0
            scale: sa.speaking ? 1 : 0.9
            Behavior on opacity { NumberAnimation { duration: 120 } }
            Behavior on scale { NumberAnimation { duration: 120 } }
        }
        Avatar { id: av; anchors.horizontalCenter: parent.horizontalCenter; y: 6; size: 72; name: sa.name; tint: sa.tint; peerId: sa.peerId }
        Rectangle {
            visible: sa.mutedIcon
            anchors.right: av.right; anchors.bottom: av.bottom
            width: 24; height: 24; radius: 12
            color: Theme.busy
            Icon { anchors.centerIn: parent; name: "mic-off"; size: 13; color: "white" }
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: av.bottom; anchors.topMargin: 10
            text: sa.label
            color: Theme.text
            font.pixelSize: 13; font.weight: Font.Medium
        }
    }

    ColumnLayout {
        id: col
        anchors.fill: parent
        anchors.margins: 20
        spacing: 14

        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            spacing: 6
            Icon { visible: voice.callState === "active"; name: "shield-check"; size: 15; color: Theme.online }
            Text {
                text: voice.callState === "outgoing" ? "Llamando a " + voice.callPeerName + "…"
                      : voice.callState === "active" ? "En llamada · " + voice.callDuration
                      : ""
                color: voice.callState === "active" ? Theme.online : Theme.textMuted
                font.pixelSize: 13; font.weight: Font.Medium
            }
        }

        // Video: el del colega en grande y el mío en miniatura
        Item {
            id: stage
            visible: panel.hasVideo && !panel.popped
            Layout.fillWidth: true
            Layout.fillHeight: panel.expanded
            Layout.preferredHeight: panel.expanded ? -1 : Math.min(340, width * 9 / 16, (panel.parent ? panel.parent.height : 700) * 0.42)
            VideoTile {
                anchors.centerIn: parent
                height: Math.min(parent.height, parent.width * 9 / 16)
                width: height * 16 / 9
                stream: panel.mainTile ? panel.mainTile.stream : ""
                name: panel.mainTile ? panel.mainTile.name : ""
                kind: panel.mainTile ? panel.mainTile.kind : "camera"
                tint: panel.mainTile ? panel.mainTile.color : Theme.accent
                peerId: panel.mainTile ? panel.mainTile.peerId : ""
                speaking: panel.mainTile && !panel.mainTile.me ? voice.remoteSpeaking : voice.transmitting
                onClicked: panel.expanded = !panel.expanded

                VideoTile {
                    visible: panel.remoteTile !== undefined && panel.myTile !== undefined
                    compact: true
                    anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 12
                    width: Math.max(120, parent.width * 0.24); height: width * 9 / 16
                    stream: "me"; name: "Tú"
                    kind: panel.myTile ? panel.myTile.kind : "camera"
                    tint: app.avatarColor
                    peerId: avatars.myId
                    speaking: voice.transmitting
                }
            }
        }

        RowLayout {
            visible: !panel.hasVideo
            Layout.alignment: Qt.AlignHCenter
            spacing: 40
            SpeakerAvatar {
                name: app.nickname; tint: app.avatarColor; label: "Tú"; peerId: avatars.myId
                speaking: voice.transmitting && voice.callState === "active"
                mutedIcon: voice.muted || voice.deafened
            }
            SpeakerAvatar {
                name: voice.callPeerName; tint: voice.callPeerColor; label: voice.callPeerName; peerId: voice.callPeerId
                speaking: voice.remoteSpeaking
                mutedIcon: voice.peerMuted || voice.peerDeafened
                opacity: voice.callState === "active" ? 1 : 0.5
                SequentialAnimation on opacity {  // latido mientras suena
                    running: voice.callState === "outgoing"
                    loops: Animation.Infinite
                    NumberAnimation { to: 0.3; duration: 700 }
                    NumberAnimation { to: 0.8; duration: 700 }
                }
            }
        }

        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            spacing: 14
            RoundIcon {
                glyph: voice.muted ? "mic-off" : "mic"
                active: voice.muted
                tip: voice.muted ? "Activar micrófono (Ctrl+Shift+M)" : "Silenciar micrófono (Ctrl+Shift+M)"
                onClicked: voice.toggleMute()
            }
            RoundIcon {
                glyph: voice.deafened ? "headphone-off" : "headphones"
                active: voice.deafened
                tip: voice.deafened ? "Volver a oír (Ctrl+Shift+D)" : "Ensordecer: no oír ni hablar (Ctrl+Shift+D)"
                onClicked: voice.toggleDeafen()
            }
            RoundIcon {
                glyph: video.myVideo === "camera" ? "video" : "video-off"; lit: video.myVideo === "camera"
                enabled: voice.callState === "active"
                tip: video.myVideo === "camera" ? "Apagar cámara (Ctrl+Shift+V)" : "Encender cámara (Ctrl+Shift+V)"
                onClicked: video.toggleCamera()
            }
            RoundIcon {
                glyph: "monitor-up"; lit: video.myVideo === "screen"
                enabled: voice.callState === "active"
                tip: video.myVideo === "screen" ? "Dejar de compartir pantalla" : "Compartir pantalla"
                onClicked: video.toggleScreen()
            }
            RoundIcon {
                visible: panel.hasVideo
                glyph: "picture-in-picture-2"; lit: panel.popped
                tip: panel.popped ? "Traer el vídeo a esta ventana" : "Abrir el vídeo en una ventana aparte"
                onClicked: { panel.popped = !panel.popped; if (panel.popped) panel.expanded = false }
            }
            RoundIcon {
                visible: panel.hasVideo && !panel.popped
                glyph: panel.expanded ? "minimize-2" : "maximize-2"
                tip: panel.expanded ? "Reducir video" : "Ampliar video"
                onClicked: panel.expanded = !panel.expanded
            }
            RoundIcon {
                visible: voice.callState === "active"
                glyph: "shrink"
                tip: "Modo compacto: ventana pequeña siempre encima"
                onClicked: win.enterCompact(true)
            }
            RoundIcon {
                glyph: "phone-off"; danger: true; size: 52
                tip: "Colgar"
                onClicked: voice.hangup()
            }
        }

        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            visible: voice.callState === "active"
            spacing: 10
            Icon { name: "volume-1"; size: 16; color: Theme.textMuted }
            ThemedSlider {
                id: vol
                Layout.preferredWidth: 200
                from: 0; to: 200; stepSize: 5
                value: voice.peerVolume
                onMoved: voice.setPeerVolume(value)
                ToolTip.visible: pressed
                ToolTip.text: "Volumen de " + voice.callPeerName + ": " + Math.round(value) + "%"
            }
            Text { text: Math.round(vol.value) + "%"; color: Theme.textMuted; font.pixelSize: 12; Layout.preferredWidth: 36 }
        }

        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            visible: voice.callState === "active" && voice.mode === "ptt"
            spacing: 6
            Rectangle { visible: voice.transmitting; width: 8; height: 8; radius: 4; color: Theme.busy }
            Text {
                text: voice.transmitting ? "Transmitiendo"
                      : voice.globalPtt ? "Mantén pulsada «" + voice.pttKey + "» para hablar"
                      : "Mantén pulsada Ctrl para hablar"
                color: voice.transmitting ? Theme.busy : Theme.textFaint
                font.pixelSize: 12
            }
        }
    }
    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.border }

    VideoWindow {
        visible: panel.popped && panel.visible && voice.callState === "active"
        tiles: panel.callTiles
        title_: "Llamada con " + voice.callPeerName
        onClosedByUser: panel.popped = false
    }
}

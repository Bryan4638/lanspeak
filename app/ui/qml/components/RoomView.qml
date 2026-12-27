import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

// Vista de la sala en la que estoy: participantes con voz + chat de grupo.
Item {
    id: view
    signal editRequested(string roomId)

    // Reparto vídeo/chat: "stack" (apilado), "side" (lado a lado) o "video" (solo vídeo); se recuerda
    property string videoLayout: app.uiSetting("roomVideoLayout", "stack")
    function setVideoLayout(k) { videoLayout = k; app.setUiSetting("roomVideoLayout", k) }
    property bool videoPopped: false

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        // ------------------------- cabecera + participantes (una sola barra)
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 64 + participants.height + 16
            gradient: Gradient {
                GradientStop { position: 0; color: Theme.bg }
                GradientStop { position: 0.35; color: "#15132A" }
                GradientStop { position: 1; color: "#100F1C" }
            }

            Item {
                id: topRow
                width: parent.width; height: 64

                Column {
                    anchors.left: parent.left; anchors.leftMargin: 20
                    anchors.right: topButtons.left; anchors.rightMargin: 12
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2
                    Row {
                        width: parent.width
                        spacing: 8
                        Icon {
                            name: rooms.myRoomLocked ? "lock" : "volume-2"
                            size: 18; color: Theme.accent
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Text {
                            width: Math.min(implicitWidth, parent.width - 26)
                            elide: Text.ElideRight
                            text: rooms.myRoomName
                            color: Theme.text
                            font.pixelSize: 16; font.weight: Font.DemiBold
                        }
                    }
                    Row {
                        width: parent.width
                        spacing: 6
                        clip: true
                        Text {
                            text: (rooms.myRoomTopic !== "" ? rooms.myRoomTopic + "  ·  " : "")
                                  + rooms.myRoomMembers.length + (rooms.myRoomMembers.length === 1 ? " persona" : " personas") + "  ·"
                            color: Theme.textMuted; font.pixelSize: 12
                        }
                        Icon { name: "shield-check"; size: 13; color: Theme.online; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: "cifrado"; color: Theme.textMuted; font.pixelSize: 12 }
                        Text { visible: rooms.voiceMode === "supernode" || rooms.voiceMode === "relay"; text: "·"; color: Theme.textMuted; font.pixelSize: 12 }
                        Icon {
                            visible: rooms.voiceMode === "supernode" || rooms.voiceMode === "relay"
                            name: "radio-tower"; size: 13; color: Theme.accent
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Text {
                            visible: rooms.voiceMode === "supernode" || rooms.voiceMode === "relay"
                            text: rooms.voiceMode === "supernode" ? "tu equipo mezcla la voz de la sala" : "voz mezclada por " + rooms.supernodeName
                            color: Theme.textMuted; font.pixelSize: 12
                        }
                    }
                }

                Row {
                    id: topButtons
                    anchors.right: parent.right; anchors.rightMargin: 16
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 8
                    RoundIcon {
                        size: 40
                        glyph: video.myVideo === "camera" ? "video" : "video-off"; lit: video.myVideo === "camera"
                        enabled: video.myVideo !== "" || video.slotsFree > 0
                        tip: video.myVideo === "camera" ? "Apagar cámara (Ctrl+Shift+V)"
                             : video.slotsFree > 0 ? "Encender cámara · quedan " + video.slotsFree + " de " + video.maxVideos + " huecos de video"
                             : "La sala ya tiene " + video.maxVideos + " videos activos"
                        onClicked: video.toggleCamera()
                    }
                    RoundIcon {
                        size: 40
                        glyph: "monitor-up"; lit: video.myVideo === "screen"
                        enabled: video.myVideo !== "" || video.slotsFree > 0
                        tip: video.myVideo === "screen" ? "Dejar de compartir pantalla"
                             : video.slotsFree > 0 ? "Compartir pantalla con la sala" : "La sala ya tiene " + video.maxVideos + " videos activos"
                        onClicked: video.toggleScreen()
                    }
                    RoundIcon {
                        size: 40
                        glyph: voice.muted ? "mic-off" : "mic"; active: voice.muted
                        tip: voice.muted ? "Activar micrófono (Ctrl+Shift+M)" : "Silenciar (Ctrl+Shift+M)"
                        onClicked: voice.toggleMute()
                    }
                    RoundIcon {
                        size: 40
                        glyph: voice.deafened ? "headphone-off" : "headphones"; active: voice.deafened
                        tip: "Ensordecer (Ctrl+Shift+D)"
                        onClicked: voice.toggleDeafen()
                    }
                    Rectangle { width: 1; height: 26; color: Theme.border; anchors.verticalCenter: parent.verticalCenter }
                    IconButton {
                        visible: rooms.myRole === "owner" || rooms.myRole === "admin"
                        icon_: "pencil"; text: ""; implicitWidth: 40; tip: "Editar sala"
                        onClicked: view.editRequested(rooms.myRoomId)
                    }
                    IconButton {
                        icon_: "trash-2"; text: ""; implicitWidth: 40
                        enabled: list.count > 0
                        tip: enabled ? "Vaciar chat: borra los mensajes de la sala solo en este equipo" : "No hay mensajes que borrar"
                        onClicked: confirmClear.askRoom(rooms.myRoomId, rooms.myRoomName)
                    }
                    IconButton { icon_: "shrink"; text: ""; implicitWidth: 40; tip: "Modo compacto: ventana pequeña siempre encima"
                                 onClicked: win.enterCompact(true) }
                    IconButton { icon_: "log-out"; text: "Salir"; onClicked: rooms.leave() }
                }
            }

            // Participantes
            Flow {
                id: participants
                anchors.left: parent.left; anchors.leftMargin: 16
                anchors.right: parent.right; anchors.rightMargin: 16
                anchors.top: topRow.bottom
                spacing: 10

                Repeater {
                    model: rooms.myRoomMembers
                    Item {
                        id: p
                        required property var modelData
                        // ¿habla? yo: transmitiendo; otros: llegan paquetes de su voz
                        property bool speaking: modelData.me ? voice.transmitting : rooms.speakingPeers.indexOf(modelData.peerId) >= 0
                        width: 72; height: 78
                        Rectangle {
                            anchors.horizontalCenter: parent.horizontalCenter
                            y: 0
                            width: 56; height: 56; radius: 28
                            color: "transparent"
                            border.width: 3; border.color: Theme.online
                            opacity: p.speaking ? 1 : 0
                            Behavior on opacity { NumberAnimation { duration: 100 } }
                        }
                        Avatar {
                            anchors.horizontalCenter: parent.horizontalCenter
                            y: 4; size: 48
                            name: p.modelData.name; tint: p.modelData.color; peerId: p.modelData.peerId
                        }
                        Rectangle {
                            visible: p.modelData.muted || p.modelData.deafened
                            x: 44; y: 36; width: 20; height: 20; radius: 10
                            color: Theme.busy
                            Icon { anchors.centerIn: parent; name: p.modelData.deafened ? "headphone-off" : "mic-off"; size: 12; color: "white" }
                        }
                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            y: 60
                            width: 72
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                            text: p.modelData.me ? "Tú" : p.modelData.name
                            color: Theme.text; font.pixelSize: 12
                        }
                    }
                }
            }
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.border }
        }

        // ------------------------------------------- vídeo + chat (reparto ajustable)
        SplitView {
            id: split
            Layout.fillWidth: true
            Layout.fillHeight: true
            orientation: view.videoLayout === "side" ? Qt.Horizontal : Qt.Vertical
            handle: Rectangle {
                implicitWidth: 6; implicitHeight: 6
                color: SplitHandle.pressed ? Theme.accent : SplitHandle.hovered ? Theme.border : "transparent"
                Rectangle {  // asa visible
                    anchors.centerIn: parent
                    width: split.orientation === Qt.Vertical ? 36 : 2
                    height: split.orientation === Qt.Vertical ? 2 : 36
                    radius: 1; color: Theme.textFaint; opacity: 0.6
                }
            }

            // ---- vídeo
            Rectangle {
                id: videoArea
                readonly property var roomTiles: video.context === "room" ? video.tiles : []
                visible: roomTiles.length > 0 && !view.videoPopped
                color: "#0B0C10"
                SplitView.minimumHeight: 160
                SplitView.minimumWidth: 260
                SplitView.preferredHeight: Math.max(220, view.height * (grid.focused !== "" ? 0.62 : 0.48))
                SplitView.preferredWidth: split.width * 0.62
                SplitView.fillHeight: view.videoLayout === "video"
                SplitView.fillWidth: view.videoLayout === "video"
                VideoGrid {
                    id: grid
                    anchors.fill: parent
                    anchors.margins: 12
                    tiles: videoArea.roomTiles
                }
                // Reparto del espacio y ventana aparte
                Row {
                    anchors.top: parent.top; anchors.right: parent.right; anchors.margins: 10
                    spacing: 6
                    Rectangle {
                        width: layoutRow.implicitWidth + 6; height: 32; radius: 16
                        color: "#CC1A1C24"; border.color: Theme.border
                        Row {
                            id: layoutRow
                            anchors.centerIn: parent
                            spacing: 2
                            Repeater {
                                model: [{ key: "stack", glyph: "rows-2", tip: "Vídeo arriba y chat abajo" },
                                        { key: "side", glyph: "columns-2", tip: "Vídeo y chat lado a lado" },
                                        { key: "video", glyph: "maximize-2", tip: "Solo el vídeo (oculta el chat)" }]
                                delegate: Rectangle {
                                    required property var modelData
                                    width: 28; height: 28; radius: 14
                                    color: view.videoLayout === modelData.key ? Theme.accentSoft : lMa.containsMouse ? Theme.surfaceHover : "transparent"
                                    Icon { anchors.centerIn: parent; name: modelData.glyph; size: 15
                                           color: view.videoLayout === modelData.key ? Theme.accent : Theme.textMuted }
                                    MouseArea { id: lMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                                onClicked: view.setVideoLayout(modelData.key) }
                                    ToolTip.visible: lMa.containsMouse
                                    ToolTip.text: modelData.tip
                                }
                            }
                        }
                    }
                    RoundIcon {
                        size: 32; glyph: "picture-in-picture-2"
                        tip: "Abrir el vídeo en una ventana aparte"
                        onClicked: view.videoPopped = true
                    }
                }
            }

            // ---- chat
            ColumnLayout {
                id: chatCol
                visible: view.videoLayout !== "video" || !videoArea.visible
                spacing: 0
                SplitView.minimumHeight: 140
                SplitView.minimumWidth: 280
                SplitView.fillHeight: view.videoLayout !== "video" || !videoArea.visible
                SplitView.fillWidth: view.videoLayout !== "video" || !videoArea.visible

                // --------------------------------------------------------------- chat
                ListView {
                    id: list
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    model: roomMessagesModel
                    boundsBehavior: Flickable.StopAtBounds
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                    header: Item { height: 8 }
                    footer: Item { height: 12 }
                    property string flashMid: ""
                    function jumpTo(mid) {
                        const i = roomMessagesModel.indexOfMid(mid)
                        if (i < 0) return
                        positionViewAtIndex(i, ListView.Center)
                        flashMid = ""; flashMid = mid
                    }
                    delegate: RoomBubble {
                        id: bub
                        width: list.width
                        onReplyRequested: input.startReply(mid, outgoing ? "Tú" : senderName, (isFile ? "📎 " : "") + text)
                        onReacted: (e) => rooms.react(mid, e)
                        onReactPickerRequested: (anchor) => reactPopup.openFor(mid, anchor)
                        onQuoteClicked: (m) => list.jumpTo(m)
                        onMenuRequested: {
                            msgMenu.mid = mid; msgMenu.text = text; msgMenu.isFile = isFile
                            msgMenu.author = outgoing ? "Tú" : senderName; msgMenu.anchor = bub; msgMenu.outgoing = outgoing
                            msgMenu.popup()
                        }
                    }
                    onCountChanged: Qt.callLater(positionViewAtEnd)
                    Connections {
                        target: roomMessagesModel
                        function onModelReset() { Qt.callLater(list.positionViewAtEnd) }
                    }
                    Text {
                        anchors.centerIn: parent
                        visible: list.count === 0
                        text: "Chat de «" + rooms.myRoomName + "». Solo lo ven quienes están en la sala."
                        color: Theme.textFaint; font.pixelSize: 12
                    }
                }

                MessageInput {
                    id: input
                    Layout.fillWidth: true
                    Layout.preferredHeight: implicitHeight
                    placeholder: "Mensaje para la sala…"
                    attachTip: "Compartir archivo con la sala (o arrástralo aquí)"
                    onSubmitted: (text, replyMid) => rooms.sendMessage(text, replyMid)
                    onAttachRequested: roomPicker.open()
                    onFilesPasted: (urls) => { for (const u of urls) files.shareInRoom(u) }
                    onVoiceRecorded: (url) => files.shareVoiceInRoom(url)
                }
            }
        }

        // Aviso: el vídeo está en otra ventana
        Rectangle {
            visible: view.videoPopped && videoArea.roomTiles.length > 0
            Layout.fillWidth: true
            Layout.preferredHeight: 38
            color: Theme.surfaceAlt
            Row {
                anchors.centerIn: parent
                spacing: 10
                Icon { name: "picture-in-picture-2"; size: 15; color: Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                Text { text: "El vídeo está en una ventana aparte"; color: Theme.textMuted; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    text: "Traerlo aquí"; color: Theme.accent; font.pixelSize: 12; font.weight: Font.DemiBold
                    anchors.verticalCenter: parent.verticalCenter
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: view.videoPopped = false }
                }
            }
        }
    }

    FileDialog {
        id: roomPicker
        title: "Compartir con «" + rooms.myRoomName + "»"
        fileMode: FileDialog.OpenFiles
        onAccepted: { for (const u of selectedFiles) files.shareInRoom(u.toString()) }
    }
    DropOverlay {
        anchors.fill: parent
        hint: "Suelta para compartir con la sala"
        onFilesDropped: (urls) => { for (const u of urls) files.shareInRoom(u.toString()) }
    }
    onVisibleChanged: if (visible) input.forceActiveFocus()

    // Reacción rápida y menú contextual de los mensajes (compartidos por todas las burbujas)
    ReactionPopup {
        id: reactPopup
        onPicked: (mid, e) => rooms.react(mid, e)
    }
    Menu {
        id: msgMenu
        property string mid: ""
        property string text: ""
        property string author: ""
        property bool isFile: false
        property bool outgoing: false
        property Item anchor: null
        background: Rectangle { implicitWidth: 190; color: Theme.surfaceAlt; radius: Theme.radius; border.color: Theme.border }
        component MItem: MenuItem {
            id: mItem
            property string glyph: ""
            contentItem: Row {
                spacing: 10; leftPadding: 2
                Icon { name: mItem.glyph; size: 14; color: Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                Text { text: mItem.text; color: Theme.text; font.pixelSize: 13 }
            }
            background: Rectangle { color: mItem.highlighted ? Theme.surfaceHover : "transparent"; radius: 6 }
        }
        MItem { text: "Responder"; glyph: "reply"
                 onTriggered: input.startReply(msgMenu.mid, msgMenu.author, (msgMenu.isFile ? "📎 " : "") + msgMenu.text) }
        MItem { text: "Reaccionar…"; glyph: "smile-plus"
                 onTriggered: if (msgMenu.anchor) reactPopup.openFor(msgMenu.mid, msgMenu.anchor) }
        MItem { text: "Copiar texto"; glyph: "copy"; visible: !msgMenu.isFile; height: visible ? implicitHeight : 0
                 onTriggered: app.copyText(msgMenu.text) }
        MItem { text: "Info"; glyph: "info"; visible: msgMenu.outgoing; height: visible ? implicitHeight : 0
                 onTriggered: msgInfoPopup.openFor(msgMenu.mid, true) }
    }
    MessageInfoPopup { id: msgInfoPopup; objectName: "msgInfoPopup" }

    VideoWindow {
        visible: view.videoPopped && video.context === "room"
        tiles: video.context === "room" ? video.tiles : []
        title_: rooms.myRoomName
        onClosedByUser: view.videoPopped = false
    }
    Connections {  // al salir de la sala, recoger la ventana
        target: rooms
        function onRoomChanged() { if (rooms.myRoomId === "") view.videoPopped = false }
    }
}

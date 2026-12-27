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
    readonly property bool canEdit: rooms.myRole === "owner" || rooms.myRole === "admin"

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        // ------------- cabecera: sala · participantes · controles (una barra fina)
        Rectangle {
            id: header
            Layout.fillWidth: true
            Layout.preferredHeight: 64
            color: Theme.bg
            // ventana estrecha: no caben los avatares y «Salir» se queda en su icono
            readonly property bool tight: width < 540

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 20; anchors.rightMargin: 16
                spacing: 14

                // ---- sala
                Column {
                    Layout.alignment: Qt.AlignVCenter
                    Layout.preferredWidth: Math.max(titleRow.implicitWidth, metaRow.implicitWidth)
                    Layout.minimumWidth: 110
                    Layout.maximumWidth: 260
                    spacing: 2
                    clip: true
                    Row {
                        id: titleRow
                        spacing: 8
                        Icon {
                            name: rooms.myRoomLocked ? "lock" : "volume-2"
                            size: 17; color: Theme.accent
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Text {
                            width: Math.min(implicitWidth, 260 - 25)
                            elide: Text.ElideRight
                            text: rooms.myRoomName
                            color: Theme.text
                            font.pixelSize: 16; font.weight: Font.DemiBold
                        }
                    }
                    Row {
                        id: metaRow
                        spacing: 5
                        Text {
                            width: Math.min(implicitWidth, 150)
                            elide: Text.ElideRight
                            text: (rooms.myRoomTopic !== "" ? rooms.myRoomTopic : rooms.myRoomMembers.length + (rooms.myRoomMembers.length === 1 ? " persona" : " personas")) + "  ·"
                            color: Theme.textMuted; font.pixelSize: 12
                        }
                        Icon { name: "shield-check"; size: 13; color: Theme.online; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: "cifrado"; color: Theme.textMuted; font.pixelSize: 12 }
                        Icon {
                            id: mixIcon
                            readonly property bool on: rooms.voiceMode === "supernode" || rooms.voiceMode === "relay"
                            visible: on
                            name: "radio-tower"; size: 13; color: Theme.accent
                            anchors.verticalCenter: parent.verticalCenter
                            HoverHandler { id: mixHover }
                            ToolTip.visible: mixHover.hovered
                            ToolTip.text: rooms.voiceMode === "supernode" ? "Tu equipo mezcla la voz de la sala" : "Voz mezclada por " + rooms.supernodeName
                        }
                    }
                }

                Rectangle { visible: strip.fits > 0; Layout.alignment: Qt.AlignVCenter; width: 1; height: 28; color: Theme.border }

                // ---- participantes: avatares en línea (el nombre sale al pasar el ratón)
                Item {
                    id: strip
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    readonly property int cell: 40
                    readonly property var members: rooms.myRoomMembers
                    // los que caben; si no caben todos, el último hueco es para «+N»
                    readonly property int fits: Math.max(0, Math.floor(width / cell))
                    readonly property int shown: members.length <= fits ? members.length : Math.max(0, fits - 1)
                    readonly property int hidden: members.length - shown
                    function hiddenNames() {
                        const out = []
                        for (let i = shown; i < members.length; i++) out.push(members[i].me ? "Tú" : members[i].name)
                        return out.join(", ")
                    }

                    Row {
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 0
                        Repeater {
                            model: strip.shown
                            Item {
                                id: p
                                required property int index
                                readonly property var who: strip.members[index] || ({})
                                // ¿habla? yo: transmitiendo; otros: llegan paquetes de su voz
                                readonly property bool speaking: who.me ? voice.transmitting : rooms.speakingPeers.indexOf(who.peerId) >= 0
                                width: strip.cell; height: strip.cell
                                Rectangle {   // anillo: está hablando
                                    anchors.centerIn: parent
                                    width: 38; height: 38; radius: 19
                                    color: "transparent"
                                    border.width: 2; border.color: Theme.online
                                    opacity: p.speaking ? 1 : 0
                                    Behavior on opacity { NumberAnimation { duration: 100 } }
                                }
                                Avatar {
                                    anchors.centerIn: parent
                                    size: 30
                                    name: p.who.name || ""; tint: p.who.color || Theme.accent; peerId: p.who.peerId || ""
                                }
                                Rectangle {   // silenciado / ensordecido
                                    visible: !!(p.who.muted || p.who.deafened)
                                    x: 23; y: 23; width: 15; height: 15; radius: 8
                                    color: Theme.busy; border.width: 2; border.color: Theme.bg
                                    Icon { anchors.centerIn: parent; name: p.who.deafened ? "headphone-off" : "mic-off"; size: 8; color: "white" }
                                }
                                HoverHandler { id: pHover }
                                ToolTip.visible: pHover.hovered
                                ToolTip.delay: 250
                                ToolTip.text: (p.who.me ? "Tú" : (p.who.name || ""))
                                              + (p.who.deafened ? " · ensordecido" : p.who.muted ? " · silenciado" : p.speaking ? " · hablando" : "")
                            }
                        }
                        Item {   // «+N»: los que no caben
                            visible: strip.hidden > 0 && strip.fits > 0
                            width: strip.cell; height: strip.cell
                            Rectangle {
                                anchors.centerIn: parent
                                width: 30; height: 30; radius: 15
                                color: Theme.surfaceAlt; border.color: Theme.border
                                Text { anchors.centerIn: parent; text: "+" + strip.hidden; color: Theme.textMuted; font.pixelSize: 11; font.weight: Font.DemiBold }
                            }
                            HoverHandler { id: moreHover }
                            ToolTip.visible: moreHover.hovered
                            ToolTip.text: strip.hiddenNames()
                        }
                    }
                }

                // ---- controles
                Row {
                    Layout.alignment: Qt.AlignVCenter
                    spacing: 6
                    RoundIcon {
                        size: 36
                        glyph: video.myVideo === "camera" ? "video" : "video-off"; lit: video.myVideo === "camera"
                        enabled: video.myVideo !== "" || video.slotsFree > 0
                        tip: video.myVideo === "camera" ? "Apagar cámara (Ctrl+Shift+V)"
                             : video.slotsFree > 0 ? "Encender cámara · quedan " + video.slotsFree + " de " + video.maxVideos + " huecos de video"
                             : "La sala ya tiene " + video.maxVideos + " videos activos"
                        onClicked: video.toggleCamera()
                    }
                    RoundIcon {
                        size: 36
                        glyph: "monitor-up"; lit: video.myVideo === "screen"
                        enabled: video.myVideo !== "" || video.slotsFree > 0
                        tip: video.myVideo === "screen" ? "Dejar de compartir pantalla"
                             : video.slotsFree > 0 ? "Compartir pantalla con la sala" : "La sala ya tiene " + video.maxVideos + " videos activos"
                        onClicked: video.toggleScreen()
                    }
                    RoundIcon {
                        size: 36
                        glyph: voice.muted ? "mic-off" : "mic"; active: voice.muted
                        tip: voice.muted ? "Activar micrófono (Ctrl+Shift+M)" : "Silenciar (Ctrl+Shift+M)"
                        onClicked: voice.toggleMute()
                    }
                    RoundIcon {
                        size: 36
                        glyph: voice.deafened ? "headphone-off" : "headphones"; active: voice.deafened
                        tip: "Ensordecer (Ctrl+Shift+D)"
                        onClicked: voice.toggleDeafen()
                    }
                    Item { width: 4; height: 1 }
                    RoundIcon {
                        id: moreBtn
                        objectName: "roomMore"
                        size: 36
                        glyph: "ellipsis"
                        tip: "Más: modo compacto, vaciar chat" + (view.canEdit ? ", editar sala" : "")
                        onClicked: roomActions.popup(moreBtn, moreBtn.width - 210, moreBtn.height + 6)
                    }
                    IconButton { icon_: "log-out"; text: header.tight ? "" : "Salir"; implicitHeight: 36; tip: "Salir de la sala"; onClicked: rooms.leave() }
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
                    // Las alturas de los mensajes se estiman: a la primera se queda corto y a la
                    // segunda llega al último mensaje entero.
                    function toEnd() { positionViewAtEnd(); Qt.callLater(positionViewAtEnd) }
                    onCountChanged: Qt.callLater(toEnd)
                    Connections {
                        target: roomMessagesModel
                        function onModelReset() { Qt.callLater(list.toEnd) }
                    }
                    JumpToEnd {
                        objectName: "jumpToEnd"
                        view: list
                        anchors.right: parent.right; anchors.rightMargin: 18
                        anchors.bottom: parent.bottom; anchors.bottomMargin: 14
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
    // Acciones poco frecuentes de la sala (botón «⋯» de la cabecera)
    Menu {
        id: roomActions
        objectName: "roomActions"
        background: Rectangle { implicitWidth: 210; color: Theme.surfaceAlt; radius: Theme.radius; border.color: Theme.border }
        MItem { text: "Modo compacto"; glyph: "shrink"; onTriggered: win.enterCompact(true) }
        MItem { text: "Editar sala…"; glyph: "pencil"; visible: view.canEdit; height: visible ? implicitHeight : 0
                onTriggered: view.editRequested(rooms.myRoomId) }
        MItem { text: "Vaciar chat…"; glyph: "trash-2"; enabled: list.count > 0; opacity: enabled ? 1 : 0.45
                onTriggered: confirmClear.askRoom(rooms.myRoomId, rooms.myRoomName) }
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

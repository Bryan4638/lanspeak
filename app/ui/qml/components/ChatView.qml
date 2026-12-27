import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

// Conversación 1:1 con el peer abierto (app.current*).
Item {
    id: chat

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        // ---------------------------------------------------------- cabecera
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 64
            color: Theme.bg

            Avatar {
                id: hAvatar
                x: 20
                anchors.verticalCenter: parent.verticalCenter
                size: 38
                name: app.currentName
                tint: app.currentColor
                peerId: app.currentId
                status: app.currentStatus
                opacity: app.currentConnected ? 1 : 0.5
            }
            Column {
                anchors.left: hAvatar.right; anchors.leftMargin: 12
                anchors.verticalCenter: parent.verticalCenter
                spacing: 2
                Text {
                    text: app.currentName
                    color: Theme.text
                    font.pixelSize: 16; font.weight: Font.DemiBold
                }
                Row {
                    visible: !app.peerTyping && app.currentConnected
                    spacing: 6
                    Text { text: Theme.statusLabel(app.currentStatus) + "  ·"; color: Theme.textMuted; font.pixelSize: 12 }
                    Icon { name: "shield-check"; size: 13; color: Theme.online; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: "cifrado de extremo a extremo"; color: Theme.textMuted; font.pixelSize: 12 }
                    Text { visible: chatLat.visible; text: "  ·"; color: Theme.textMuted; font.pixelSize: 12 }
                    Icon { id: chatLat; visible: Theme.latencyLevel(app.currentLatency) > 0
                           name: "triangle-alert"
                           size: 13; color: Theme.latencyColor(app.currentLatency); anchors.verticalCenter: parent.verticalCenter }
                    Text { visible: chatLat.visible; text: app.currentLatency + " ms"; color: Theme.latencyColor(app.currentLatency); font.pixelSize: 12 }
                    Text { visible: chatMuted.on; text: "  ·"; color: Theme.textMuted; font.pixelSize: 12 }
                    Icon { id: chatMuted; visible: on; name: "bell-off"; size: 13; color: Theme.textMuted; anchors.verticalCenter: parent.verticalCenter
                           readonly property bool on: (sounds.mutedRevision, sounds.isMuted(app.currentId)) }
                    Text { visible: chatMuted.on; text: "silenciado"; color: Theme.textMuted; font.pixelSize: 12 }
                }
                Text {
                    visible: app.peerTyping || !app.currentConnected
                    text: app.peerTyping ? "escribiendo…"
                          : app.currentStatus === "offline"
                            ? (app.currentLastSeen !== "" ? "Desconectado · " + app.currentLastSeen : "Desconectado") + " — los mensajes se enviarán al volver"
                          : "Conectando…"
                    color: app.peerTyping ? Theme.accent : Theme.textMuted
                    font.pixelSize: 12
                    font.italic: app.peerTyping
                }
            }
            Row {
                anchors.right: parent.right; anchors.rightMargin: 16
                anchors.verticalCenter: parent.verticalCenter
                spacing: 8
                IconButton {
                    icon_: "phone"; text: ""; implicitWidth: 40
                    enabled: app.currentConnected && voice.callState === "" && rooms.myRoomId === ""
                    tip: voice.callState !== "" ? "Ya estás en una llamada"
                         : rooms.myRoomId !== "" ? "Sal de la sala para llamar en privado"
                         : app.currentConnected ? "Llamada de voz" : "El colega no está conectado"
                    onClicked: voice.call(app.currentId)
                }
                IconButton {
                    icon_: "bell-ring"; text: ""; implicitWidth: 40
                    enabled: app.currentConnected
                    tip: app.currentConnected ? "Dar un toque: le sale en el centro de la pantalla con un sonido" : "El colega no está conectado"
                    onClicked: pokeDialog.ask(app.currentId, app.currentName)
                }
                IconButton { icon_: "info"; text: ""; implicitWidth: 40; tip: "Información del colega"; onClicked: infoPopup.open() }
                IconButton {
                    icon_: "trash-2"; text: ""; implicitWidth: 40
                    enabled: list.count > 0
                    tip: enabled ? "Vaciar chat: borra los mensajes solo en este equipo" : "No hay mensajes que borrar"
                    onClicked: confirmClear.askPeer(app.currentId, app.currentName)
                }
            }
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.border }
        }

        // ----------------------------------------------- llamada en curso
        CallPanel {
            id: callPanel
            Layout.fillWidth: true
            Layout.fillHeight: expanded && visible
            visible: voice.callPeerId === app.currentId && (voice.callState === "active" || voice.callState === "outgoing")
        }

        // --------------------------------------------------------- mensajes
        ListView {
            id: list
            visible: !(callPanel.visible && callPanel.expanded)
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            model: messagesModel
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            header: Item { height: 8 }
            footer: Item { height: 12 }

            property string flashMid: ""
            function jumpTo(mid) {
                const i = messagesModel.indexOfMid(mid)
                if (i < 0) return
                positionViewAtIndex(i, ListView.Center)
                flashMid = ""; flashMid = mid
            }
            delegate: MessageBubble {
                id: bub
                width: list.width
                onReplyRequested: input.startReply(mid, outgoing ? "Tú" : app.currentName, (isFile ? "📎 " : "") + text)
                onReacted: (e) => app.react(mid, e)
                onReactPickerRequested: (anchor) => reactPopup.openFor(mid, anchor)
                onQuoteClicked: (m) => list.jumpTo(m)
                onMenuRequested: {
                    msgMenu.mid = mid; msgMenu.text = text; msgMenu.isFile = isFile
                    msgMenu.author = outgoing ? "Tú" : app.currentName; msgMenu.anchor = bub; msgMenu.outgoing = outgoing
                    msgMenu.popup()
                }
            }

            // Mantener pegado al final cuando llegan mensajes
            // Las alturas de los mensajes se estiman: a la primera se queda corto y a la
            // segunda llega al último mensaje entero.
            function toEnd() { positionViewAtEnd(); Qt.callLater(positionViewAtEnd) }
            onCountChanged: Qt.callLater(toEnd)
            Connections {
                target: messagesModel
                function onModelReset() { Qt.callLater(list.toEnd) }
            }
            JumpToEnd {
                objectName: "jumpToEnd"
                view: list
                anchors.right: parent.right; anchors.rightMargin: 18
                anchors.bottom: parent.bottom; anchors.bottomMargin: 14
            }

            Column {
                anchors.centerIn: parent
                visible: list.count === 0
                spacing: 10
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: 72; height: 72; radius: 36
                    color: Theme.accentSoft
                    Icon { anchors.centerIn: parent; name: "hand"; size: 34; color: Theme.accent }
                }
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: "Saluda a " + app.currentName
                    color: Theme.text
                    font.pixelSize: 16; font.weight: Font.DemiBold
                }
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: "Los mensajes van cifrados directamente entre vuestros equipos."
                    color: Theme.textMuted
                    font.pixelSize: 12
                }
            }
        }

        // ------------------------------------------------------ composición
        MessageInput {
            id: input
            Layout.fillWidth: true
            Layout.preferredHeight: implicitHeight
            attachEnabled: app.currentConnected
            attachTip: app.currentConnected ? "Enviar archivo (o arrástralo aquí)" : "El colega no está conectado"
            onSubmitted: (text, replyMid) => app.sendMessage(text, replyMid)
            onAttachRequested: filePicker.open()
            onFilesPasted: (urls) => { for (const u of urls) files.sendToPeer(app.currentId, u) }
            onVoiceRecorded: (url) => files.sendVoice(app.currentId, url)
            onTyping: app.userTyping()
        }
    }

    FileDialog {
        id: filePicker
        title: "Enviar archivo a " + app.currentName
        fileMode: FileDialog.OpenFiles
        onAccepted: { for (const u of selectedFiles) files.sendToPeer(app.currentId, u.toString()) }
    }
    DropOverlay {
        anchors.fill: parent
        enabled: app.currentConnected
        hint: "Suelta para enviar a " + app.currentName
        onFilesDropped: (urls) => { for (const u of urls) files.sendToPeer(app.currentId, u.toString()) }
    }

    // Al cambiar de conversación, foco en el campo de texto. `currentChanged` también
    // salta cuando cambian datos del colega (p. ej. la latencia cada pocos segundos):
    // solo se mueve el foco si de verdad cambió la conversación y no hay un diálogo abierto.
    property string focusedPeer: ""
    Connections {
        target: app
        function onCurrentChanged() {
            if (app.currentId === chat.focusedPeer) return
            chat.focusedPeer = app.currentId
            if (!Overlay.overlay || Overlay.overlay.children.every(c => !c.visible)) input.forceActiveFocus()
        }
    }

    // ------------------------------------------------------ info del colega
    Popup {
        id: infoPopup
        anchors.centerIn: parent
        width: 380
        modal: true
        padding: 24
        background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
        Overlay.modal: Rectangle { color: "#99000000" }

        contentItem: ColumnLayout {
            spacing: 12
            Avatar {
                Layout.alignment: Qt.AlignHCenter
                size: 72
                name: app.currentName
                tint: app.currentColor
                peerId: app.currentId
                status: app.currentStatus
            }
            Text {
                Layout.alignment: Qt.AlignHCenter
                text: app.currentName
                color: Theme.text
                font.pixelSize: 20; font.weight: Font.Bold
            }
            GridLayout {
                Layout.fillWidth: true
                Layout.topMargin: 8
                columns: 2
                rowSpacing: 10
                Text { text: "Huella"; color: Theme.textMuted; font.pixelSize: 13 }
                Text {
                    Layout.fillWidth: true; horizontalAlignment: Text.AlignRight
                    text: app.currentFingerprint; color: Theme.text; font.pixelSize: 13
                    font.family: Theme.mono
                }
                Text { text: "Dirección"; color: Theme.textMuted; font.pixelSize: 13 }
                Text { Layout.fillWidth: true; horizontalAlignment: Text.AlignRight; text: app.currentAddress; color: Theme.text; font.pixelSize: 13 }
                Text { text: "Latencia"; color: Theme.textMuted; font.pixelSize: 13 }
                Text {
                    Layout.fillWidth: true; horizontalAlignment: Text.AlignRight
                    text: app.currentLatency >= 0 ? app.currentLatency + " ms" : "—"
                    color: Theme.text; font.pixelSize: 13
                }
            }
            Text {
                Layout.fillWidth: true
                Layout.topMargin: 6
                wrapMode: Text.WordWrap
                text: "Compara esta huella con la que ve tu colega en su pantalla para confirmar que hablas con quien crees."
                color: Theme.textFaint
                font.pixelSize: 11
            }
        }
    }

    // Reacción rápida y menú contextual de los mensajes (compartidos por todas las burbujas)
    ReactionPopup {
        id: reactPopup
        onPicked: (mid, e) => app.react(mid, e)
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
                 onTriggered: msgInfoPopup.openFor(msgMenu.mid, false) }
    }
    MessageInfoPopup { id: msgInfoPopup; objectName: "msgInfoPopup" }
}

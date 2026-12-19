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
                    Text { visible: chatMuted.on; text: "  ·"; color: Theme.textMuted; font.pixelSize: 12 }
                    Icon { id: chatMuted; visible: on; name: "bell-off"; size: 13; color: Theme.textMuted; anchors.verticalCenter: parent.verticalCenter
                           readonly property bool on: (sounds.mutedRevision, sounds.isMuted(app.currentId)) }
                    Text { visible: chatMuted.on; text: "silenciado"; color: Theme.textMuted; font.pixelSize: 12 }
                }
                Text {
                    visible: app.peerTyping || !app.currentConnected
                    text: app.peerTyping ? "escribiendo…"
                          : app.currentStatus === "offline" ? "Desconectado — los mensajes se enviarán al volver"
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
                IconButton {
                    icon_: "paperclip"; text: ""; implicitWidth: 40
                    enabled: app.currentConnected
                    tip: app.currentConnected ? "Enviar archivo (o arrástralo aquí)" : "El colega no está conectado"
                    onClicked: filePicker.open()
                }
                IconButton { icon_: "info"; text: ""; implicitWidth: 40; tip: "Información del colega"; onClicked: infoPopup.open() }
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

            delegate: MessageBubble { width: list.width }

            // Mantener pegado al final cuando llegan mensajes
            onCountChanged: Qt.callLater(positionViewAtEnd)
            Connections {
                target: messagesModel
                function onModelReset() { Qt.callLater(list.positionViewAtEnd) }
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
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(160, input.implicitHeight + 32)
            color: Theme.bg

            Rectangle {
                anchors.fill: parent
                anchors.margins: 12
                anchors.topMargin: 4
                radius: 22
                color: Theme.surface
                border.color: input.activeFocus ? Theme.accent : Theme.border
                Behavior on border.color { ColorAnimation { duration: 150 } }

                ScrollView {
                    id: scroller
                    anchors.left: parent.left; anchors.leftMargin: 6
                    anchors.right: sendBtn.left; anchors.rightMargin: 4
                    anchors.top: parent.top; anchors.bottom: parent.bottom

                    TextArea {
                        id: input
                        placeholderText: "Escribe un mensaje…"
                        placeholderTextColor: Theme.textFaint
                        color: Theme.text
                        font.pixelSize: 14
                        wrapMode: TextArea.Wrap
                        background: null
                        topPadding: 10; bottomPadding: 10
                        selectByMouse: true

                        function submit() {
                            if (text.trim().length === 0) return
                            app.sendMessage(text)
                            text = ""
                        }
                        // Enter envía; Shift+Enter hace salto de línea
                        Keys.onReturnPressed: (event) => {
                            if (event.modifiers & Qt.ShiftModifier) event.accepted = false
                            else submit()
                        }
                        Keys.onEnterPressed: (event) => submit()
                        onTextChanged: if (text.length > 0) app.userTyping()
                    }
                }

                RoundButton {
                    id: sendBtn
                    anchors.right: parent.right; anchors.rightMargin: 6
                    anchors.verticalCenter: parent.verticalCenter
                    width: 34; height: 34
                    enabled: input.text.trim().length > 0
                    onClicked: input.submit()
                    background: Rectangle {
                        radius: 17
                        color: sendBtn.enabled ? (sendBtn.pressed ? Qt.darker(Theme.accent, 1.2) : Theme.accent) : Theme.surfaceAlt
                        Behavior on color { ColorAnimation { duration: 120 } }
                    }
                    contentItem: Item {
                        Icon { anchors.centerIn: parent; name: "send-horizontal"; size: 17; color: sendBtn.enabled ? "white" : Theme.textFaint }
                    }
                }
            }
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

    // Al cambiar de conversación, foco en el campo de texto
    Connections {
        target: app
        function onCurrentChanged() { input.forceActiveFocus() }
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
}

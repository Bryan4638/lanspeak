import QtQuick
import QtQuick.Controls

// Barra de escritura común del chat privado y de la sala:
// [clip] [texto…] [enviar]. FocusScope: forceActiveFocus() da el foco al texto.
FocusScope {
    id: mi
    property string placeholder: "Escribe un mensaje…"
    property bool attachEnabled: true
    property string attachTip: "Adjuntar archivo (o arrástralo aquí)"
    property alias text: area.text
    readonly property bool inputFocused: area.activeFocus
    // Respondiendo a un mensaje (cita sobre la barra)
    property string replyMid: ""
    property string replyAuthor: ""
    property string replyText: ""
    function startReply(mid, author, text) {
        replyMid = mid; replyAuthor = author; replyText = text
        area.forceActiveFocus()
    }
    function clearReply() { replyMid = ""; replyAuthor = ""; replyText = "" }
    signal submitted(string text, string replyMid)
    signal attachRequested()
    signal filesPasted(var urls)      // Ctrl/Cmd+V con archivos o una captura, tras confirmar
    signal typing()

    implicitHeight: Math.min(160, area.implicitHeight + 32) + (replyBar.visible ? replyBar.height + 4 : 0)

    // Cita del mensaje al que respondo
    Rectangle {
        id: replyBar
        visible: mi.replyMid !== ""
        x: 24; y: 4
        width: parent.width - 48
        height: 44
        radius: 10
        color: Theme.surfaceAlt
        border.color: Theme.border
        Rectangle { x: 0; width: 3; height: parent.height; radius: 1.5; color: Theme.accent }
        Icon { id: rIcon; x: 12; anchors.verticalCenter: parent.verticalCenter; name: "reply"; size: 15; color: Theme.accent }
        Column {
            anchors.left: rIcon.right; anchors.leftMargin: 10
            anchors.right: rClose.left; anchors.rightMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            spacing: 1
            Text { text: "Respondiendo a " + mi.replyAuthor; color: Theme.accent; font.pixelSize: 11; font.weight: Font.DemiBold }
            Text { width: parent.width; text: mi.replyText; color: Theme.textMuted; font.pixelSize: 12; elide: Text.ElideRight }
        }
        RoundButton {
            id: rClose
            anchors.right: parent.right; anchors.rightMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            width: 26; height: 26
            focusPolicy: Qt.NoFocus
            onClicked: mi.clearReply()
            background: Rectangle { radius: 13; color: rClose.hovered ? Theme.surfaceHover : "transparent" }
            contentItem: Item { Icon { anchors.centerIn: parent; name: "x"; size: 14; color: Theme.textMuted } }
            ToolTip.visible: hovered
            ToolTip.text: "Cancelar respuesta (Esc)"
        }
    }

    Rectangle {
        anchors.fill: parent
        anchors.margins: 12
        anchors.topMargin: replyBar.visible ? replyBar.height + 8 : 4
        radius: 22
        color: Theme.surface
        border.color: area.activeFocus ? Theme.accent : Theme.border
        Behavior on border.color { ColorAnimation { duration: 150 } }

        // Adjuntar
        RoundButton {
            id: attachBtn
            anchors.left: parent.left; anchors.leftMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            width: 34; height: 34
            enabled: mi.attachEnabled
            focusPolicy: Qt.NoFocus
            onClicked: mi.attachRequested()
            background: Rectangle {
                radius: 17
                color: attachBtn.hovered && attachBtn.enabled ? Theme.surfaceHover : "transparent"
                Behavior on color { ColorAnimation { duration: 120 } }
            }
            contentItem: Item {
                Icon { anchors.centerIn: parent; name: "paperclip"; size: 18
                       color: attachBtn.enabled ? (attachBtn.hovered ? Theme.text : Theme.textMuted) : Theme.textFaint }
            }
            ToolTip.visible: hovered
            ToolTip.delay: 500
            ToolTip.text: mi.attachTip
        }

        ScrollView {
            focus: true  // pasa el foco del FocusScope al TextArea
            anchors.left: attachBtn.right; anchors.leftMargin: 0
            anchors.right: emojiBtn.left; anchors.rightMargin: 2
            anchors.top: parent.top; anchors.bottom: parent.bottom

            TextArea {
                id: area
                focus: true
                placeholderText: mi.placeholder
                placeholderTextColor: Theme.textFaint
                color: Theme.text
                font.pixelSize: 14
                wrapMode: TextArea.Wrap
                background: null
                topPadding: 10; bottomPadding: 10
                leftPadding: 4
                selectByMouse: true

                function submit() {
                    if (text.trim().length === 0) return
                    mi.submitted(text, mi.replyMid)
                    text = ""
                    mi.clearReply()
                }
                Keys.onEscapePressed: (event) => { if (mi.replyMid !== "") mi.clearReply(); else event.accepted = false }
                // Enter envía; Shift+Enter hace salto de línea
                Keys.onReturnPressed: (event) => {
                    if (event.modifiers & Qt.ShiftModifier) event.accepted = false
                    else submit()
                }
                Keys.onEnterPressed: (event) => submit()
                // Pegar: si el portapapeles trae archivos o una imagen, previsualizar y enviar
                Keys.onPressed: (event) => {
                    if (!event.matches(StandardKey.Paste) || !mi.attachEnabled) { event.accepted = false; return }
                    const c = files.clipboardFiles()
                    if (c.kind === "none") { event.accepted = false; return }
                    event.accepted = true
                    pastePopup.show(c)
                }
                onTextChanged: if (text.length > 0) mi.typing()
            }
        }

        // Confirmación de lo pegado
        Popup {
            id: pastePopup
            property var pasted: ({ kind: "none", urls: [], names: [], sizes: [] })
            function show(c) { pasted = c; open() }
            function finish(send) {
                if (send) mi.filesPasted(pasted.urls)
                else if (pasted.kind === "image") files.discardPasted(pasted.urls[0])
                pasted = { kind: "none", urls: [], names: [], sizes: [] }
                close()
            }
            x: 0
            y: -height - 8
            width: Math.min(360, parent.width)
            padding: 14
            modal: true
            focus: true
            dim: false
            closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
            onClosed: { if (pasted.kind !== "none") finish(false); area.forceActiveFocus() }
            background: Rectangle { color: Theme.surfaceAlt; radius: Theme.radius; border.color: Theme.border }
            contentItem: Column {
                spacing: 10
                focus: true
                Keys.onReturnPressed: pastePopup.finish(true)
                Keys.onEnterPressed: pastePopup.finish(true)
                Text {
                    text: pastePopup.pasted.kind === "image" ? "Enviar captura pegada"
                          : pastePopup.pasted.urls.length === 1 ? "Enviar archivo pegado"
                          : "Enviar " + pastePopup.pasted.urls.length + " archivos pegados"
                    color: Theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                }
                Image {
                    visible: pastePopup.pasted.kind === "image"
                    source: visible ? pastePopup.pasted.urls[0] : ""
                    width: parent.width; height: Math.min(200, implicitHeight * width / Math.max(1, implicitWidth))
                    fillMode: Image.PreserveAspectFit
                    asynchronous: true
                    cache: false
                }
                Repeater {
                    model: pastePopup.pasted.kind === "files" ? Math.min(5, pastePopup.pasted.names.length) : 0
                    Row {
                        required property int index
                        spacing: 8
                        Icon { name: "file"; size: 15; color: Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: pastePopup.pasted.names[index]; color: Theme.text; font.pixelSize: 13
                               elide: Text.ElideMiddle; width: pastePopup.availableWidth - 90 }
                        Text { text: pastePopup.pasted.sizes[index]; color: Theme.textFaint; font.pixelSize: 12 }
                    }
                }
                Text {
                    visible: pastePopup.pasted.kind === "files" && pastePopup.pasted.names.length > 5
                    text: "y " + (pastePopup.pasted.names.length - 5) + " más"
                    color: Theme.textFaint; font.pixelSize: 12
                }
                Row {
                    anchors.right: parent.right
                    spacing: 8
                    Button {
                        text: "Cancelar"
                        onClicked: pastePopup.finish(false)
                        contentItem: Text { text: parent.text; color: Theme.text; font.pixelSize: 13; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        background: Rectangle { implicitWidth: 90; implicitHeight: 32; radius: 8; color: parent.hovered ? Theme.surfaceHover : "transparent"; border.color: Theme.border }
                    }
                    Button {
                        text: "Enviar"
                        onClicked: pastePopup.finish(true)
                        contentItem: Text { text: parent.text; color: "white"; font.pixelSize: 13; font.weight: Font.DemiBold; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        background: Rectangle { implicitWidth: 90; implicitHeight: 32; radius: 8; color: parent.pressed ? Qt.darker(Theme.accent, 1.2) : Theme.accent }
                    }
                }
            }
        }

        // Emojis
        RoundButton {
            id: emojiBtn
            anchors.right: sendBtn.left; anchors.rightMargin: 2
            anchors.verticalCenter: parent.verticalCenter
            width: 34; height: 34
            focusPolicy: Qt.NoFocus
            onClicked: emojiPicker.opened ? emojiPicker.close() : emojiPicker.open()
            background: Rectangle {
                radius: 17
                color: emojiBtn.hovered || emojiPicker.opened ? Theme.surfaceHover : "transparent"
                Behavior on color { ColorAnimation { duration: 120 } }
            }
            contentItem: Item {
                Icon { anchors.centerIn: parent; name: "smile"; size: 18
                       color: emojiBtn.hovered || emojiPicker.opened ? Theme.text : Theme.textMuted }
            }
            ToolTip.visible: hovered && !emojiPicker.opened
            ToolTip.delay: 500
            ToolTip.text: "Emojis"
        }
        EmojiPicker {
            id: emojiPicker
            parent: emojiBtn
            x: emojiBtn.width - width
            y: -height - 14
            onPicked: (e) => { area.insert(area.cursorPosition, e) }
            onClosed: area.forceActiveFocus()
        }

        RoundButton {
            id: sendBtn
            anchors.right: parent.right; anchors.rightMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            width: 34; height: 34
            enabled: area.text.trim().length > 0
            focusPolicy: Qt.NoFocus
            onClicked: area.submit()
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

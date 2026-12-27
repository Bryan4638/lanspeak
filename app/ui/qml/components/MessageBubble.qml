import QtQuick
import QtQuick.Controls

// Burbuja de mensaje. Los salientes a la derecha (color de acento).
Item {
    id: root
    required property string text
    required property bool outgoing
    required property string time
    required property string status
    required property string day
    required property bool grouped
    required property string kind
    required property string fid
    required property string fileStatus
    required property string fileSize
    required property real fileDone
    required property string fileSpeed
    required property string fileError
    required property bool fileImage
    required property string fileUrl
    required property int fileDownloads
    required property string fileExt
    required property string fileKind
    readonly property bool isVoice: fileKind === "voice"
    readonly property Item card: isVoice ? voiceCard : fileCard
    required property string mid
    required property var reply
    required property var reactions
    signal replyRequested()
    signal reacted(string emoji)
    signal reactPickerRequested(Item anchor)
    signal quoteClicked(string mid)
    signal menuRequested()
    readonly property bool hasReply: reply !== undefined && reply !== null && reply.mid !== undefined
    readonly property bool flashing: ListView.view ? ListView.view.flashMid === mid : false
    readonly property bool isFile: fid !== ""
    readonly property bool isPoke: kind === "poke"
    property real maxBubbleWidth: width * 0.68

    implicitHeight: (dayPill.visible ? dayPill.height + 16 : 0) + bubble.height + (grouped ? 2 : 8)
                    + (chips.visible ? chips.height + 4 : 0)

    // Separador de día
    Rectangle {
        id: dayPill
        visible: root.day !== ""
        anchors.horizontalCenter: parent.horizontalCenter
        y: 8
        height: 24; radius: 12
        width: dayText.implicitWidth + 20
        color: Theme.surfaceAlt
        Text { id: dayText; anchors.centerIn: parent; text: root.day; color: Theme.textMuted; font.pixelSize: 11; font.weight: Font.Medium }
    }

    Rectangle {
        id: bubble
        y: (dayPill.visible ? dayPill.height + 16 : 0) + (root.grouped ? 0 : 6)
        anchors.right: root.outgoing ? parent.right : undefined
        anchors.left: root.outgoing ? undefined : parent.left
        anchors.rightMargin: 20; anchors.leftMargin: 20
        width: root.isFile ? root.card.width + 24
               : Math.min(root.maxBubbleWidth, Math.max(root.text !== "" ? measure.implicitWidth + 2 : 0, meta.implicitWidth + 4,
                                                        root.isPoke ? tagRow.implicitWidth + 14 : 0,
                                                        root.hasReply ? quote.implicitWidth : 0) + 24)
        height: (root.isPoke ? pokeTag.height + (body.visible ? 6 : 0) : 0)
                + (root.hasReply ? quote.height + 6 : 0)
                + (root.isFile ? root.card.implicitHeight + 4 : body.visible ? body.height : 0) + meta.height + 16
        radius: 14
        color: root.outgoing ? Theme.accent : Theme.surfaceAlt
        border.width: root.isPoke ? 1.5 : root.outgoing ? 0 : 1
        border.color: root.isPoke ? (root.outgoing ? "#C9B8FF" : Theme.accent) : Theme.border

        // Ancho natural del texto (sin ajustar a la burbuja): evita un bucle de bindings
        Text { id: measure; visible: false; text: root.text; font: body.font; textFormat: Text.PlainText }

        // Etiqueta de los mensajes enviados con un toque
        Rectangle {
            id: pokeTag
            visible: root.isPoke
            x: 12; y: 9
            height: 20; radius: 10
            width: tagRow.implicitWidth + 14
            color: root.outgoing ? "#33FFFFFF" : Theme.accentSoft
            Row {
                id: tagRow
                anchors.centerIn: parent
                spacing: 4
                Icon { anchors.verticalCenter: parent.verticalCenter; name: "bell-ring"; size: 11
                       color: root.outgoing ? "white" : Theme.accent }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.outgoing ? "Toque enviado" : root.text === "" ? "Te ha dado un toque" : "Toque"
                    color: root.outgoing ? "white" : Theme.accent
                    font.pixelSize: 10; font.weight: Font.DemiBold; font.letterSpacing: 0.3
                }
            }
        }

        ReplyQuote {
            id: quote
            x: 12; y: root.isPoke ? pokeTag.y + pokeTag.height + 6 : 9
            width: parent.width - 24
            reply: root.hasReply ? root.reply : ({})
            outgoing: root.outgoing
            onClicked: (m) => root.quoteClicked(m)
        }

        FileCard {
            id: fileCard
            visible: root.isFile && !root.isVoice
            x: 12; y: root.hasReply ? quote.y + quote.height + 6 : 10
            width: Math.min(300, root.maxBubbleWidth - 24)
            fid: root.fid; name: root.text; outgoing: root.outgoing; inRoom: false
            status: root.fileStatus; size: root.fileSize; done: root.fileDone; speed: root.fileSpeed
            error: root.fileError; image: root.fileImage; url: root.fileUrl; downloads: root.fileDownloads; ext: root.fileExt
        }
        VoiceCard {
            id: voiceCard
            visible: root.isVoice
            active: root.isVoice
            x: 12; y: root.hasReply ? quote.y + quote.height + 6 : 10
            width: Math.min(280, root.maxBubbleWidth - 24)
            fid: root.fid; url: root.fileUrl; status: root.fileStatus; done: root.fileDone; outgoing: root.outgoing
        }
        TextEdit {
            id: body
            visible: !root.isFile && root.text !== ""
            x: 12; y: root.hasReply ? quote.y + quote.height + 4 : root.isPoke ? pokeTag.y + pokeTag.height + 6 : 8
            width: parent.width - 24
            text: root.text
            readOnly: true
            selectByMouse: true
            wrapMode: Text.Wrap
            textFormat: TextEdit.PlainText
            color: root.outgoing ? "white" : Theme.text
            selectionColor: root.outgoing ? "#55ffffff" : Theme.accent
            font.pixelSize: 14
            font.family: Theme.font
        }
        // Destello al saltar a este mensaje desde una cita
        Rectangle {
            anchors.fill: parent; radius: parent.radius
            color: "white"; opacity: 0
            SequentialAnimation on opacity {
                running: root.flashing
                NumberAnimation { to: 0.25; duration: 180 }
                NumberAnimation { to: 0; duration: 700 }
            }
        }
        TapHandler { acceptedButtons: Qt.RightButton; onTapped: root.menuRequested() }
        Row {
            id: meta
            anchors.right: parent.right; anchors.rightMargin: 10
            anchors.top: root.isFile ? root.card.bottom : body.visible ? body.bottom : pokeTag.bottom
            anchors.topMargin: root.isFile || !body.visible ? 6 : 2
            spacing: 4
            Text {
                text: root.time
                color: root.outgoing ? "#b0ffffff" : Theme.textFaint
                font.pixelSize: 10
            }
            Icon {
                visible: root.outgoing && !root.isFile
                anchors.verticalCenter: parent.verticalCenter
                // reloj: pendiente · ✓ enviado · ✓✓ entregado · ✓✓ (azul claro) leído
                name: root.status === "pending" ? "clock" : root.status === "sent" ? "check" : "check-check"
                color: root.status === "read" ? "#9BE7FF" : "#b0ffffff"
                size: 13
            }
        }
    }

    // Reacciones bajo la burbuja
    ReactionChips {
        id: chips
        anchors.top: bubble.bottom; anchors.topMargin: 4
        anchors.right: root.outgoing ? bubble.right : undefined
        anchors.left: root.outgoing ? undefined : bubble.left
        width: Math.min(implicitWidth, root.maxBubbleWidth)
        reactions: root.reactions || []
        onToggled: (e) => root.reacted(e)
    }

    // Al pasar el ratón: reaccionar / responder
    HoverHandler { id: hov }
    MessageActions {
        visible: hov.hovered
        anchors.right: root.outgoing ? bubble.left : undefined
        anchors.left: root.outgoing ? undefined : bubble.right
        anchors.rightMargin: 6; anchors.leftMargin: 6
        y: bubble.y + Math.max(0, (Math.min(bubble.height, 60) - height) / 2)
        onReactClicked: (anchor) => root.reactPickerRequested(anchor)
        onReplyClicked: root.replyRequested()
    }
}

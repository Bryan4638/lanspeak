import QtQuick
import QtQuick.Controls

// Mensaje del chat de sala (con autor).
Item {
    id: root
    required property string text
    required property bool outgoing
    required property string time
    required property string receipt   // propios: sent | delivered | read
    required property string senderName
    required property string senderColor
    required property string day
    required property bool grouped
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
    property real maxBubbleWidth: width * 0.68
    readonly property bool showName: !outgoing && !grouped

    implicitHeight: (dayPill.visible ? dayPill.height + 16 : 0) + bubble.height + (grouped ? 2 : 8)
                    + (chips.visible ? chips.height + 4 : 0)

    Rectangle {
        id: dayPill
        visible: root.day !== ""
        anchors.horizontalCenter: parent.horizontalCenter
        y: 8; height: 24; radius: 12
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
               : Math.min(root.maxBubbleWidth, Math.max(measure.implicitWidth + 2, meta.implicitWidth + 4,
                                                        root.showName ? author.implicitWidth : 0,
                                                        root.hasReply ? quote.implicitWidth : 0) + 24)
        height: (root.showName ? author.height + 2 : 0) + (root.hasReply ? quote.height + 6 : 0)
                + (root.isFile ? root.card.implicitHeight + 4 : body.height) + meta.height + 16
        radius: 14
        color: root.outgoing ? Theme.accent : Theme.surfaceAlt
        border.width: root.outgoing ? 0 : 1
        border.color: Theme.border

        Text {
            id: author
            visible: root.showName
            x: 12; y: 7
            text: root.senderName
            color: root.senderColor
            font.pixelSize: 12; font.weight: Font.DemiBold
        }
        // Ancho natural del texto (evita un bucle de bindings con el ajuste de línea)
        Text { id: measure; visible: false; text: root.text; font: body.font; textFormat: Text.PlainText }

        ReplyQuote {
            id: quote
            x: 12; y: root.showName ? author.y + author.height + 4 : 9
            width: parent.width - 24
            reply: root.hasReply ? root.reply : ({})
            outgoing: root.outgoing
            onClicked: (m) => root.quoteClicked(m)
        }
        readonly property real contentTop: root.hasReply ? quote.y + quote.height + 4
                                          : root.showName ? author.y + author.height + 2 : 8

        FileCard {
            id: fileCard
            visible: root.isFile && !root.isVoice
            x: 12; y: bubble.contentTop + 2
            width: Math.min(300, root.maxBubbleWidth - 24)
            fid: root.fid; name: root.text; outgoing: root.outgoing; inRoom: true
            status: root.fileStatus; size: root.fileSize; done: root.fileDone; speed: root.fileSpeed
            error: root.fileError; image: root.fileImage; url: root.fileUrl; downloads: root.fileDownloads; ext: root.fileExt
        }
        VoiceCard {
            id: voiceCard
            visible: root.isVoice
            active: root.isVoice
            x: 12; y: bubble.contentTop + 2
            width: Math.min(280, root.maxBubbleWidth - 24)
            fid: root.fid; url: root.fileUrl; status: root.fileStatus; done: root.fileDone; outgoing: root.outgoing
        }
        TextEdit {
            id: body
            visible: !root.isFile
            x: 12; y: bubble.contentTop
            width: parent.width - 24
            text: root.text
            readOnly: true; selectByMouse: true
            wrapMode: Text.Wrap
            textFormat: TextEdit.PlainText
            color: root.outgoing ? "white" : Theme.text
            selectionColor: root.outgoing ? "#55ffffff" : Theme.accent
            font.pixelSize: 14; font.family: Theme.font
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
            anchors.top: root.isFile ? root.card.bottom : body.bottom; anchors.topMargin: root.isFile ? 6 : 2
            spacing: 4
            Text {
                text: root.time
                color: root.outgoing ? "#b0ffffff" : Theme.textFaint
                font.pixelSize: 10
            }
            Icon {
                visible: root.outgoing && root.receipt !== ""
                anchors.verticalCenter: parent.verticalCenter
                // ✓ enviado · ✓✓ todos lo recibieron · ✓✓ (azul claro) todos lo vieron
                name: root.receipt === "sent" ? "check" : "check-check"
                color: root.receipt === "read" ? "#9BE7FF" : "#b0ffffff"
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

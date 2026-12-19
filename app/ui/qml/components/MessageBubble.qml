import QtQuick

// Burbuja de mensaje. Los salientes a la derecha (color de acento).
Item {
    id: root
    required property string text
    required property bool outgoing
    required property string time
    required property string status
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
    readonly property bool isFile: fid !== ""
    property real maxBubbleWidth: width * 0.68

    implicitHeight: (dayPill.visible ? dayPill.height + 16 : 0) + bubble.height + (grouped ? 2 : 8)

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
        width: root.isFile ? fileCard.width + 24
               : Math.min(root.maxBubbleWidth, Math.max(body.implicitWidth, meta.implicitWidth + 4) + 24)
        height: (root.isFile ? fileCard.implicitHeight + 4 : body.height) + meta.height + 16
        radius: 14
        color: root.outgoing ? Theme.accent : Theme.surfaceAlt
        border.width: root.outgoing ? 0 : 1
        border.color: Theme.border

        FileCard {
            id: fileCard
            visible: root.isFile
            x: 12; y: 10
            width: Math.min(300, root.maxBubbleWidth - 24)
            fid: root.fid; name: root.text; outgoing: root.outgoing; inRoom: false
            status: root.fileStatus; size: root.fileSize; done: root.fileDone; speed: root.fileSpeed
            error: root.fileError; image: root.fileImage; url: root.fileUrl; downloads: root.fileDownloads; ext: root.fileExt
        }
        TextEdit {
            id: body
            visible: !root.isFile
            x: 12; y: 8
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
        Row {
            id: meta
            anchors.right: parent.right; anchors.rightMargin: 10
            anchors.top: root.isFile ? fileCard.bottom : body.bottom; anchors.topMargin: root.isFile ? 6 : 2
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
}

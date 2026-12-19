import QtQuick

// Mensaje del chat de sala (con autor).
Item {
    id: root
    required property string text
    required property bool outgoing
    required property string time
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
    readonly property bool isFile: fid !== ""
    property real maxBubbleWidth: width * 0.68
    readonly property bool showName: !outgoing && !grouped

    implicitHeight: (dayPill.visible ? dayPill.height + 16 : 0) + bubble.height + (grouped ? 2 : 8)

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
        width: root.isFile ? fileCard.width + 24
               : Math.min(root.maxBubbleWidth, Math.max(body.implicitWidth, meta.implicitWidth + 4,
                                                        root.showName ? author.implicitWidth : 0) + 24)
        height: (root.showName ? author.height + 2 : 0) + (root.isFile ? fileCard.implicitHeight + 4 : body.height) + meta.height + 16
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
        FileCard {
            id: fileCard
            visible: root.isFile
            x: 12; y: root.showName ? author.y + author.height + 4 : 10
            width: Math.min(300, root.maxBubbleWidth - 24)
            fid: root.fid; name: root.text; outgoing: root.outgoing; inRoom: true
            status: root.fileStatus; size: root.fileSize; done: root.fileDone; speed: root.fileSpeed
            error: root.fileError; image: root.fileImage; url: root.fileUrl; downloads: root.fileDownloads; ext: root.fileExt
        }
        TextEdit {
            id: body
            visible: !root.isFile
            x: 12; y: root.showName ? author.y + author.height + 2 : 8
            width: parent.width - 24
            text: root.text
            readOnly: true; selectByMouse: true
            wrapMode: Text.Wrap
            textFormat: TextEdit.PlainText
            color: root.outgoing ? "white" : Theme.text
            selectionColor: root.outgoing ? "#55ffffff" : Theme.accent
            font.pixelSize: 14; font.family: Theme.font
        }
        Text {
            id: meta
            anchors.right: parent.right; anchors.rightMargin: 10
            anchors.top: root.isFile ? fileCard.bottom : body.bottom; anchors.topMargin: root.isFile ? 6 : 2
            text: root.time
            color: root.outgoing ? "#b0ffffff" : Theme.textFaint
            font.pixelSize: 10
        }
    }
}

import QtQuick

// Cita dentro de una burbuja (mensaje al que se responde). Pulsar = saltar al original.
Rectangle {
    id: q
    property var reply: ({})          // {mid, author, text, file}
    property bool outgoing: false     // colores sobre la burbuja de acento
    signal clicked(string mid)

    visible: reply && reply.mid !== undefined
    implicitWidth: Math.max(qAuthor.implicitWidth, qText.implicitWidth) + 22
    implicitHeight: visible ? col.implicitHeight + 10 : 0
    radius: 8
    color: outgoing ? "#26FFFFFF" : Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.12)
    clip: true

    Rectangle {  // barra de la izquierda
        width: 3; height: parent.height; radius: 1.5
        color: q.outgoing ? "white" : Theme.accent
    }
    Column {
        id: col
        x: 11; y: 5
        width: parent.width - 18
        spacing: 1
        Text {
            id: qAuthor
            text: q.reply && q.reply.author ? q.reply.author : ""
            color: q.outgoing ? "white" : Theme.accent
            font.pixelSize: 11; font.weight: Font.DemiBold
            elide: Text.ElideRight; width: Math.min(implicitWidth, parent.width)
        }
        Text {
            id: qText
            text: q.reply && q.reply.text !== undefined ? (q.reply.file ? "📎 " : "") + q.reply.text : ""
            color: q.outgoing ? "#DDFFFFFF" : Theme.textMuted
            font.pixelSize: 12
            elide: Text.ElideRight
            maximumLineCount: 2
            wrapMode: Text.Wrap
            width: Math.min(implicitWidth, parent.width)
        }
    }
    MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: q.clicked(q.reply.mid)
    }
}

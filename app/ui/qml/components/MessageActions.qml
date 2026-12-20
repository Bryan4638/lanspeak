import QtQuick
import QtQuick.Controls

// Botones que aparecen al pasar el ratón por un mensaje: reaccionar y responder.
Rectangle {
    id: ma
    property bool canReply: true
    signal reactClicked(Item anchor)
    signal replyClicked()

    width: row.implicitWidth + 8
    height: 32
    radius: 16
    color: Theme.surfaceAlt
    border.color: Theme.border

    Row {
        id: row
        anchors.centerIn: parent
        spacing: 2
        Repeater {
            model: ma.canReply ? ["smile-plus", "reply"] : ["smile-plus"]
            delegate: Rectangle {
                id: btn
                required property string modelData
                width: 28; height: 28; radius: 14
                color: bMa.containsMouse ? Theme.surfaceHover : "transparent"
                Icon { anchors.centerIn: parent; name: btn.modelData; size: 15
                       color: bMa.containsMouse ? Theme.text : Theme.textMuted }
                MouseArea {
                    id: bMa
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: btn.modelData === "reply" ? ma.replyClicked() : ma.reactClicked(btn)
                }
                ToolTip.visible: bMa.containsMouse
                ToolTip.text: btn.modelData === "reply" ? "Responder" : "Reaccionar"
            }
        }
    }
}

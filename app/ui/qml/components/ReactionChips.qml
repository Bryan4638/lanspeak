import QtQuick
import QtQuick.Controls

// Reacciones bajo una burbuja: «👍 2». Pulsar pone o quita la mía; tooltip = quién.
Row {
    id: rc
    property var reactions: []        // [{emoji, count, mine, names}]
    signal toggled(string emoji)

    visible: reactions && reactions.length > 0
    spacing: 4

    Repeater {
        model: rc.reactions
        delegate: Rectangle {
            required property var modelData
            height: 24; radius: 12
            width: chipRow.implicitWidth + 14
            color: modelData.mine ? Theme.accentSoft : Theme.surfaceAlt
            border.width: 1
            border.color: modelData.mine ? Theme.accent : chipMa.containsMouse ? Theme.textFaint : Theme.border
            Row {
                id: chipRow
                anchors.centerIn: parent
                spacing: 4
                Text { text: modelData.emoji; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    text: modelData.count
                    color: modelData.mine ? Theme.accent : Theme.textMuted
                    font.pixelSize: 11; font.weight: Font.DemiBold
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
            MouseArea {
                id: chipMa
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: rc.toggled(modelData.emoji)
            }
            ToolTip.visible: chipMa.containsMouse
            ToolTip.text: modelData.names + (modelData.mine ? " · pulsa para quitar la tuya" : "")
        }
    }
}

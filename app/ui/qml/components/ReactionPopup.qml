import QtQuick
import QtQuick.Controls

// Reacción rápida: 6 emojis y «+» para el selector completo.
// Uno por vista: openFor(mid, anchorItem); señal picked(mid, emoji).
Popup {
    id: rp
    property string mid: ""
    readonly property var quick: ["👍", "❤️", "😂", "😮", "😢", "🙏"]
    signal picked(string mid, string emoji)

    function openFor(m, anchor) {
        mid = m
        const p = anchor.mapToItem(parent, 0, 0)
        x = Math.max(8, Math.min(parent.width - width - 8, p.x + anchor.width / 2 - width / 2))
        y = p.y - height - 6 < 8 ? p.y + anchor.height + 6 : p.y - height - 6
        picker.close()
        open()
    }

    padding: 6
    focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    background: Rectangle { color: Theme.surfaceAlt; radius: 20; border.color: Theme.border }

    contentItem: Row {
        spacing: 2
        Repeater {
            model: rp.quick
            delegate: Rectangle {
                required property string modelData
                width: 34; height: 34; radius: 17
                color: qMa.containsMouse ? Theme.surfaceHover : "transparent"
                Text {
                    anchors.centerIn: parent; text: modelData
                    font.pixelSize: qMa.containsMouse ? 22 : 19
                    Behavior on font.pixelSize { NumberAnimation { duration: 90 } }
                }
                MouseArea {
                    id: qMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: { app.useEmoji(modelData); rp.picked(rp.mid, modelData); rp.close() }
                }
            }
        }
        Rectangle {
            id: more
            width: 34; height: 34; radius: 17
            color: mMa.containsMouse ? Theme.surfaceHover : "transparent"
            Icon { anchors.centerIn: parent; name: "plus"; size: 17; color: Theme.textMuted }
            MouseArea { id: mMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: picker.open() }
            ToolTip.visible: mMa.containsMouse
            ToolTip.text: "Más emojis"
        }
    }

    EmojiPicker {
        id: picker
        parent: more
        x: Math.min(0, -width + more.width)
        y: more.height + 8
        onPicked: (e) => { rp.picked(rp.mid, e); close(); rp.close() }
    }
}

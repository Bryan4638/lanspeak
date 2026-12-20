import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: pop
    anchors.centerIn: Overlay.overlay
    width: 320
    modal: true
    closePolicy: Popup.NoAutoClose
    padding: 28
    visible: voice.callState === "incoming"
    background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
    Overlay.modal: Rectangle { color: "#AA000000" }

    contentItem: ColumnLayout {
        spacing: 14
        Item {
            Layout.alignment: Qt.AlignHCenter
            implicitWidth: 120; implicitHeight: 120
            Repeater {
                model: 2
                Rectangle {
                    required property int index
                    anchors.centerIn: parent
                    width: 120; height: 120; radius: 60
                    color: "transparent"; border.color: Theme.online; border.width: 2
                    scale: 0.6; opacity: 0
                    SequentialAnimation on scale {
                        running: pop.visible; loops: Animation.Infinite
                        PauseAnimation { duration: index * 700 }
                        NumberAnimation { from: 0.6; to: 1.1; duration: 1400; easing.type: Easing.OutCubic }
                    }
                    SequentialAnimation on opacity {
                        running: pop.visible; loops: Animation.Infinite
                        PauseAnimation { duration: index * 700 }
                        NumberAnimation { from: 0.9; to: 0; duration: 1400 }
                    }
                }
            }
            Avatar { anchors.centerIn: parent; size: 76; name: voice.callPeerName; tint: voice.callPeerColor; peerId: voice.callPeerId }
        }
        Text {
            Layout.alignment: Qt.AlignHCenter
            text: voice.callPeerName
            color: Theme.text
            font.pixelSize: 20; font.weight: Font.Bold
        }
        Text {
            Layout.alignment: Qt.AlignHCenter
            text: "te está llamando…"
            color: Theme.textMuted
            font.pixelSize: 13
        }
        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            Layout.topMargin: 10
            spacing: 40
            ColumnLayout {
                spacing: 6
                RoundIcon { Layout.alignment: Qt.AlignHCenter; size: 56; glyph: "phone-off"; danger: true; onClicked: voice.reject() }
                Text { Layout.alignment: Qt.AlignHCenter; text: "Rechazar"; color: Theme.textMuted; font.pixelSize: 12 }
            }
            ColumnLayout {
                spacing: 6
                RoundIcon { Layout.alignment: Qt.AlignHCenter; size: 56; glyph: "phone"; positive: true; onClicked: voice.accept() }
                Text { Layout.alignment: Qt.AlignHCenter; text: "Aceptar"; color: Theme.textMuted; font.pixelSize: 12 }
            }
        }
    }
}

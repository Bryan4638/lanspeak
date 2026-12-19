import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Escribir un toque: le saldrá al colega en el centro de la pantalla con un sonido.
Popup {
    id: pop
    property string peerId: ""
    property string peerName: ""
    anchors.centerIn: Overlay.overlay
    width: Math.min(440, (Overlay.overlay ? Overlay.overlay.width : 500) - 40)
    modal: true
    padding: 24
    background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
    Overlay.modal: Rectangle { color: "#99000000" }

    function ask(id, name) { peerId = id; peerName = name; field.text = ""; open(); field.forceActiveFocus() }
    function submit() { pokes.send(peerId, field.text); close() }

    contentItem: ColumnLayout {
        spacing: 14
        RowLayout {
            spacing: 12
            Rectangle {
                Layout.preferredWidth: 40; Layout.preferredHeight: 40; radius: 20
                color: Theme.accentSoft
                Icon { anchors.centerIn: parent; name: "bell-ring"; size: 20; color: Theme.accent }
            }
            ColumnLayout {
                spacing: 2
                Text { text: "Dar un toque a " + pop.peerName; color: Theme.text; font.pixelSize: 17; font.weight: Font.Bold }
                Text { text: "Le saldrá en el centro de la pantalla con un sonido."; color: Theme.textMuted; font.pixelSize: 12 }
            }
        }
        ThemedField {
            id: field
            Layout.fillWidth: true
            placeholderText: "Mensaje (opcional): ¿tienes un minuto?"
            maximumLength: 200
            onAccepted: pop.submit()
        }
        Text {
            Layout.alignment: Qt.AlignRight
            visible: field.text.length > 150
            text: field.text.length + " / 200"
            color: Theme.textFaint; font.pixelSize: 11
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Item { Layout.fillWidth: true }
            IconButton { text: "Cancelar"; onClicked: pop.close() }
            IconButton { primary: true; icon_: "bell-ring"; text: "Dar toque"; onClicked: pop.submit() }
        }
    }
}

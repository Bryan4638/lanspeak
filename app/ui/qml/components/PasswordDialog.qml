import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: pop
    property string roomId: ""
    property string roomName: ""
    function ask(id, name) { roomId = id; roomName = name; pw.text = ""; open(); pw.forceActiveFocus() }

    anchors.centerIn: Overlay.overlay
    width: 360
    modal: true
    padding: 24
    background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
    Overlay.modal: Rectangle { color: "#99000000" }

    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            spacing: 8
            Icon { name: "lock"; size: 18; color: Theme.accent }
            Text { text: pop.roomName; color: Theme.text; font.pixelSize: 17; font.weight: Font.Bold }
        }
        Text { text: "Esta sala está protegida con contraseña."; color: Theme.textMuted; font.pixelSize: 12 }
        ThemedField {
            id: pw
            Layout.fillWidth: true
            echoMode: TextInput.Password
            placeholderText: "Contraseña"
            onAccepted: go.clicked()
        }
        RowLayout {
            Layout.alignment: Qt.AlignRight
            spacing: 8
            IconButton { text: "Cancelar"; onClicked: pop.close() }
            IconButton {
                id: go
                text: rooms.busy ? "Comprobando…" : "Entrar"
                primary: true
                enabled: pw.text.length > 0 && !rooms.busy
                onClicked: { rooms.joinWithPassword(pop.roomId, pw.text); pop.close() }
            }
        }
    }
}

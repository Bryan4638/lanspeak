import QtQuick

// Zona para soltar archivos (con aviso visual mientras se arrastra).
DropArea {
    id: drop
    signal filesDropped(var urls)
    property string hint: "Suelta para enviar"
    keys: ["text/uri-list"]
    onDropped: (d) => { if (d.hasUrls) { filesDropped(d.urls); d.acceptProposedAction() } }

    Rectangle {
        anchors.fill: parent
        anchors.margins: 10
        visible: drop.containsDrag
        radius: Theme.radiusLg
        color: "#cc0F1115"
        border.color: Theme.accent
        border.width: 2
        z: 100
        Column {
            anchors.centerIn: parent
            spacing: 8
            Icon { anchors.horizontalCenter: parent.horizontalCenter; name: "upload"; size: 44; color: Theme.accent }
            Text { anchors.horizontalCenter: parent.horizontalCenter; text: drop.hint; color: Theme.text; font.pixelSize: 16; font.weight: Font.DemiBold }
        }
    }
}

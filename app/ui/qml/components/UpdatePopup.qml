import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Novedades de la versión nueva y botón para actualizar.
Popup {
    id: pop
    anchors.centerIn: Overlay.overlay
    width: Math.min(560, (Overlay.overlay ? Overlay.overlay.width : 600) - 40)
    height: Math.min(implicitHeight, (Overlay.overlay ? Overlay.overlay.height : 600) - 60)
    modal: true
    padding: 24
    background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
    Overlay.modal: Rectangle { color: "#99000000" }

    contentItem: ColumnLayout {
        spacing: 14
        RowLayout {
            spacing: 12
            Rectangle {
                Layout.preferredWidth: 44; Layout.preferredHeight: 44; radius: 22
                color: Theme.accentSoft
                Icon { anchors.centerIn: parent; name: "download"; size: 22; color: Theme.accent }
            }
            ColumnLayout {
                spacing: 2
                Text { text: "LanSpeak " + updates.latestVersion; color: Theme.text; font.pixelSize: 18; font.weight: Font.Bold }
                Text { text: "Tienes la " + updates.currentVersion; color: Theme.textMuted; font.pixelSize: 12 }
            }
        }
        Rectangle {
            visible: updates.required
            Layout.fillWidth: true
            implicitHeight: reqRow.implicitHeight + 16
            radius: Theme.radius; color: "#2A1A1C"; border.color: "#5A2A2E"
            RowLayout {
                id: reqRow
                anchors.fill: parent; anchors.margins: 8
                spacing: 8
                Icon { name: "triangle-alert"; size: 15; color: "#FFB4B4"; Layout.alignment: Qt.AlignTop }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: "Esta versión cambia el protocolo: sin actualizar no podrás hablar con quien ya la tenga."
                    color: "#FFB4B4"; font.pixelSize: 12
                }
            }
        }
        ScrollView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredHeight: Math.min(notesText.implicitHeight, 280)
            clip: true
            Text {
                id: notesText
                width: pop.availableWidth - 12
                text: updates.notes !== "" ? updates.notes : "Mejoras y correcciones."
                textFormat: Text.MarkdownText
                wrapMode: Text.WordWrap
                color: Theme.text; font.pixelSize: 13
                linkColor: Theme.accent
                onLinkActivated: (link) => Qt.openUrlExternally(link)
            }
        }
        Text {
            visible: !updates.canInstall && updates.installHint !== ""
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            text: updates.installHint
            color: Theme.textFaint; font.pixelSize: 11
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            IconButton { icon_: "info"; text: "Ver en GitHub"; onClicked: updates.openReleasePage() }
            Item { Layout.fillWidth: true }
            IconButton { text: "Más tarde"; onClicked: { updates.dismiss(); pop.close() } }
            IconButton {
                primary: true
                enabled: updates.state === "available" || (updates.state === "ready" && updates.canInstall)
                icon_: updates.state === "ready" ? "rotate-ccw" : "download"
                text: updates.state === "ready" ? "Reiniciar y actualizar"
                      : updates.state === "downloading" ? "Descargando… " + Math.round(updates.progress * 100) + " %"
                      : "Descargar"
                onClicked: {
                    if (updates.state === "available") updates.download()
                    else if (updates.state === "ready") updates.install()
                }
            }
        }
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Aviso de actualización en la barra lateral: disponible → descargando → lista.
Rectangle {
    id: card
    signal detailsRequested()
    implicitHeight: col.implicitHeight + 24
    radius: Theme.radius
    color: updates.required ? "#2A1A1C" : Theme.accentSoft
    border.color: updates.required ? "#5A2A2E" : "#3E3478"

    readonly property bool busy: updates.state === "downloading" || updates.state === "installing"

    ColumnLayout {
        id: col
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 12
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Rectangle {
                Layout.preferredWidth: 30; Layout.preferredHeight: 30
                radius: 15
                color: updates.required ? Theme.busy : Theme.accent
                Icon {
                    anchors.centerIn: parent
                    name: updates.state === "ready" ? "rotate-ccw" : updates.required ? "triangle-alert" : "download"
                    size: 16; color: "white"
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 1
                Text {
                    Layout.fillWidth: true
                    text: "LanSpeak " + updates.latestVersion + (updates.required ? " necesaria" : " disponible")
                    color: Theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                    elide: Text.ElideRight
                }
                Text {
                    Layout.fillWidth: true
                    text: updates.state === "downloading" ? "Descargando de " + updates.source + " · " + Math.round(updates.progress * 100) + " %"
                          : updates.state === "installing" ? "Instalando…"
                          : updates.state === "ready" ? "Lista para instalar"
                          : updates.required ? "Para hablar con quien ya la tiene"
                          : "Ver novedades"
                    color: updates.required ? "#FFB4B4" : Theme.textMuted
                    font.pixelSize: 11
                    font.underline: !card.busy && updates.state !== "ready" && !updates.required && hover.hovered
                    elide: Text.ElideRight
                }
            }
            AbstractButton {
                visible: !card.busy && !updates.required && updates.state !== "ready"
                Layout.preferredWidth: 22; Layout.preferredHeight: 22
                hoverEnabled: true
                ToolTip.visible: hovered; ToolTip.text: "Más tarde"; ToolTip.delay: 400
                background: Rectangle { radius: 11; color: parent.hovered ? Theme.surfaceHover : "transparent" }
                contentItem: Item { Icon { anchors.centerIn: parent; name: "x"; size: 14; color: Theme.textMuted } }
                onClicked: updates.dismiss()
            }
        }

        // Progreso de la descarga
        Rectangle {
            visible: updates.state === "downloading"
            Layout.fillWidth: true
            Layout.preferredHeight: 4
            radius: 2
            color: "#20FFFFFF"
            Rectangle {
                width: parent.width * updates.progress; height: parent.height; radius: 2
                color: Theme.accent
                Behavior on width { NumberAnimation { duration: 150 } }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            IconButton {
                Layout.fillWidth: true
                implicitHeight: 32
                primary: updates.state !== "downloading"
                enabled: updates.state !== "installing"
                icon_: updates.state === "available" ? "download" : updates.state === "ready" ? "rotate-ccw" : ""
                text: updates.state === "available" ? "Descargar"
                      : updates.state === "downloading" ? "Cancelar"
                      : updates.state === "ready" ? (updates.canInstall ? "Reiniciar y actualizar" : "Ver en GitHub")
                      : "Instalando…"
                onClicked: {
                    if (updates.state === "available") updates.download()
                    else if (updates.state === "downloading") updates.cancel()
                    else if (updates.state === "ready") updates.canInstall ? updates.install() : updates.openReleasePage()
                }
            }
        }
        Text {
            visible: updates.error !== "" || updates.info !== ""
            Layout.fillWidth: true
            text: updates.error !== "" ? updates.error : updates.info
            color: updates.error !== "" ? "#FFB4B4" : Theme.textMuted
            font.pixelSize: 11; wrapMode: Text.WordWrap
        }
    }
    HoverHandler { id: hover; cursorShape: card.busy ? Qt.ArrowCursor : Qt.PointingHandCursor }
    TapHandler { enabled: !card.busy; onTapped: card.detailsRequested() }
}

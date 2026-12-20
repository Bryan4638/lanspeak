import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Archivo dentro de una burbuja: icono, nombre, tamaño, progreso y acciones.
// Las imágenes completadas se muestran como vista previa.
ColumnLayout {
    id: card
    property string fid
    property string name
    property bool outgoing
    property string status
    property string size
    property real done
    property string speed
    property string error
    property bool image
    property string url
    property int downloads
    property string ext
    property bool inRoom: false
    readonly property bool video: files.isVideo(name)
    readonly property color fg: outgoing ? "white" : Theme.text
    readonly property color fgMuted: outgoing ? "#b8ffffff" : Theme.textMuted

    spacing: 8
    width: 300

    function icon() {
        const e = ext
        if (["png","jpg","jpeg","gif","webp","bmp","svg"].includes(e)) return "image"
        if (["mp4","mkv","avi","mov","webm"].includes(e)) return "film"
        if (["mp3","wav","flac","ogg","m4a"].includes(e)) return "music"
        if (["zip","rar","7z","tar","gz"].includes(e)) return "file-archive"
        if (["pdf","doc","docx","odt","txt","md","rtf"].includes(e)) return "file-text"
        if (["xls","xlsx","csv","ods"].includes(e)) return "file-spreadsheet"
        if (["exe","msi","dmg","app","deb","apk"].includes(e)) return "package"
        return "file"
    }
    function statusText() {
        switch (status) {
        case "offered": return outgoing ? (done > 0 ? "En pausa · " + Math.round(done * 100) + " % — puede reanudarlo" : "Esperando a que lo acepte…")
                                        : "Te quiere enviar este archivo"
        case "paused": return "En pausa · " + Math.round(done * 100) + " % descargado"
        case "shared": return downloads > 0 ? "Compartido · " + downloads + (downloads === 1 ? " descarga" : " descargas") : "Compartido con la sala"
        case "transferring": return Math.round(done * 100) + " %" + (speed ? " · " + speed : "")
        case "completed": return outgoing ? "Enviado" : "Descargado"
        case "interrupted": return "Interrumpido — " + (error || "se reanudará al reconectar")
        case "declined": return outgoing ? "Rechazado" : "Rechazaste el archivo"
        case "cancelled": return "Cancelado"
        case "failed": return "Error: " + error
        }
        return ""
    }

    // Vista previa de imagen
    Image {
        id: preview
        visible: card.image && card.url !== "" && status === Image.Ready
        Layout.preferredWidth: Math.min(280, sourceSize.width)
        Layout.preferredHeight: visible ? Math.min(220, implicitHeight * (Layout.preferredWidth / Math.max(1, implicitWidth))) : 0
        source: card.image ? card.url : ""
        fillMode: Image.PreserveAspectFit
        asynchronous: true
        sourceSize.width: 560
        smooth: true
        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: files.open(card.fid) }
    }

    RowLayout {
        spacing: 10
        Layout.fillWidth: true
        Rectangle {
            Layout.preferredWidth: 40; Layout.preferredHeight: 40
            radius: 10
            color: card.outgoing ? "#22ffffff" : Theme.surface
            Icon { anchors.centerIn: parent; name: card.icon(); size: 20; color: card.outgoing ? "white" : card.status === "completed" ? Theme.online : Theme.accent }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text {
                Layout.fillWidth: true
                text: card.name
                color: card.fg
                font.pixelSize: 13; font.weight: Font.DemiBold
                elide: Text.ElideMiddle
            }
            Text {
                Layout.fillWidth: true
                text: card.size + "  ·  " + card.statusText()
                color: card.status === "failed" ? (card.outgoing ? "#FFD0D0" : Theme.busy) : card.fgMuted
                font.pixelSize: 11
                elide: Text.ElideRight
            }
        }
    }

    // Barra de progreso
    Rectangle {
        visible: card.status === "transferring" || ((card.status === "interrupted" || card.status === "paused") && card.done > 0)
        Layout.fillWidth: true
        Layout.preferredHeight: 4
        radius: 2
        color: card.outgoing ? "#33ffffff" : Theme.surface
        Rectangle {
            width: parent.width * card.done
            height: parent.height
            radius: 2
            color: card.outgoing ? "white" : Theme.accent
            Behavior on width { NumberAnimation { duration: 180 } }
        }
    }

    // Acciones
    component Act: AbstractButton {
        id: act
        property bool main_: false
        implicitHeight: 28
        implicitWidth: actText.implicitWidth + 22
        hoverEnabled: true
        background: Rectangle {
            radius: 14
            color: act.main_ ? (card.outgoing ? "white" : Theme.accent)
                             : (act.hovered ? (card.outgoing ? "#33ffffff" : Theme.surfaceHover) : (card.outgoing ? "#1affffff" : Theme.surface))
        }
        contentItem: Text {
            id: actText
            text: act.text
            color: act.main_ ? (card.outgoing ? Theme.accent : "white") : card.fg
            font.pixelSize: 12; font.weight: Font.Medium
            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
        }
    }
    Flow {
        Layout.fillWidth: true
        spacing: 6
        Act { visible: !card.outgoing && card.video && ["offered", "transferring", "paused", "interrupted"].indexOf(card.status) >= 0
              text: "Reproducir"; main_: true; onClicked: files.play(card.fid) }
        Act { visible: !card.outgoing && card.status === "offered"; text: "Descargar"; main_: !card.video; onClicked: files.accept(card.fid) }
        Act { visible: !card.outgoing && card.status === "offered" && !card.inRoom; text: "Rechazar"; onClicked: files.decline(card.fid) }
        Act { visible: !card.outgoing && (card.status === "interrupted" || card.status === "failed"); text: "Reintentar"; main_: true; onClicked: files.resume(card.fid) }
        Act { visible: !card.outgoing && card.status === "paused"; text: "Reanudar"; main_: true; onClicked: files.resume(card.fid) }
        Act { visible: !card.outgoing && card.status === "transferring"; text: "Pausar"; onClicked: files.pause(card.fid) }
        Act { visible: !card.outgoing && (card.status === "paused" || card.status === "interrupted"); text: "Descartar"; onClicked: files.cancel(card.fid) }
        Act { visible: card.outgoing && (card.status === "transferring" || card.status === "offered" || card.status === "shared"); text: card.status === "shared" ? "Dejar de compartir" : "Cancelar"; onClicked: files.cancel(card.fid) }
        Act { visible: card.url !== "" && card.status !== "cancelled"; text: "Abrir"; onClicked: files.open(card.fid) }
        Act { visible: card.url !== "" && card.status !== "cancelled"; text: "Mostrar en carpeta"; onClicked: files.showInFolder(card.fid) }
    }
}

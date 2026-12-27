import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs

// Elegir el icono de una sala: emoji, icono o foto, sobre un color.
// `picked(spec)` devuelve el JSON del icono elegido (formato de avatars.py).
Popup {
    id: ed
    signal picked(string spec)

    anchors.centerIn: Overlay.overlay
    width: 420
    modal: true
    padding: 22
    background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
    Overlay.modal: Rectangle { color: "#99000000" }

    // Borrador (se devuelve al pulsar Aceptar)
    property string type: "emoji"
    property string color: "#7C5CFF"
    property string emoji: "🎮"
    property string icon: "users"
    property string hash: ""

    function spec() { return JSON.stringify({ type: type, color: color, emoji: emoji, icon: icon, hash: hash }) }
    // Abre con el icono actual de la sala (JSON), o con uno nuevo si no tenía
    function openWith(current) {
        let c = null
        try { c = current ? JSON.parse(current) : null } catch (e) { c = null }
        type = c ? c.type : "emoji"
        color = c && c.color ? c.color : "#7C5CFF"
        if (c && c.emoji) emoji = c.emoji
        if (c && c.icon) icon = c.icon
        hash = c && c.hash ? c.hash : ""
        open()
    }
    readonly property var preview: (avatars.revision, rooms.iconLook(type === "photo" && hash === "" ? "" : spec()))

    component Tab: Rectangle {
        property string key
        property string label
        property string iconName
        width: 100; height: 32; radius: 16
        color: ed.type === key ? Theme.accent : tabMa.containsMouse ? Theme.surfaceHover : Theme.surfaceAlt
        Row {
            anchors.centerIn: parent; spacing: 6
            Icon { name: parent.parent.iconName; size: 14; color: ed.type === parent.parent.key ? "white" : Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
            Text { text: parent.parent.label; color: ed.type === parent.parent.key ? "white" : Theme.text; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
        }
        MouseArea {
            id: tabMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
            onClicked: { if (parent.key === "photo" && ed.hash === "") photoPicker.open(); else ed.type = parent.key }
        }
    }

    contentItem: Column {
        spacing: 16

        Text { text: "Icono de la sala"; color: Theme.text; font.pixelSize: 18; font.weight: Font.DemiBold }

        RoomIcon {
            anchors.horizontalCenter: parent.horizontalCenter
            size: 88
            override: ed.preview
        }

        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: 6
            Tab { key: "emoji"; label: "Emoji"; iconName: "smile" }
            Tab { key: "icon"; label: "Icono"; iconName: "star" }
            Tab { key: "photo"; label: "Foto"; iconName: "image" }
        }

        // Emoji
        Item {
            visible: ed.type === "emoji"
            width: parent.width; height: 44
            Rectangle {
                id: emojiBtn
                anchors.centerIn: parent
                width: 160; height: 40; radius: Theme.radius
                color: emMa.containsMouse ? Theme.surfaceHover : Theme.surfaceAlt
                border.color: Theme.border
                Row {
                    anchors.centerIn: parent; spacing: 8
                    Text { text: ed.emoji; font.pixelSize: 22; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: "Cambiar emoji"; color: Theme.text; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
                }
                MouseArea { id: emMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: picker.open() }
                EmojiPicker {
                    id: picker
                    y: emojiBtn.height + 6
                    x: (emojiBtn.width - width) / 2
                    onPicked: (e) => { ed.emoji = e; close() }
                }
            }
        }

        // Iconos
        Grid {
            visible: ed.type === "icon"
            anchors.horizontalCenter: parent.horizontalCenter
            columns: 8; spacing: 6
            Repeater {
                model: avatars.roomIcons
                delegate: Rectangle {
                    required property string modelData
                    width: 40; height: 40; radius: 12
                    color: ed.icon === modelData ? Theme.accentSoft : icMa.containsMouse ? Theme.surfaceHover : "transparent"
                    border.color: ed.icon === modelData ? Theme.accent : "transparent"
                    Icon { anchors.centerIn: parent; name: parent.modelData; size: 20; color: Theme.text }
                    MouseArea { id: icMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: ed.icon = parent.modelData }
                }
            }
        }

        // Foto
        Row {
            visible: ed.type === "photo"
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: 8
            IconButton { icon_: "image"; text: "Elegir otra foto…"; onClicked: photoPicker.open() }
        }

        // Color de fondo
        Column {
            visible: ed.type !== "photo"
            width: parent.width
            spacing: 8
            Text { text: "COLOR"; color: Theme.textMuted; font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 0.8 }
            Flow {
                width: parent.width
                spacing: 8
                Repeater {
                    model: avatars.palette
                    delegate: Rectangle {
                        required property string modelData
                        width: 28; height: 28; radius: 9
                        color: modelData
                        border.width: ed.color.toLowerCase() === modelData.toLowerCase() ? 3 : 0; border.color: Theme.text
                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: ed.color = parent.modelData }
                    }
                }
            }
        }

        Row {
            anchors.right: parent.right
            spacing: 8
            IconButton { text: "Cancelar"; onClicked: ed.close() }
            IconButton {
                objectName: "roomIconOk"
                text: "Aceptar"
                primary: true
                icon_: "check"
                enabled: ed.type !== "photo" || ed.hash !== ""
                onClicked: { ed.picked(ed.spec()); ed.close() }
            }
        }
    }

    FileDialog {
        id: photoPicker
        title: "Elegir foto para la sala"
        nameFilters: ["Imágenes (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"]
        onAccepted: ed.usePhoto(selectedFile.toString())
    }
    // Recorta y comprime la imagen; si vale, pasa a ser el icono del borrador
    function usePhoto(url) {
        const h = avatars.preparePhoto(url)
        if (h !== "") { hash = h; type = "photo" }
    }
}

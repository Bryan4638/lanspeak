import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs

// Elegir avatar: inicial, emoji, icono (sobre un color) o una foto.
Popup {
    id: ed
    anchors.centerIn: Overlay.overlay
    width: 420
    modal: true
    padding: 22
    background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
    Overlay.modal: Rectangle { color: "#99000000" }

    // Borrador (se aplica al pulsar Guardar)
    property string type: "initials"
    property string color: ""
    property string emoji: "😀"
    property string icon: "cat"
    readonly property var current: (avatars.revision, avatars.look(avatars.myId))

    onAboutToShow: {
        const c = current
        type = c.type
        color = c.color
        if (c.emoji) emoji = c.emoji
        if (c.icon) icon = c.icon
    }

    readonly property var preview: ({
        type: type === "photo" && current.photo === "" ? "initials" : type,
        color: color, emoji: emoji, icon: icon,
        photo: type === "photo" ? current.photo : ""
    })

    component Tab: Rectangle {
        property string key
        property string label
        property string iconName
        width: 84; height: 32; radius: 16
        color: ed.type === key ? Theme.accent : tabMa.containsMouse ? Theme.surfaceHover : Theme.surfaceAlt
        Row {
            anchors.centerIn: parent; spacing: 6
            Icon { name: parent.parent.iconName; size: 14; color: ed.type === parent.parent.key ? "white" : Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
            Text { text: parent.parent.label; color: ed.type === parent.parent.key ? "white" : Theme.text; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
        }
        MouseArea {
            id: tabMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
            onClicked: { if (parent.key === "photo" && ed.current.photo === "") photoPicker.open(); else ed.type = parent.key }
        }
    }

    contentItem: Column {
        spacing: 16

        Text { text: "Tu avatar"; color: Theme.text; font.pixelSize: 18; font.weight: Font.DemiBold }

        Avatar {
            anchors.horizontalCenter: parent.horizontalCenter
            size: 96
            name: app.nickname
            tint: app.avatarColor
            override: ed.preview
        }

        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: 6
            Tab { key: "initials"; label: "Inicial"; iconName: "user" }
            Tab { key: "emoji"; label: "Emoji"; iconName: "smile" }
            Tab { key: "icon"; label: "Icono"; iconName: "cat" }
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
                model: avatars.icons
                delegate: Rectangle {
                    required property string modelData
                    width: 40; height: 40; radius: 20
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
            IconButton {
                icon_: "image"
                text: "Elegir otra foto…"
                onClicked: photoPicker.open()
            }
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
                Rectangle {  // automático (según tu identidad)
                    width: 28; height: 28; radius: 14
                    color: app.avatarColor
                    border.width: ed.color === "" ? 3 : 0; border.color: Theme.text
                    Text { anchors.centerIn: parent; text: "A"; color: "white"; font.pixelSize: 11; font.weight: Font.Bold }
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: ed.color = "" }
                    ToolTip.visible: autoMa.hovered; ToolTip.text: "Automático"
                    HoverHandler { id: autoMa }
                }
                Repeater {
                    model: avatars.palette
                    delegate: Rectangle {
                        required property string modelData
                        width: 28; height: 28; radius: 14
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
                text: "Guardar"
                primary: true
                icon_: "check"
                onClicked: {
                    avatars.setMine(JSON.stringify({ type: ed.type, color: ed.color, emoji: ed.emoji, icon: ed.icon }))
                    ed.close()
                }
            }
        }
    }

    FileDialog {
        id: photoPicker
        title: "Elegir foto de perfil"
        nameFilters: ["Imágenes (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"]
        onAccepted: { avatars.setPhoto(selectedFile.toString()); ed.type = "photo" }
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Crear o editar una sala.
Popup {
    id: pop
    property bool editing: false
    property string roomId: ""
    property string parentId: ""
    property string parentName: ""
    property var banned: []

    function create(parent_, parentName_) {
        editing = false; roomId = ""; parentId = parent_ || ""; parentName = parentName_ || ""
        nameField.text = ""; topicField.text = ""; maxSpin.value = 0; pwField.text = ""; removePw.checked = false
        hadPassword = false; banned = []; iconSpec = ""
        open(); nameField.forceActiveFocus()
    }
    function edit(id) {
        const info = rooms.roomInfo(id)
        if (!info.id) return
        editing = true; roomId = id; parentId = ""; parentName = ""
        nameField.text = info.name; topicField.text = info.topic; maxSpin.value = info.maxUsers
        pwField.text = ""; removePw.checked = false; hadPassword = info.locked; banned = info.banned
        iconSpec = info.icon
        open(); nameField.forceActiveFocus()
    }
    property bool hadPassword: false
    property string iconSpec: ""   // JSON del icono elegido ("" = el de por defecto)

    anchors.centerIn: Overlay.overlay
    width: 420
    modal: true
    padding: 24
    background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
    Overlay.modal: Rectangle { color: "#99000000" }

    component Label_: Text { color: Theme.textMuted; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 0.8 }

    contentItem: ColumnLayout {
        spacing: 10
        Text {
            text: pop.editing ? "Editar sala" : (pop.parentId ? "Nueva subsala en «" + pop.parentName + "»" : "Nueva sala")
            color: Theme.text; font.pixelSize: 18; font.weight: Font.Bold
            Layout.fillWidth: true; elide: Text.ElideRight
        }
        Label_ { text: "ICONO Y NOMBRE"; Layout.topMargin: 4 }
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Rectangle {   // el icono: pulsar para cambiarlo
                id: iconBtn
                objectName: "roomIconButton"
                Layout.preferredWidth: 40; Layout.preferredHeight: 40
                radius: 12
                color: iconMa.containsMouse ? Theme.surfaceHover : Theme.surfaceAlt
                border.color: Theme.border
                RoomIcon {
                    anchors.centerIn: parent
                    size: pop.iconSpec !== "" ? 40 : 24
                    override: (avatars.revision, rooms.iconLook(pop.iconSpec))
                }
                MouseArea { id: iconMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: iconPicker.openWith(pop.iconSpec) }
                ToolTip.visible: iconMa.containsMouse
                ToolTip.delay: 400
                ToolTip.text: pop.iconSpec !== "" ? "Cambiar el icono de la sala" : "Poner un icono: emoji, icono o foto"
            }
            ThemedField { id: nameField; Layout.fillWidth: true; maximumLength: 40; placeholderText: "Ej. Partidas, Estudio, Música…" }
        }
        Text {
            visible: pop.iconSpec !== ""
            text: "Quitar el icono"
            color: quitMa.containsMouse ? Theme.text : Theme.textMuted
            font.pixelSize: 11; font.underline: true
            MouseArea { id: quitMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: pop.iconSpec = "" }
        }
        Label_ { text: "TEMA (OPCIONAL)" }
        ThemedField { id: topicField; Layout.fillWidth: true; maximumLength: 200; placeholderText: "De qué va la sala" }

        RowLayout {
            spacing: 10
            Label_ { text: "LÍMITE DE PERSONAS" }
            Item { Layout.fillWidth: true }
            SpinBox {
                id: maxSpin
                from: 0; to: 500
                editable: true
                textFromValue: (v) => v === 0 ? "Sin límite" : String(v)
                valueFromText: (t) => t === "Sin límite" ? 0 : parseInt(t) || 0
                contentItem: TextInput {
                    text: maxSpin.textFromValue(maxSpin.value)
                    color: Theme.text; font.pixelSize: 13
                    horizontalAlignment: Qt.AlignHCenter; verticalAlignment: Qt.AlignVCenter
                    readOnly: !maxSpin.editable
                    validator: maxSpin.validator
                }
                background: Rectangle { implicitWidth: 130; implicitHeight: 34; radius: Theme.radius; color: Theme.surfaceAlt; border.color: Theme.border }
            }
        }

        Label_ { text: pop.editing && pop.hadPassword ? "NUEVA CONTRASEÑA (VACÍO = NO CAMBIAR)" : "CONTRASEÑA (OPCIONAL)" }
        ThemedField { id: pwField; Layout.fillWidth: true; echoMode: TextInput.Password; enabled: !removePw.checked; placeholderText: "Sin contraseña = sala abierta" }
        CheckBox {
            id: removePw
            visible: pop.editing && pop.hadPassword
            text: "Quitar la contraseña"
            contentItem: Text { leftPadding: removePw.indicator.width + 6; text: removePw.text; color: Theme.text; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
        }
        Text {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            visible: pwField.text.length > 0 || (pop.editing && pop.hadPassword)
            text: "El chat y la voz de la sala se cifran con una clave derivada de la contraseña: sin ella no se puede leer ni escuchar nada." + (pop.editing ? " Al cambiarla, quien esté dentro tendrá que volver a entrar." : "")
            color: Theme.textFaint; font.pixelSize: 11
        }

        ColumnLayout {
            visible: pop.editing && pop.banned.length > 0
            Layout.fillWidth: true
            spacing: 6
            Label_ { text: "VETADOS"; Layout.topMargin: 6 }
            Repeater {
                model: pop.banned
                RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Text { text: modelData.name; color: Theme.text; font.pixelSize: 13; Layout.fillWidth: true }
                    IconButton {
                        text: "Quitar veto"; implicitHeight: 30
                        onClicked: {
                            rooms.setBanned(pop.roomId, modelData.peerId, false)
                            pop.banned = pop.banned.filter(b => b.peerId !== modelData.peerId)
                        }
                    }
                }
            }
        }

        RowLayout {
            Layout.alignment: Qt.AlignRight
            Layout.topMargin: 8
            spacing: 8
            IconButton { text: "Cancelar"; onClicked: pop.close() }
            IconButton {
                text: pop.editing ? "Guardar" : "Crear sala"
                primary: true
                enabled: nameField.text.trim().length > 0 && !rooms.busy
                onClicked: {
                    if (pop.editing)
                        rooms.updateRoom(pop.roomId, nameField.text, topicField.text, maxSpin.value, pwField.text, removePw.checked, pop.iconSpec)
                    else
                        rooms.createRoom(nameField.text, pop.parentId, topicField.text, maxSpin.value, pwField.text, pop.iconSpec)
                    pop.close()
                }
            }
        }
    }

    RoomIconPicker {
        id: iconPicker
        objectName: "roomIconPicker"
        onPicked: (spec) => pop.iconSpec = spec
    }
}

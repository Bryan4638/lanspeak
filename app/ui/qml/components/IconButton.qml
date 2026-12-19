import QtQuick
import QtQuick.Controls

// Botón de acción con texto + icono (nombre Lucide en `icon_`), estilo "pill".
AbstractButton {
    id: control
    property string icon_: ""
    property string tip: ""
    property bool primary: false
    implicitHeight: 40
    implicitWidth: text === "" ? implicitHeight : row.implicitWidth + 32
    hoverEnabled: true

    ToolTip.visible: hovered && tip !== ""
    ToolTip.text: tip
    ToolTip.delay: 400

    background: Rectangle {
        radius: height / 2
        color: !control.enabled ? Theme.surfaceAlt
             : control.primary ? (control.pressed ? Qt.darker(Theme.accent, 1.2) : control.hovered ? Qt.lighter(Theme.accent, 1.1) : Theme.accent)
             : (control.pressed ? Theme.border : control.hovered ? Theme.surfaceHover : Theme.surfaceAlt)
        border.color: control.primary ? "transparent" : Theme.border
        Behavior on color { ColorAnimation { duration: 120 } }
    }
    contentItem: Item {
        Row {
            id: row
            anchors.centerIn: parent
            spacing: 8
            Icon {
                name: control.icon_
                size: 16
                color: control.primary ? "white" : control.enabled ? Theme.text : Theme.textFaint
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                visible: text !== ""
                text: control.text
                color: control.enabled ? Theme.text : Theme.textFaint
                font.pixelSize: 14; font.family: Theme.font; font.weight: Font.Medium
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }
}

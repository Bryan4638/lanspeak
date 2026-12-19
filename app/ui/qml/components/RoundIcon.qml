import QtQuick
import QtQuick.Controls

// Botón circular con icono (nombre Lucide en `glyph`). `danger` = rojo, `active` = resaltado (p. ej. muteado).
AbstractButton {
    id: b
    property string glyph: ""
    property string tip: ""
    property bool danger: false
    property bool active: false
    property bool positive: false
    property bool lit: false  // encendido (cámara/pantalla activas)
    property int size: 44
    implicitWidth: size; implicitHeight: size
    hoverEnabled: true
    ToolTip.visible: hovered && tip !== ""
    ToolTip.text: tip
    ToolTip.delay: 400

    background: Rectangle {
        radius: width / 2
        color: b.danger ? (b.pressed ? "#C93C3C" : b.hovered ? "#FF7070" : Theme.busy)
             : b.positive ? (b.pressed ? "#2BB56B" : b.hovered ? "#5BE89A" : Theme.online)
             : b.active ? (b.hovered ? "#FF7A7A" : "#5A2A2E")
             : b.lit ? (b.pressed ? "#5A3FE0" : b.hovered ? "#9179FF" : Theme.accent)
             : (b.pressed ? Theme.border : b.hovered ? Theme.surfaceHover : Theme.surfaceAlt)
        border.width: (b.danger || b.positive || b.lit) ? 0 : 1
        border.color: b.active ? Theme.busy : Theme.border
        Behavior on color { ColorAnimation { duration: 120 } }
    }
    property color iconColor: (b.danger || b.positive || b.lit) ? "white"
                              : b.active ? (b.hovered ? "white" : "#FF9494")
                              : Theme.text
    contentItem: Item {
        Icon {
            anchors.centerIn: parent
            name: b.glyph
            size: Math.round(b.size * 0.42)
            color: b.iconColor
            opacity: b.enabled ? 1 : 0.4
        }
    }
}

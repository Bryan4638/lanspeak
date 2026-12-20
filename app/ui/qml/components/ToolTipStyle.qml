import QtQuick
import QtQuick.Controls

// Da el estilo de la app al tooltip compartido de Qt Quick (el que usan todos los
// `ToolTip.text: …`): esquinas redondeadas, colores del tema, sombra y fundido.
// Se pone una vez en Main.qml.
Item {
    id: st
    visible: false

    Component {
        id: bgC
        Item {
            // sombra suave en capas + tarjeta
            Repeater {
                model: 3
                Rectangle {
                    required property int index
                    anchors.fill: card
                    anchors.margins: -(index + 1) * 2
                    anchors.topMargin: -(index + 1) * 2 + 2
                    radius: card.radius + (index + 1) * 2
                    color: "transparent"
                    border.width: 2
                    border.color: Qt.rgba(0, 0, 0, 0.16 - index * 0.05)
                }
            }
            Rectangle {
                id: card
                anchors.fill: parent
                radius: 9
                color: "#232836"
                border.color: "#343B4C"
                border.width: 1
            }
        }
    }
    Component {
        id: textC
        Text {
            property var tip
            text: tip ? tip.text : ""
            color: Theme.text
            font.family: Theme.font
            font.pixelSize: 12
            wrapMode: Text.Wrap
            lineHeight: 1.1
        }
    }
    Component {
        id: enterC
        Transition {
            ParallelAnimation {
                NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 140; easing.type: Easing.OutCubic }
                NumberAnimation { property: "scale"; from: 0.94; to: 1; duration: 140; easing.type: Easing.OutCubic }
            }
        }
    }
    Component {
        id: exitC
        Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 90 } }
    }

    Component.onCompleted: {
        const t = ToolTip.toolTip
        t.background = bgC.createObject(st)  // Qt lo mete dentro del tooltip
        // El contenido, en cambio, Qt solo lo recoloca si no tiene padre: lo movemos a mano
        // dentro del tooltip (si se quedara en `st`, que está oculto, el texto no se vería).
        // El padre QObject sigue siendo `st`, así el recolector de JS no lo borra.
        const text = textC.createObject(st, { tip: t })
        t.contentItem = text
        text.parent = t.background.parent
        t.leftPadding = 10; t.rightPadding = 10; t.topPadding = 6; t.bottomPadding = 7
        t.margins = 8
        t.enter = enterC.createObject(t)
        t.exit = exitC.createObject(t)
        t.delay = 450
    }
}

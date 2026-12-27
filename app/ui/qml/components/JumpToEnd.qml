import QtQuick

// Botón flotante «ir al final» de una lista de mensajes. Aparece al subir por la
// conversación y, al pulsarlo, vuelve al último mensaje.
RoundIcon {
    id: jb
    property ListView view: null
    // cuánto falta para llegar al final (px)
    readonly property real away: view ? view.contentHeight - (view.contentY - view.originY) - view.height : 0
    readonly property bool shown: view !== null && view.count > 0 && away > 160

    size: 38
    glyph: "chevron-down"
    tip: "Ir al final"
    opacity: shown ? 1 : 0
    visible: opacity > 0
    scale: shown ? 1 : 0.8
    Behavior on opacity { NumberAnimation { duration: 120 } }
    Behavior on scale { NumberAnimation { duration: 120; easing.type: Easing.OutCubic } }

    onClicked: {
        view.positionViewAtEnd()
        Qt.callLater(view.positionViewAtEnd)   // las alturas se estiman: a la segunda llega al final exacto
    }
}

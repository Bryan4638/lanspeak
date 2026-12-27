import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Ventana propia, sin marco y siempre encima: el toque sale en el centro de la
// pantalla aunque LanSpeak esté minimizado o detrás de otras aplicaciones.
Window {
    id: pw
    property var anchorWindow            // ventana principal: se usa su pantalla
    property var queue: []               // toques pendientes [{peerId, name, color, text, time}]
    readonly property var current: queue.length > 0 ? queue[0] : null
    signal replyRequested(string peerId)

    width: 460
    height: card.implicitHeight + 48
    color: "transparent"
    // En Windows/Linux «Tool» evita una entrada extra en la barra de tareas; en macOS
    // ocultaría la ventana al no estar LanSpeak activo.
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | (Qt.platform.os === "osx" ? Qt.Window : Qt.Tool)
    title: "Toque"
    visible: false

    function push(peerId, name, tint, text, time) {
        const q = queue.slice()
        q.push({ peerId: peerId, name: name, color: tint, text: text, time: time })
        queue = q
        // En macOS raise() activa LanSpeak entero y, con la ventana principal oculta, la
        // abriría; la emergente ya queda encima de todo por ser «siempre visible».
        const lift = Qt.platform.os !== "osx"
        if (!visible) {
            placeNew()
            show()
            if (lift) raise()
            enter.restart()
        } else {
            if (lift) raise()
            bump.restart()
        }
    }
    function next() {
        queue = queue.slice(1)
        if (queue.length === 0) hide()
        else enter.restart()
    }

    // Colocar según Ajustes › Ventanas emergentes (centro o una esquina). Si hay
    // otras emergentes visibles, se apila a continuación (stack en Main.qml).
    property var stack: null
    readonly property int cardHeight: height - 48
    readonly property int cardY: y + 24
    // prev: la emergente anterior de la pila (o null si es la primera)
    function place(prev) {
        if (anchorWindow && anchorWindow.screen) screen = anchorWindow.screen
        const shadow = 24, gap = 12
        const p = notifier.popupPlace(screen.name, width - 2 * shadow, cardHeight)
        x = p.x - shadow
        if (!prev) y = p.y - shadow
        else if (notifier.popupPosition.startsWith("bottom")) y = prev.cardY - gap - cardHeight - shadow
        else y = prev.cardY + prev.cardHeight + gap - shadow
    }
    function placeNew() { place(stack ? stack.lastExcept(pw) : null) }
    onVisibleChanged: if (stack) visible ? stack.add(pw) : stack.remove(pw)
    // Si cambia el tamaño (llegan más toques), recolocar toda la pila
    onHeightChanged: if (visible && stack) stack.relayout()

    Item {
        id: stage
        anchors.fill: parent
        anchors.margins: 24
        transformOrigin: Item.Center

        ParallelAnimation {
            id: enter
            NumberAnimation { target: stage; property: "scale"; from: 0.86; to: 1; duration: 260; easing.type: Easing.OutBack }
            NumberAnimation { target: stage; property: "opacity"; from: 0; to: 1; duration: 160 }
        }
        SequentialAnimation {
            id: bump
            NumberAnimation { target: stage; property: "scale"; to: 1.04; duration: 90 }
            NumberAnimation { target: stage; property: "scale"; to: 1; duration: 140; easing.type: Easing.OutCubic }
        }

        // Sombra suave (capas, sin efectos gráficos extra)
        Repeater {
            model: 4
            Rectangle {
                required property int index
                anchors.fill: card
                anchors.margins: -(index + 1) * 4
                radius: card.radius + (index + 1) * 4
                color: "transparent"
                border.width: 4
                border.color: Qt.rgba(0, 0, 0, 0.10 - index * 0.022)
            }
        }

        Rectangle {
            id: card
            anchors.fill: parent
            implicitHeight: col.implicitHeight + 44
            radius: 20
            color: Theme.surface
            border.color: Theme.accent
            border.width: 1.5
            gradient: Gradient {
                GradientStop { position: 0; color: "#221C44" }
                GradientStop { position: 0.55; color: Theme.surface }
            }

            ColumnLayout {
                id: col
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 22
                spacing: 14

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    Item {
                        Layout.preferredWidth: 52; Layout.preferredHeight: 52
                        Avatar {
                            anchors.centerIn: parent
                            size: 48
                            name: pw.current ? pw.current.name : ""
                            tint: pw.current ? pw.current.color : Theme.accent
                            peerId: pw.current ? pw.current.peerId : ""
                        }
                        Rectangle {  // campanita sobre el avatar
                            anchors.right: parent.right; anchors.bottom: parent.bottom
                            anchors.rightMargin: -4; anchors.bottomMargin: -4
                            width: 24; height: 24; radius: 12
                            color: Theme.accent
                            border.color: Theme.surface; border.width: 2
                            Icon { anchors.centerIn: parent; name: "bell-ring"; size: 13; color: "white" }
                            SequentialAnimation on rotation {
                                running: pw.visible
                                loops: 2
                                NumberAnimation { to: 18; duration: 80 }
                                NumberAnimation { to: -18; duration: 120 }
                                NumberAnimation { to: 10; duration: 100 }
                                NumberAnimation { to: 0; duration: 90 }
                                PauseAnimation { duration: 700 }
                            }
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: (pw.current ? pw.current.name : "") + " te ha dado un toque"
                            color: Theme.text; font.pixelSize: 16; font.weight: Font.Bold
                            elide: Text.ElideRight
                        }
                        Text {
                            text: (pw.current ? pw.current.time : "")
                                  + (pw.queue.length > 1 ? "  ·  " + (pw.queue.length - 1) + " más" : "")
                            color: Theme.textMuted; font.pixelSize: 12
                        }
                    }
                }

                Text {
                    visible: pw.current !== null && pw.current.text !== ""
                    Layout.fillWidth: true
                    text: pw.current ? pw.current.text : ""
                    color: Theme.text
                    font.pixelSize: 18
                    wrapMode: Text.WordWrap
                    lineHeight: 1.15
                }

                RowLayout {
                    Layout.fillWidth: true
                    Layout.topMargin: 4
                    spacing: 10
                    Item { Layout.fillWidth: true }
                    IconButton {
                        text: pw.queue.length > 1 ? "Siguiente" : "Cerrar"
                        onClicked: pw.next()
                    }
                    IconButton {
                        primary: true
                        icon_: "message-circle"
                        text: "Responder"
                        onClicked: {
                            const id = pw.current ? pw.current.peerId : ""
                            pw.next()
                            if (id !== "") pw.replyRequested(id)
                        }
                    }
                }
            }
        }
    }
}

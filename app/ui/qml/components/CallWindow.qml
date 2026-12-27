import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Llamada entrante con LanSpeak minimizado o en segundo plano: ventana propia,
// sin marco y siempre encima, en el centro de la pantalla (como la del toque).
Window {
    id: cw
    property var anchorWindow             // ventana principal: se usa su pantalla
    property bool wanted: false           // la decide Main.qml
    signal answered()                     // se contestó desde aquí

    width: 400
    height: card.implicitHeight + 48
    color: "transparent"
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | (Qt.platform.os === "osx" ? Qt.Window : Qt.Tool)
    title: "Llamada entrante"
    visible: false

    onWantedChanged: {
        if (wanted) {
            placeNew()
            // Aparece sin activarse: no le quita el teclado a la app en la que estés. En
            // macOS ni raise(): activa LanSpeak entero, y con la ventana principal oculta la
            // abriría (ya queda encima de todo por ser «siempre visible»).
            show()
            if (Qt.platform.os !== "osx") raise()
            enter.restart()
        } else {
            hide()
        }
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
    function placeNew() { place(stack ? stack.lastExcept(cw) : null) }
    onVisibleChanged: if (stack) visible ? stack.add(cw) : stack.remove(cw)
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

        Repeater {  // sombra suave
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
            implicitHeight: col.implicitHeight + 48
            radius: 22
            border.color: Theme.online
            border.width: 1.5
            gradient: Gradient {
                GradientStop { position: 0; color: "#14302A" }
                GradientStop { position: 0.6; color: Theme.surface }
            }

            // Arrastrar la ventana desde cualquier zona libre
            MouseArea {
                anchors.fill: parent
                onPressed: cw.startSystemMove()
            }

            ColumnLayout {
                id: col
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 24
                spacing: 10

                Row {
                    Layout.alignment: Qt.AlignHCenter
                    spacing: 6
                    Icon { name: "phone"; size: 13; color: Theme.online; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: "LLAMADA ENTRANTE · LANSPEAK"; color: Theme.online; font.pixelSize: 11
                           font.weight: Font.DemiBold; font.letterSpacing: 0.8 }
                }

                Item {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.topMargin: 4
                    implicitWidth: 120; implicitHeight: 120
                    Repeater {
                        model: 2
                        Rectangle {
                            required property int index
                            anchors.centerIn: parent
                            width: 120; height: 120; radius: 60
                            color: "transparent"; border.color: Theme.online; border.width: 2
                            scale: 0.6; opacity: 0
                            SequentialAnimation on scale {
                                running: cw.visible; loops: Animation.Infinite
                                PauseAnimation { duration: index * 700 }
                                NumberAnimation { from: 0.6; to: 1.1; duration: 1400; easing.type: Easing.OutCubic }
                            }
                            SequentialAnimation on opacity {
                                running: cw.visible; loops: Animation.Infinite
                                PauseAnimation { duration: index * 700 }
                                NumberAnimation { from: 0.9; to: 0; duration: 1400 }
                            }
                        }
                    }
                    Avatar { anchors.centerIn: parent; size: 76; name: voice.callPeerName; tint: voice.callPeerColor; peerId: voice.callPeerId }
                }

                Text {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.maximumWidth: col.width
                    text: voice.callPeerName
                    color: Theme.text; font.pixelSize: 21; font.weight: Font.Bold
                    elide: Text.ElideRight
                }
                Text {
                    Layout.alignment: Qt.AlignHCenter
                    text: "te está llamando…"
                    color: Theme.textMuted; font.pixelSize: 13
                }

                RowLayout {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.topMargin: 12
                    spacing: 48
                    ColumnLayout {
                        spacing: 6
                        RoundIcon { Layout.alignment: Qt.AlignHCenter; size: 58; glyph: "phone-off"; danger: true
                                    onClicked: voice.reject() }
                        Text { Layout.alignment: Qt.AlignHCenter; text: "Rechazar"; color: Theme.textMuted; font.pixelSize: 12 }
                    }
                    ColumnLayout {
                        spacing: 6
                        RoundIcon { Layout.alignment: Qt.AlignHCenter; size: 58; glyph: "phone"; positive: true
                                    onClicked: { voice.accept(); cw.answered() } }
                        Text { Layout.alignment: Qt.AlignHCenter; text: "Contestar"; color: Theme.textMuted; font.pixelSize: 12 }
                    }
                }
            }
        }
    }
}

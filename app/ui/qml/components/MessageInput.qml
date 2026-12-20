import QtQuick
import QtQuick.Controls

// Barra de escritura común del chat privado y de la sala:
// [clip] [texto…] [enviar]. FocusScope: forceActiveFocus() da el foco al texto.
FocusScope {
    id: mi
    property string placeholder: "Escribe un mensaje…"
    property bool attachEnabled: true
    property string attachTip: "Adjuntar archivo (o arrástralo aquí)"
    property alias text: area.text
    readonly property bool inputFocused: area.activeFocus
    signal submitted(string text)
    signal attachRequested()
    signal typing()

    implicitHeight: Math.min(160, area.implicitHeight + 32)

    Rectangle {
        anchors.fill: parent
        anchors.margins: 12
        anchors.topMargin: 4
        radius: 22
        color: Theme.surface
        border.color: area.activeFocus ? Theme.accent : Theme.border
        Behavior on border.color { ColorAnimation { duration: 150 } }

        // Adjuntar
        RoundButton {
            id: attachBtn
            anchors.left: parent.left; anchors.leftMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            width: 34; height: 34
            enabled: mi.attachEnabled
            focusPolicy: Qt.NoFocus
            onClicked: mi.attachRequested()
            background: Rectangle {
                radius: 17
                color: attachBtn.hovered && attachBtn.enabled ? Theme.surfaceHover : "transparent"
                Behavior on color { ColorAnimation { duration: 120 } }
            }
            contentItem: Item {
                Icon { anchors.centerIn: parent; name: "paperclip"; size: 18
                       color: attachBtn.enabled ? (attachBtn.hovered ? Theme.text : Theme.textMuted) : Theme.textFaint }
            }
            ToolTip.visible: hovered
            ToolTip.delay: 500
            ToolTip.text: mi.attachTip
        }

        ScrollView {
            anchors.left: attachBtn.right; anchors.leftMargin: 0
            anchors.right: sendBtn.left; anchors.rightMargin: 4
            anchors.top: parent.top; anchors.bottom: parent.bottom

            TextArea {
                id: area
                focus: true
                placeholderText: mi.placeholder
                placeholderTextColor: Theme.textFaint
                color: Theme.text
                font.pixelSize: 14
                wrapMode: TextArea.Wrap
                background: null
                topPadding: 10; bottomPadding: 10
                leftPadding: 4
                selectByMouse: true

                function submit() {
                    if (text.trim().length === 0) return
                    mi.submitted(text)
                    text = ""
                }
                // Enter envía; Shift+Enter hace salto de línea
                Keys.onReturnPressed: (event) => {
                    if (event.modifiers & Qt.ShiftModifier) event.accepted = false
                    else submit()
                }
                Keys.onEnterPressed: (event) => submit()
                onTextChanged: if (text.length > 0) mi.typing()
            }
        }

        RoundButton {
            id: sendBtn
            anchors.right: parent.right; anchors.rightMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            width: 34; height: 34
            enabled: area.text.trim().length > 0
            focusPolicy: Qt.NoFocus
            onClicked: area.submit()
            background: Rectangle {
                radius: 17
                color: sendBtn.enabled ? (sendBtn.pressed ? Qt.darker(Theme.accent, 1.2) : Theme.accent) : Theme.surfaceAlt
                Behavior on color { ColorAnimation { duration: 120 } }
            }
            contentItem: Item {
                Icon { anchors.centerIn: parent; name: "send-horizontal"; size: 17; color: sendBtn.enabled ? "white" : Theme.textFaint }
            }
        }
    }
}

import QtQuick
import QtQuick.Controls

// Fila del árbol: sala, usuario o cabecera de sección.
ItemDelegate {
    id: d
    required property string kind
    required property int depth
    required property string roomId
    required property string peerId
    required property string name
    required property string subtitle
    required property string color
    required property string status
    required property bool connected
    required property bool speaking
    required property bool muted
    required property bool deafened
    required property bool locked
    required property bool mine
    required property int count
    required property string role
    required property int unread
    required property int latency
    readonly property int latLevel: Theme.latencyLevel(latency)
    property bool selected: false
    property bool compact: false   // barra lateral plegada: solo iconos y avatares

    signal activated()        // doble clic (sala: entrar)
    signal menuRequested()    // clic derecho

    height: compact ? (kind === "section" ? 13 : kind === "room" ? 36 : 38)
                    : (kind === "section" ? 34 : kind === "room" ? 34 : 30)
    hoverEnabled: kind !== "section"
    padding: 0

    background: Rectangle {
        visible: d.kind !== "section"
        anchors.fill: parent
        anchors.leftMargin: 6; anchors.rightMargin: 6
        radius: 6
        color: d.selected ? Theme.accentSoft : d.hovered ? Theme.surfaceHover : "transparent"
    }

    TapHandler { acceptedButtons: Qt.RightButton; onTapped: d.menuRequested() }
    onDoubleClicked: d.activated()

    ToolTip.visible: compact && hovered && kind !== "section"
    ToolTip.text: kind === "room" ? name + (count > 0 ? " (" + count + ")" : "")
                  : name + (mine ? " (tú)" : "") + (!connected && subtitle !== "" ? " · " + subtitle : "")
                    + (unread > 0 ? " · " + unread + " sin leer" : "")
                    + (latLevel > 0 ? " · " + latency + " ms" : "")

    contentItem: Item {
      // =============================================== modo compacto
      Item {
        anchors.fill: parent
        visible: d.compact
        Rectangle {  // separador de sección
            visible: d.kind === "section"
            anchors.centerIn: parent
            width: 28; height: 1; color: Theme.border
        }
        Icon {
            visible: d.kind === "room"
            anchors.centerIn: parent
            name: d.locked ? "lock" : (d.mine ? "volume-2" : "volume-1")
            size: 17
            color: d.mine ? Theme.accent : Theme.textMuted
        }
        Item {
            visible: d.kind === "user"
            anchors.centerIn: parent
            width: 30; height: 30
            Rectangle {
                anchors.centerIn: parent
                width: 32; height: 32; radius: 16
                color: "transparent"
                border.width: 2
                border.color: d.latLevel === 2 ? Theme.busy : Theme.online
                visible: d.speaking || d.latLevel === 2
            }
            Avatar {
                anchors.centerIn: parent
                size: 26
                name: d.name
                tint: d.color
                peerId: d.peerId
                status: d.kind === "user" && d.roomId === "" && d.connected ? d.status : ""
                opacity: d.connected ? 1 : 0.4
            }
            Rectangle {
                visible: d.unread > 0
                anchors.right: parent.right; anchors.top: parent.top
                anchors.rightMargin: -5; anchors.topMargin: -4
                height: 15; radius: 7.5
                width: Math.max(15, cu.implicitWidth + 7)
                color: Theme.accent
                border.color: Theme.surface; border.width: 1.5
                Text { id: cu; anchors.centerIn: parent; text: d.unread > 99 ? "99+" : d.unread; color: "white"; font.pixelSize: 9; font.weight: Font.Bold }
            }
        }
      }

      // =============================================== modo normal
      Item {
        anchors.fill: parent
        visible: !d.compact
        // ---- Cabecera de sección
        Text {
            visible: d.kind === "section"
            x: 16; anchors.bottom: parent.bottom; anchors.bottomMargin: 6
            text: d.name + " — " + d.count
            color: Theme.textFaint
            font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 1.1
        }

        // ---- Sala
        Row {
            visible: d.kind === "room"
            x: 14 + d.depth * 18
            anchors.verticalCenter: parent.verticalCenter
            spacing: 7
            Icon {
                name: d.locked ? "lock" : (d.mine ? "volume-2" : "volume-1")
                size: 15
                color: d.mine ? Theme.accent : Theme.textMuted
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: d.name
                color: d.mine ? Theme.accent : Theme.text
                font.pixelSize: 13; font.weight: d.mine ? Font.Bold : Font.DemiBold
                anchors.verticalCenter: parent.verticalCenter
                elide: Text.ElideRight
                width: Math.min(implicitWidth, d.width - 110 - d.depth * 18)
            }
            Text {
                visible: d.status !== "" || d.count > 0
                text: d.status !== "" ? "(" + d.status + ")" : "(" + d.count + ")"
                color: Theme.textFaint; font.pixelSize: 11
                anchors.verticalCenter: parent.verticalCenter
            }
        }

        // ---- Usuario
        Item {
            visible: d.kind === "user"
            anchors.fill: parent
            Rectangle {  // anillo "hablando"
                id: ring
                x: 14 + d.depth * 18 + 6
                anchors.verticalCenter: parent.verticalCenter
                width: 26; height: 26; radius: 13
                color: "transparent"
                border.width: 2
                border.color: Theme.online
                opacity: d.speaking ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: 100 } }
            }
            Avatar {
                id: av
                anchors.centerIn: ring
                size: 20
                name: d.name
                tint: d.color
                peerId: d.peerId
                opacity: d.connected ? 1 : 0.4
            }
            Text {
                id: nameText
                anchors.left: ring.right; anchors.leftMargin: 8
                anchors.verticalCenter: parent.verticalCenter
                text: d.name + (d.mine ? " (tú)" : "")
                color: !d.connected ? Theme.textFaint : d.latLevel === 2 ? Theme.busy : Theme.text
                font.pixelSize: 13
                elide: Text.ElideRight
                width: Math.min(implicitWidth, d.width - x - 70)
            }
            Text {  // desconectado: «últ. vez …»
                visible: d.kind === "user" && !d.connected && d.subtitle !== ""
                anchors.right: parent.right; anchors.rightMargin: d.unread > 0 ? 44 : 16
                anchors.verticalCenter: parent.verticalCenter
                text: d.subtitle.replace("últ. vez ", "")
                color: Theme.textFaint; font.pixelSize: 11
                width: Math.min(implicitWidth, d.width - nameText.x - nameText.width - 30)
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignRight
            }
            Row {
                anchors.left: nameText.right; anchors.leftMargin: 6
                anchors.verticalCenter: parent.verticalCenter
                spacing: 3
                Icon { visible: d.role === "owner"; name: "crown"; size: 13; color: "#F5C451"; anchors.verticalCenter: parent.verticalCenter }
                Icon { visible: d.role === "admin"; name: "star"; size: 13; color: "#F5C451"; anchors.verticalCenter: parent.verticalCenter }
                Icon { visible: d.muted && !d.deafened; name: "mic-off"; size: 13; color: Theme.busy; anchors.verticalCenter: parent.verticalCenter }
                Icon { visible: d.deafened; name: "headphone-off"; size: 13; color: Theme.busy; anchors.verticalCenter: parent.verticalCenter }
                Icon {  // latencia alta: ámbar / rojo
                    id: latIcon
                    visible: d.kind === "user" && !d.mine && d.connected && d.latLevel > 0
                    name: "triangle-alert"
                    size: 13; color: Theme.latencyColor(d.latency); anchors.verticalCenter: parent.verticalCenter
                    MouseArea { id: latMa; anchors.fill: parent; anchors.margins: -3; hoverEnabled: true }
                    ToolTip.visible: latMa.containsMouse
                    ToolTip.text: (d.latLevel === 2 ? "Latencia muy alta: " : "Latencia alta: ") + d.latency + " ms"
                }
                Icon {  // colega silenciado por mí
                    visible: d.kind === "user" && !d.mine && (sounds.mutedRevision, sounds.isMuted(d.peerId))
                    name: "bell-off"; size: 12; color: Theme.textFaint; anchors.verticalCenter: parent.verticalCenter
                }
                StatusDot {
                    visible: d.roomId === "" && d.connected
                    status: d.status; size: 8; border.width: 0
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
            Rectangle {
                visible: d.unread > 0
                anchors.right: parent.right; anchors.rightMargin: 16
                anchors.verticalCenter: parent.verticalCenter
                height: 18; radius: 9
                width: Math.max(18, unreadText.implicitWidth + 10)
                color: Theme.accent
                Text { id: unreadText; anchors.centerIn: parent; text: d.unread; color: "white"; font.pixelSize: 10; font.weight: Font.Bold }
            }
        }
      }
    }
}

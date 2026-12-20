import QtQuick
import QtQuick.Controls

// Info de un mensaje propio: a quién se entregó, quién lo vio y quién descargó el archivo (con la hora).
Popup {
    id: ip
    anchors.centerIn: Overlay.overlay
    width: 380
    modal: true
    padding: 20
    background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
    Overlay.modal: Rectangle { color: "#99000000" }

    property string mid: ""
    property bool room: false
    property var info: ({})
    readonly property var people: info.people || []
    readonly property var seen: people.filter(p => p.read !== "")
    readonly property var delivered: people.filter(p => p.read === "" && p.delivered !== "")
    readonly property var waiting: people.filter(p => p.delivered === "")
    readonly property var downloads: people.filter(p => p.downloaded !== "")

    function openFor(mid, room) {
        ip.mid = mid; ip.room = room
        ip.info = app.messageInfo(mid, room)
        open()
    }
    // Se actualiza en vivo mientras está abierta
    Timer { interval: 1500; repeat: true; running: ip.opened; onTriggered: ip.info = app.messageInfo(ip.mid, ip.room) }

    component Section: Column {
        id: sec
        property string title
        property string icon_
        property color tint: Theme.textMuted
        property var rows: []
        property string field: ""
        property string empty: ""
        width: parent.width
        spacing: 6
        visible: rows.length > 0 || empty !== ""
        Row {
            spacing: 6
            Icon { name: sec.icon_; size: 14; color: sec.tint; anchors.verticalCenter: parent.verticalCenter }
            Text { text: sec.title + (sec.rows.length ? " · " + sec.rows.length : ""); color: Theme.textMuted
                   font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 0.6 }
        }
        Text { visible: sec.rows.length === 0; text: sec.empty; color: Theme.textFaint; font.pixelSize: 12; leftPadding: 20 }
        Repeater {
            model: sec.rows
            delegate: Item {
                required property var modelData
                width: sec.width; height: 30
                Avatar { id: a; size: 24; anchors.verticalCenter: parent.verticalCenter; x: 2
                         name: modelData.name; tint: modelData.color; peerId: modelData.peerId }
                Text { anchors.left: a.right; anchors.leftMargin: 10; anchors.right: t.left; anchors.rightMargin: 8
                       anchors.verticalCenter: parent.verticalCenter
                       text: modelData.name; color: Theme.text; font.pixelSize: 13; elide: Text.ElideRight }
                Text { id: t; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                       text: sec.field ? modelData[sec.field] : ""; color: Theme.textMuted; font.pixelSize: 12 }
            }
        }
    }

    contentItem: Column {
        spacing: 16
        Item {
            width: parent.width; height: 26
            Text { text: "Info del mensaje"; color: Theme.text; font.pixelSize: 17; font.weight: Font.DemiBold
                   anchors.verticalCenter: parent.verticalCenter }
            Text { anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                   text: ip.info.sent ? "Enviado " + ip.info.sent : ""; color: Theme.textFaint; font.pixelSize: 12 }
        }
        Flickable {
            width: parent.width
            height: Math.min(contentHeight, 380)
            contentHeight: col.height
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            Column {
                id: col
                width: parent.width
                spacing: 16
                Section { title: "VISTO"; icon_: "check-check"; tint: "#5BC8F5"; rows: ip.seen; field: "read" }
                Section { title: "ENTREGADO"; icon_: "check-check"; rows: ip.delivered; field: "delivered" }
                Section { title: ip.room ? "AÚN NO LO RECIBIERON" : "SIN ENTREGAR"; icon_: "clock"; rows: ip.waiting }
                Section { visible: ip.info.isFile === true; title: "DESCARGADO"; icon_: "download"; tint: Theme.online
                          rows: ip.downloads; field: "downloaded"; empty: "Nadie lo ha descargado todavía" }
            }
        }
        Text {
            visible: ip.people.length === 0
            text: "Nadie más estaba en la sala cuando lo enviaste."
            color: Theme.textFaint; font.pixelSize: 12
        }
        Text {
            visible: ip.info.readReceipts === false
            width: parent.width; wrapMode: Text.WordWrap
            text: "Tienes desactivadas las confirmaciones de lectura: los demás no saben cuándo ves sus mensajes."
            color: Theme.textFaint; font.pixelSize: 11
        }
        IconButton { anchors.right: parent.right; text: "Cerrar"; onClicked: ip.close() }
    }
}

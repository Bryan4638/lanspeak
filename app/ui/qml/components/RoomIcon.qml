import QtQuick

// Icono de una sala: el que le pusieron (emoji, icono o foto sobre un color) o, si no
// tiene, el altavoz de siempre. Con contraseña lleva un candado.
Item {
    id: ri
    property string roomId: ""
    property int size: 22
    property bool locked: false
    property bool active: false       // es mi sala
    property var override: undefined  // vista previa en el diálogo (mismo formato que rooms.roomLook)

    readonly property var look: override !== undefined ? override
                                : (rooms.iconRevision, avatars.revision, rooms.roomLook(roomId))
    readonly property bool custom: !!look && look.type !== "" && look.type !== undefined

    width: size; height: size

    Avatar {
        visible: ri.custom
        anchors.centerIn: parent
        size: ri.size
        corner: Math.round(ri.size * 0.3)
        name: ""
        override: ri.custom ? ri.look : null
    }
    Icon {
        visible: !ri.custom
        anchors.centerIn: parent
        name: ri.locked ? "lock" : (ri.active ? "volume-2" : "volume-1")
        size: Math.round(ri.size * 0.72)
        color: ri.active ? Theme.accent : Theme.textMuted
    }
    Rectangle {   // candado sobre un icono propio
        visible: ri.custom && ri.locked
        readonly property int s: Math.max(11, Math.round(ri.size * 0.5))
        x: ri.size - s * 0.7; y: ri.size - s * 0.7
        width: s; height: s; radius: s / 2
        color: Theme.surface
        Icon { anchors.centerIn: parent; name: "lock"; size: Math.round(parent.s * 0.62); color: Theme.textMuted }
    }
}

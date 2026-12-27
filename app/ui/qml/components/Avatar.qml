import QtQuick
import QtQuick.Effects

// Avatar redondo: foto, emoji o icono sobre color, o la inicial del nombre.
// Con `peerId` usa el avatar que eligió esa persona; si no, inicial + `tint`.
Rectangle {
    id: root
    property string name: "?"
    property color tint: Theme.accent
    property string status: ""
    property int size: 40
    property string peerId: ""
    property var override: null      // vista previa en el editor (mismo formato que avatars.look)
    property real corner: size / 2   // radio de las esquinas (círculo por defecto)

    readonly property var look: override ? override : (peerId !== "" ? (avatars.revision, avatars.look(peerId)) : null)
    readonly property string kind: look ? look.type : "initials"
    readonly property color base: look && look.color ? look.color : tint

    width: size; height: size; radius: corner
    color: base
    gradient: Gradient {
        GradientStop { position: 0; color: Qt.lighter(root.base, 1.15) }
        GradientStop { position: 1; color: Qt.darker(root.base, 1.25) }
    }

    Text {
        visible: root.kind === "initials"
        anchors.centerIn: parent
        text: root.name.length ? root.name.charAt(0).toUpperCase() : "?"
        color: "white"
        font.pixelSize: root.size * 0.42
        font.weight: Font.DemiBold
        font.family: Theme.font
    }
    Text {
        visible: root.kind === "emoji"
        anchors.centerIn: parent
        text: root.look ? root.look.emoji : ""
        font.pixelSize: root.size * 0.55
    }
    Icon {
        visible: root.kind === "icon"
        anchors.centerIn: parent
        name: root.look && root.look.icon ? root.look.icon : "user"
        size: Math.round(root.size * 0.52)
        color: "white"
    }

    // Foto recortada en círculo
    Image {
        id: photo
        visible: false
        anchors.fill: parent
        source: root.kind === "photo" && root.look ? root.look.photo : ""
        sourceSize: Qt.size(root.size * 2, root.size * 2)
        fillMode: Image.PreserveAspectCrop
        smooth: true; mipmap: true
        asynchronous: true
    }
    Rectangle {
        id: mask
        visible: false
        anchors.fill: parent
        radius: root.corner
        layer.enabled: true
        layer.smooth: true
    }
    MultiEffect {
        visible: root.kind === "photo" && photo.status === Image.Ready
        anchors.fill: parent
        source: photo
        maskEnabled: true
        maskSource: mask
        maskThresholdMin: 0.5
        maskSpreadAtMin: 1.0
    }

    StatusDot {
        visible: root.status !== ""
        status: root.status
        size: Math.max(10, root.size * 0.28)
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: -1
    }
}

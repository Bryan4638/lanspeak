import QtQuick

Rectangle {
    id: root
    property string name: "?"
    property color tint: Theme.accent
    property string status: ""
    property int size: 40

    width: size; height: size; radius: size / 2
    color: tint
    gradient: Gradient {
        GradientStop { position: 0; color: Qt.lighter(root.tint, 1.15) }
        GradientStop { position: 1; color: Qt.darker(root.tint, 1.25) }
    }

    Text {
        anchors.centerIn: parent
        text: root.name.length ? root.name.charAt(0).toUpperCase() : "?"
        color: "white"
        font.pixelSize: root.size * 0.42
        font.weight: Font.DemiBold
        font.family: Theme.font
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

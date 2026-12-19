import QtQuick

Rectangle {
    property string status: "online"
    property int size: 10
    width: size; height: size; radius: size / 2
    color: Theme.statusColor(status)
    border.width: 2
    border.color: Theme.surface
    Behavior on color { ColorAnimation { duration: 200 } }
}

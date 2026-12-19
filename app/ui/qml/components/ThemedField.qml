import QtQuick
import QtQuick.Controls

TextField {
    id: f
    color: Theme.text
    placeholderTextColor: Theme.textFaint
    font.pixelSize: 13
    leftPadding: 12
    selectByMouse: true
    background: Rectangle {
        implicitHeight: 36
        radius: Theme.radius
        color: Theme.surfaceAlt
        border.color: f.activeFocus ? Theme.accent : Theme.border
    }
}

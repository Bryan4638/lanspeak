import QtQuick
import QtQuick.Window

// Icono de línea (Lucide) teñible: Icon { name: "mic"; color: Theme.text; size: 18 }
Image {
    id: ic
    property string name: ""
    property color color: Theme.text
    property real size: 18
    width: size; height: size
    sourceSize: Qt.size(Math.ceil(size * Screen.devicePixelRatio), Math.ceil(size * Screen.devicePixelRatio))
    source: name === "" ? "" : "image://icon/" + name + "/" + ic.color.toString().replace("#", "")
    fillMode: Image.PreserveAspectFit
    smooth: true
    visible: name !== ""
}

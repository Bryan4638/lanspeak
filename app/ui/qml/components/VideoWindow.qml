import QtQuick
import QtQuick.Controls

// Vídeo de la sala o de la llamada en una ventana aparte (cómodo con dos monitores).
Window {
    id: vw
    property var tiles: []
    property string title_: "Vídeo"
    signal closedByUser()

    title: title_ + " — LanSpeak"
    width: 960; height: 600
    minimumWidth: 320; minimumHeight: 200
    color: "#0B0C10"
    onClosing: (close) => { close.accepted = true; vw.closedByUser() }

    VideoGrid {
        id: grid
        anchors.fill: parent
        anchors.margins: 10
        tiles: vw.tiles
    }

    Text {
        anchors.centerIn: parent
        visible: vw.tiles.length === 0
        text: "Nadie está compartiendo vídeo ahora mismo"
        color: Theme.textMuted; font.pixelSize: 14
    }

    // Pantalla completa con doble clic o F11
    Shortcut { sequence: "F11"; onActivated: vw.visibility = vw.visibility === Window.FullScreen ? Window.Windowed : Window.FullScreen }
    Shortcut { sequence: "Esc"; enabled: vw.visibility === Window.FullScreen; onActivated: vw.visibility = Window.Windowed }
    TapHandler { onDoubleTapped: vw.visibility = vw.visibility === Window.FullScreen ? Window.Windowed : Window.FullScreen }
}

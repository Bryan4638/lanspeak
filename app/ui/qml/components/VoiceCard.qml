import QtQuick
import QtQuick.Controls

// Mensaje de voz dentro de una burbuja: reproducir/pausa, onda, duración y velocidad.
Item {
    id: vc
    property string fid: ""
    property string url: ""           // vacío hasta que se descarga
    property string status: ""
    property real done: 0
    property bool outgoing: false

    readonly property bool ready: url !== ""
    readonly property bool isCurrent: ready && voicemsg.current === url
    readonly property bool isPlaying: isCurrent && voicemsg.playing
    // Solo un mensaje de voz pide su duración y su onda: la burbuja crea esta tarjeta
    // para cualquier archivo, y leer así una película compartida bloqueaba la ventana.
    // No se pide nada hasta que la tarjeta está montada: mientras se crea, `url` puede
    // llegar antes que `active`.
    property bool active: false
    property bool mounted: false
    property var meta: ({ duration: 0, wave: [] })
    function loadMeta() { if (mounted && active && url !== "") meta = voicemsg.info(url) }
    onUrlChanged: loadMeta()
    onActiveChanged: loadMeta()
    Component.onCompleted: { mounted = true; loadMeta() }
    Connections {   // se calculan en segundo plano: llegan un momento después
        target: voicemsg
        enabled: vc.active
        function onInfoReady(u) { if (u === vc.url) vc.loadMeta() }
    }

    readonly property real progress: isCurrent && meta.duration > 0 ? Math.min(1, voicemsg.position / meta.duration) : 0
    readonly property color fg: outgoing ? "white" : Theme.text
    readonly property color dim: outgoing ? "#66FFFFFF" : Theme.textFaint

    function fmt(s) { s = Math.max(0, Math.round(s)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0") }

    implicitWidth: 260
    implicitHeight: 44

    // Reproducir / pausa (o descargar si aún no está)
    Rectangle {
        id: playBtn
        width: 38; height: 38; radius: 19
        anchors.verticalCenter: parent.verticalCenter
        color: vc.outgoing ? "#33FFFFFF" : Theme.accent
        Icon {
            anchors.centerIn: parent
            anchors.horizontalCenterOffset: !vc.ready || vc.isPlaying ? 0 : 1
            name: !vc.ready ? (vc.status === "transferring" ? "loader" : "download") : vc.isPlaying ? "pause" : "play"
            size: 17; color: "white"
            RotationAnimation on rotation { running: !vc.ready && vc.status === "transferring"; from: 0; to: 360; duration: 900; loops: Animation.Infinite }
        }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: {
                if (vc.ready) voicemsg.toggle(vc.url)
                else if (vc.status === "offered" || vc.status === "interrupted" || vc.status === "failed" || vc.status === "paused")
                    files.accept(vc.fid)
            }
        }
    }

    // Onda (pulsar para saltar a ese punto)
    Item {
        id: waveBox
        anchors.left: playBtn.right; anchors.leftMargin: 10
        anchors.right: side.left; anchors.rightMargin: 8
        anchors.top: parent.top; anchors.topMargin: 4
        height: 22
        Row {
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2
            Repeater {
                model: vc.meta.wave.length > 0 ? vc.meta.wave : 32
                delegate: Rectangle {
                    required property int index
                    readonly property real v: vc.meta.wave.length > 0 ? vc.meta.wave[index] : 0.15
                    readonly property int bars: vc.meta.wave.length > 0 ? vc.meta.wave.length : 32
                    width: Math.max(1.5, (waveBox.width - (bars - 1) * 2) / bars)
                    height: Math.max(3, v * waveBox.height)
                    radius: width / 2
                    anchors.verticalCenter: parent ? parent.verticalCenter : undefined
                    color: (index + 0.5) / bars <= vc.progress ? vc.fg : vc.dim
                }
            }
        }
        MouseArea {
            anchors.fill: parent
            enabled: vc.ready
            cursorShape: vc.ready ? Qt.PointingHandCursor : Qt.ArrowCursor
            onClicked: (m) => voicemsg.seek(vc.url, m.x / width)
        }
    }
    Text {
        anchors.left: waveBox.left
        anchors.top: waveBox.bottom; anchors.topMargin: 2
        text: !vc.ready ? (vc.status === "transferring" ? Math.round(vc.done * 100) + " %" : "Mensaje de voz")
              : vc.isCurrent ? vc.fmt(voicemsg.position) + " / " + vc.fmt(vc.meta.duration) : vc.fmt(vc.meta.duration)
        color: vc.outgoing ? "#CCFFFFFF" : Theme.textMuted
        font.pixelSize: 11
    }

    // Velocidad (solo del que suena)
    Item {
        id: side
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        width: 38; height: 22
        Rectangle {
            anchors.fill: parent
            visible: vc.isCurrent
            radius: 11
            color: vc.outgoing ? "#33FFFFFF" : Theme.surfaceHover
            Text {
                anchors.centerIn: parent
                text: (voicemsg.speed === 1.5 ? "1,5" : voicemsg.speed.toFixed(0)) + "×"
                color: vc.fg; font.pixelSize: 11; font.weight: Font.DemiBold
            }
            MouseArea { id: spMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: voicemsg.cycleSpeed() }
            ToolTip.visible: spMa.containsMouse
            ToolTip.text: "Velocidad de reproducción"
        }
        Icon {
            visible: !vc.isCurrent
            anchors.centerIn: parent
            name: "mic"; size: 15; color: vc.dim
        }
    }
}

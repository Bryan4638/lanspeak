import QtQuick

// Mosaico de videos de la sala (hasta 6). Clic en uno para verlo en grande.
Item {
    id: grid
    property var tiles: []
    property string focused: ""
    readonly property var shown: {
        if (focused === "") return tiles
        const f = tiles.filter(t => t.stream === focused)
        return f.length ? f : tiles
    }
    readonly property int n: Math.max(1, shown.length)
    readonly property int cols: n <= 1 ? 1 : n <= 4 ? 2 : 3
    readonly property int rows: Math.ceil(n / cols)
    readonly property real gap: 10
    readonly property real cellW: Math.max(40, Math.min((width - gap * (cols - 1)) / cols,
                                                        ((height - gap * (rows - 1)) / rows) * 16 / 9))
    readonly property real cellH: cellW * 9 / 16

    Flow {
        anchors.centerIn: parent
        width: grid.cols * grid.cellW + (grid.cols - 1) * grid.gap
        spacing: grid.gap
        Repeater {
            model: grid.shown
            VideoTile {
                required property var modelData
                width: grid.cellW; height: grid.cellH
                stream: modelData.stream
                name: modelData.name
                kind: modelData.kind
                tint: modelData.color
                peerId: modelData.peerId
                speaking: modelData.me ? voice.transmitting : rooms.speakingPeers.indexOf(modelData.peerId) >= 0
                onClicked: grid.focused = grid.focused === modelData.stream ? "" : modelData.stream
            }
        }
    }
}

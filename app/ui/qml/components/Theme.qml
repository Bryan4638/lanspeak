pragma Singleton
import QtQuick

QtObject {
    // Paleta oscura
    readonly property color bg:          "#0F1115"
    readonly property color surface:     "#161A21"
    readonly property color surfaceAlt:  "#1D222B"
    readonly property color surfaceHover:"#242A35"
    readonly property color border:      "#2A303C"
    readonly property color text:        "#E8EAF0"
    readonly property color textMuted:   "#8A93A6"
    readonly property color textFaint:   "#5C6475"
    readonly property color accent:      "#7C5CFF"
    readonly property color accentSoft:  "#2A2350"
    readonly property color online:      "#3DDC84"
    readonly property color away:        "#FFB547"
    readonly property color busy:        "#FF5C5C"
    readonly property color offline:     "#5C6475"

    readonly property int radius: 10
    readonly property int radiusLg: 16
    // Fuente del sistema (San Francisco en macOS, Segoe UI en Windows, la del escritorio en Linux)
    readonly property string font: Qt.application.font.family
    readonly property string mono: Qt.platform.os === "osx" ? "Menlo"
                                 : Qt.platform.os === "windows" ? "Consolas" : "DejaVu Sans Mono"

    function statusColor(s) {
        return s === "online" ? online : s === "away" ? away : s === "busy" ? busy : offline
    }
    // Latencia (ms): a partir de aquí se avisa en ámbar y en rojo
    readonly property int latencyWarn: 120
    readonly property int latencyBad: 250
    function latencyLevel(ms) { return ms < 0 ? 0 : ms >= latencyBad ? 2 : ms >= latencyWarn ? 1 : 0 }
    function latencyColor(ms) { const l = latencyLevel(ms); return l === 2 ? busy : l === 1 ? away : textMuted }

    function statusLabel(s) {
        return s === "online" ? "Disponible" : s === "away" ? "Ausente" : s === "busy" ? "Ocupado" : "Desconectado"
    }
}

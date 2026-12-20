import QtQuick
import QtQuick.Controls

// Selector de emojis: buscador, «recientes» y categorías. Señal picked(emoji).
Popup {
    id: ep
    signal picked(string emoji)

    readonly property var groups: app.emojiData.groups || []
    readonly property var all: app.emojiData.emojis || []   // [grupo, emoji, nombre es, nombre en]
    readonly property var tabIcons: ["😀", "🧑", "🐻", "🍔", "✈️", "⚽", "💡", "❤️", "🏳️"]
    property int tab: app.emojiRecent.length > 0 ? -1 : 0        // -1 = recientes
    property string query: ""

    function norm(s) { return s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "") }
    readonly property var shown: {
        if (query.trim() !== "") {
            const q = norm(query.trim())
            const out = []
            for (const e of all) {
                if (norm(e[2]).includes(q) || e[3].toLowerCase().includes(q)) out.push(e[1])
                if (out.length >= 160) break
            }
            return out
        }
        if (tab < 0) return app.emojiRecent
        return all.filter(e => e[0] === tab).map(e => e[1])
    }
    property var names: {
        const m = {}
        for (const e of all) m[e[1]] = e[2]
        return m
    }

    function choose(e) {
        app.useEmoji(e)
        ep.picked(e)
    }

    width: 352
    height: 380
    padding: 10
    modal: false
    focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
    onOpened: { query = ""; search.text = ""; search.forceActiveFocus(); if (tab < 0 && app.emojiRecent.length === 0) tab = 0 }

    background: Rectangle {
        color: Theme.surfaceAlt; radius: 14; border.color: Theme.border
    }

    contentItem: Column {
        spacing: 8

        // Buscador
        Rectangle {
            width: parent.width; height: 34; radius: 10
            color: Theme.surface
            border.color: search.activeFocus ? Theme.accent : Theme.border
            Icon { id: sIcon; name: "search"; size: 15; color: Theme.textFaint
                   anchors.left: parent.left; anchors.leftMargin: 10; anchors.verticalCenter: parent.verticalCenter }
            TextField {
                id: search
                anchors.left: sIcon.right; anchors.right: parent.right; anchors.leftMargin: 4
                anchors.verticalCenter: parent.verticalCenter
                placeholderText: "Buscar emoji…"
                placeholderTextColor: Theme.textFaint
                color: Theme.text; font.pixelSize: 13
                background: null
                onTextChanged: ep.query = text
                Keys.onReturnPressed: if (ep.shown.length > 0) ep.choose(ep.shown[0])
                Keys.onDownPressed: grid.forceActiveFocus()
            }
        }

        // Categorías
        Row {
            visible: ep.query.trim() === ""
            spacing: 2
            Repeater {
                model: [-1].concat(ep.groups.map((g, i) => i))
                delegate: Rectangle {
                    required property int modelData
                    width: 32; height: 30; radius: 8
                    color: ep.tab === modelData ? Theme.accentSoft : tabMa.containsMouse ? Theme.surfaceHover : "transparent"
                    visible: modelData >= 0 || app.emojiRecent.length > 0
                    Icon { visible: modelData < 0; anchors.centerIn: parent; name: "clock"; size: 16
                           color: ep.tab === -1 ? Theme.accent : Theme.textMuted }
                    Text { visible: modelData >= 0; anchors.centerIn: parent; text: modelData >= 0 ? ep.tabIcons[modelData] : ""
                           font.pixelSize: 17; opacity: ep.tab === modelData ? 1 : 0.6 }
                    MouseArea { id: tabMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: { ep.tab = modelData; grid.positionViewAtBeginning() } }
                    ToolTip.visible: tabMa.containsMouse
                    ToolTip.text: modelData < 0 ? "Recientes" : ep.groups[modelData]
                }
            }
        }

        Text {
            text: ep.query.trim() !== "" ? (ep.shown.length ? "Resultados" : "Ningún emoji coincide")
                  : ep.tab < 0 ? "Recientes" : (ep.groups[ep.tab] || "")
            color: Theme.textFaint; font.pixelSize: 11; font.weight: Font.DemiBold
        }

        GridView {
            id: grid
            width: parent.width
            height: ep.availableHeight - y
            clip: true
            cellWidth: Math.floor(width / 8); cellHeight: 38
            model: ep.shown
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            keyNavigationEnabled: true
            Keys.onReturnPressed: if (currentIndex >= 0) ep.choose(ep.shown[currentIndex])
            highlight: Rectangle { color: grid.activeFocus ? Theme.surfaceHover : "transparent"; radius: 8 }
            delegate: Item {
                required property string modelData
                required property int index
                width: grid.cellWidth; height: grid.cellHeight
                Rectangle { anchors.fill: parent; anchors.margins: 1; radius: 8
                            color: cellMa.containsMouse ? Theme.surfaceHover : "transparent" }
                Text { anchors.centerIn: parent; text: modelData; font.pixelSize: 22 }
                MouseArea {
                    id: cellMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: ep.choose(modelData)
                }
                ToolTip.visible: cellMa.containsMouse
                ToolTip.delay: 600
                ToolTip.text: ep.names[modelData] || ""
            }
        }
    }
}

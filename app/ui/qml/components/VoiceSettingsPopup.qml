import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Ajustes, en pestañas: voz, vídeo, sonidos, notificaciones, atajos y general.
Popup {
    signal previewPopup()
    id: pop
    anchors.centerIn: Overlay.overlay
    width: Math.min(760, (Overlay.overlay ? Overlay.overlay.width : 900) - 40)
    height: Math.min(580, (Overlay.overlay ? Overlay.overlay.height : 700) - 24)
    modal: true
    padding: 0
    background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
    Overlay.modal: Rectangle { color: "#99000000" }

    // Pestaña abierta (se conserva mientras la app siga abierta)
    property string tab: "voice"
    readonly property var tabs: [
        { key: "voice", title: "Voz", glyph: "mic", alert: !voice.available },
        { key: "video", title: "Vídeo", glyph: "video", alert: false },
        { key: "sounds", title: "Sonidos", glyph: "volume-2", alert: false },
        { key: "notifications", title: "Notificaciones", glyph: "bell-ring",
          alert: notifier.enabled && (notifier.permission === "denied" || notifier.permission === "silent") },
        { key: "hotkeys", title: "Atajos", glyph: "keyboard", alert: voice.hotkeysStatus !== "" },
        { key: "general", title: "General", glyph: "settings", alert: updates.available }
    ]
    function tabTitle() { for (const t of tabs) if (t.key === tab) return t.title; return "" }
    // El micro solo se abre para el medidor de nivel, y el medidor está en «Voz»
    function syncMeter() {
        const on = opened && tab === "voice"
        voice.meterVisible = on
        if (on) voice.startMicTest()
        else if (voice.callState !== "active") voice.stopMicTest()
    }
    onTabChanged: { syncMeter(); if (voice.capturingKey !== "") voice.captureKey(""); sv.ScrollBar.vertical.position = 0 }
    onOpened: { voice.refreshDevices(); video.refreshDevices(); notifier.refreshPermission(); syncMeter() }
    onClosed: { if (voice.capturingKey !== "") voice.captureKey(""); syncMeter() }

    component Page: ColumnLayout {
        property string key
        visible: pop.tab === key
        Layout.fillWidth: true
        spacing: 12
    }
    component Label_: Text { color: Theme.textMuted; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 0.8 }
    component Hint: Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: Theme.textFaint; font.pixelSize: 11 }
    component Combo: ComboBox {
        id: cb
        Layout.fillWidth: true
        font.pixelSize: 13
        background: Rectangle { implicitHeight: 36; radius: Theme.radius; color: Theme.surfaceAlt; border.color: cb.activeFocus ? Theme.accent : Theme.border }
        contentItem: Text { leftPadding: 12; rightPadding: 30; text: cb.displayText; color: Theme.text; font: cb.font; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter }
        popup.background: Rectangle { color: Theme.surfaceAlt; radius: Theme.radius; border.color: Theme.border }
        delegate: ItemDelegate {
            required property string modelData
            required property int index
            width: cb.width
            highlighted: cb.highlightedIndex === index
            contentItem: Text { text: modelData; color: Theme.text; font.pixelSize: 13; elide: Text.ElideRight }
            background: Rectangle { color: highlighted ? Theme.surfaceHover : "transparent" }
        }
    }
    component Choice: RadioButton {
        id: rb
        font.pixelSize: 13
        indicator: Rectangle {
            x: rb.leftPadding; y: (rb.height - height) / 2
            width: 18; height: 18; radius: 9
            color: "transparent"
            border.width: 2
            border.color: rb.checked ? Theme.accent : Theme.textFaint
            Rectangle { anchors.centerIn: parent; width: 8; height: 8; radius: 4; color: Theme.accent; visible: rb.checked }
        }
        contentItem: Text { leftPadding: rb.indicator.width + 8; text: rb.text; color: Theme.text; font: rb.font; verticalAlignment: Text.AlignVCenter }
    }
    // Interruptor con título y explicación
    component Toggle: Item {
        id: tg
        property string title
        property string detail
        property bool checked
        signal toggled(bool on)
        Layout.fillWidth: true
        implicitHeight: Math.max(sw.height, txt.implicitHeight)
        Column {
            id: txt
            anchors.left: parent.left; anchors.right: sw.left; anchors.rightMargin: 12
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2
            Text { width: parent.width; text: tg.title; color: Theme.text; font.pixelSize: 13; font.weight: Font.Medium }
            Text { width: parent.width; text: tg.detail; color: Theme.textFaint; font.pixelSize: 11; wrapMode: Text.WordWrap; visible: text !== "" }
        }
        Rectangle {
            id: sw
            anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
            width: 40; height: 22; radius: 11
            color: tg.checked ? Theme.accent : Theme.surfaceAlt
            border.color: tg.checked ? Theme.accent : Theme.border
            opacity: tg.enabled ? 1 : 0.4
            Behavior on color { ColorAnimation { duration: 120 } }
            Rectangle {
                width: 16; height: 16; radius: 8; y: 3
                x: tg.checked ? parent.width - width - 3 : 3
                color: "white"
                Behavior on x { NumberAnimation { duration: 120 } }
            }
        }
        MouseArea { anchors.fill: parent; enabled: tg.enabled; cursorShape: Qt.PointingHandCursor; onClicked: tg.toggled(!tg.checked) }
    }
    // Fila de atajo: nombre · tecla · asignar / quitar
    component KeyRow: RowLayout {
        id: kr
        property string action
        property string title
        property string key
        Layout.fillWidth: true
        spacing: 8
        opacity: enabled ? 1 : 0.45
        readonly property bool waiting: voice.capturingKey === action
        Text { Layout.fillWidth: true; Layout.minimumWidth: implicitWidth; text: kr.title; color: Theme.text; font.pixelSize: 13 }
        Rectangle {
            Layout.preferredWidth: 112; Layout.preferredHeight: 30
            radius: Theme.radius
            color: kr.waiting ? "#2A2150" : Theme.surfaceAlt
            border.color: kr.waiting ? Theme.accent : Theme.border
            Text {
                anchors.centerIn: parent
                text: kr.waiting ? "Pulsa una tecla…" : (kr.key !== "" ? kr.key : "Sin asignar")
                color: kr.waiting ? Theme.accent : kr.key !== "" ? Theme.text : Theme.textFaint
                font.pixelSize: 12; font.weight: kr.key !== "" ? Font.DemiBold : Font.Normal
            }
        }
        IconButton {
            implicitHeight: 30
            text: kr.waiting ? "Cancelar" : "Asignar"
            onClicked: voice.captureKey(kr.waiting ? "" : kr.action)
        }
        IconButton {
            implicitHeight: 30
            opacity: kr.key !== "" && !kr.waiting ? 1 : 0
            enabled: opacity > 0
            icon_: "x"; text: ""; implicitWidth: 30
            tip: "Quitar"
            onClicked: voice.clearKey(kr.action)
        }
    }

    contentItem: RowLayout {
        spacing: 0

        // ------------------------------------------------ pestañas
        Rectangle {
            Layout.fillHeight: true
            Layout.preferredWidth: 188
            color: Theme.bg
            radius: Theme.radiusLg
            Rectangle { anchors.right: parent.right; width: Theme.radiusLg; height: parent.height; color: parent.color }  // lado derecho recto
            Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Theme.border }

            Column {
                anchors.fill: parent
                anchors.margins: 12
                anchors.topMargin: 20
                spacing: 2
                Text { text: "Ajustes"; color: Theme.text; font.pixelSize: 18; font.weight: Font.Bold; leftPadding: 10; bottomPadding: 12 }
                Repeater {
                    model: pop.tabs
                    Rectangle {
                        id: tabItem
                        required property var modelData
                        readonly property bool sel: pop.tab === modelData.key
                        objectName: "settingsTab-" + modelData.key
                        width: parent.width; height: 36; radius: 8
                        color: sel ? Theme.accentSoft : tabMa.containsMouse ? Theme.surfaceHover : "transparent"
                        Behavior on color { ColorAnimation { duration: 100 } }
                        Row {
                            anchors.verticalCenter: parent.verticalCenter
                            x: 10
                            spacing: 10
                            Icon { name: tabItem.modelData.glyph; size: 16; color: tabItem.sel ? Theme.accent : Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                            Text {
                                text: tabItem.modelData.title
                                color: tabItem.sel ? Theme.text : Theme.textMuted
                                font.pixelSize: 13; font.weight: tabItem.sel ? Font.DemiBold : Font.Medium
                            }
                        }
                        Rectangle {   // algo pide atención en esta pestaña
                            visible: tabItem.modelData.alert
                            anchors.right: parent.right; anchors.rightMargin: 10
                            anchors.verticalCenter: parent.verticalCenter
                            width: 7; height: 7; radius: 4
                            color: tabItem.modelData.key === "general" ? Theme.accent : Theme.busy
                        }
                        MouseArea { id: tabMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: pop.tab = tabItem.modelData.key }
                    }
                }
            }
            Text {
                anchors.left: parent.left; anchors.leftMargin: 22
                anchors.bottom: parent.bottom; anchors.bottomMargin: 16
                text: app.appName + " " + app.appVersion
                color: Theme.textFaint; font.pixelSize: 11
            }
        }

        // ------------------------------------------------ contenido
        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 0

            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: 24; Layout.rightMargin: 14; Layout.topMargin: 14; Layout.bottomMargin: 6
                Text { Layout.fillWidth: true; text: pop.tabTitle(); color: Theme.text; font.pixelSize: 17; font.weight: Font.Bold }
                IconButton { icon_: "x"; text: ""; implicitWidth: 32; implicitHeight: 32; tip: "Cerrar"; onClicked: pop.close() }
            }

            // Si no cabe, el contenido se desplaza (rueda o trackpad)
            ScrollView {
                id: sv
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                contentWidth: availableWidth
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ScrollBar.vertical.policy: ScrollBar.AlwaysOff

                ColumnLayout {
                    width: sv.availableWidth
                    spacing: 0

                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.leftMargin: 24; Layout.rightMargin: 24; Layout.topMargin: 8; Layout.bottomMargin: 24
                        spacing: 0

                        // ====================================================== VOZ
                        Page {
                            key: "voice"
                            RowLayout {
                                visible: !voice.available
                                Layout.fillWidth: true
                                spacing: 8
                                Icon { name: "triangle-alert"; size: 16; color: Theme.busy; Layout.alignment: Qt.AlignTop }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    text: "Audio no disponible: " + voice.unavailableReason
                                    color: Theme.busy; font.pixelSize: 12
                                }
                            }
                            Label_ { text: "MICRÓFONO" }
                            Combo { model: voice.inputDevices; currentIndex: voice.inputIndex; onActivated: (i) => voice.setInputIndex(i) }
                            Label_ { text: "ALTAVOCES / AURICULARES" }
                            Combo { model: voice.outputDevices; currentIndex: voice.outputIndex; onActivated: (i) => voice.setOutputIndex(i) }

                            Label_ { text: "MODO DE TRANSMISIÓN"; Layout.topMargin: 10 }
                            RowLayout {
                                spacing: 16
                                Choice { text: "Activación por voz"; checked: voice.mode === "vad"; onClicked: voice.setMode("vad") }
                                Choice { text: "Pulsar para hablar"; checked: voice.mode === "ptt"; onClicked: voice.setMode("ptt") }
                            }
                            Hint {
                                text: voice.mode === "vad"
                                      ? "Habla normal y mueve la marca morada justo por encima del ruido de fondo. La barra se pone verde cuando transmites."
                                      : voice.globalPtt ? "Mantén pulsada «" + voice.pttKey + "» (funciona aunque LanSpeak esté en segundo plano)."
                                      : "Mantén pulsada Ctrl con la ventana activa, o asigna una tecla global en la pestaña Atajos."
                            }
                            LevelMeter {
                                Layout.fillWidth: true
                                level: voice.micLevel
                                threshold: voice.mode === "vad" ? thr.value : -1
                                active: voice.transmitting
                            }
                            ThemedSlider {
                                id: thr
                                visible: voice.mode === "vad"
                                Layout.fillWidth: true
                                from: 0; to: 1
                                value: voice.vadThreshold
                                onMoved: voice.setVadThreshold(value)
                            }

                            Label_ { text: "PROCESADO DE VOZ"; Layout.topMargin: 10 }
                            RowLayout {
                                visible: !voice.processingAvailable
                                Layout.fillWidth: true
                                spacing: 6
                                Icon { name: "triangle-alert"; size: 14; color: Theme.busy; Layout.alignment: Qt.AlignTop }
                                Hint { text: "El procesado WebRTC no está disponible en este equipo."; color: Theme.busy }
                            }
                            Toggle {
                                enabled: voice.processingAvailable
                                title: "Supresión de ruido"
                                detail: "Quita ventiladores, teclado y ruido ambiente."
                                checked: voice.noiseSuppression
                                onToggled: (on) => voice.setNoiseSuppression(on)
                            }
                            Toggle {
                                enabled: voice.processingAvailable
                                title: "Cancelación de eco"
                                detail: "Para usar altavoces sin auriculares: los demás no se oyen a sí mismos."
                                checked: voice.echoCancellation
                                onToggled: (on) => voice.setEchoCancellation(on)
                            }
                            Toggle {
                                enabled: voice.processingAvailable
                                title: "Ganancia automática"
                                detail: "Sube los micros flojos y baja los fuertes. Ajusta luego el umbral de voz."
                                checked: voice.autoGain
                                onToggled: (on) => voice.setAutoGain(on)
                            }
                        }

                        // ==================================================== VÍDEO
                        Page {
                            key: "video"
                            Label_ { text: "CÁMARA" }
                            Combo { model: video.cameras; currentIndex: video.cameraIndex; onActivated: (i) => video.setCamera(i) }
                            Label_ { text: "PANTALLA QUE SE COMPARTE" }
                            Combo { model: video.screens; currentIndex: video.screenIndex; onActivated: (i) => video.setScreen(i) }
                            Label_ { text: "CALIDAD AL COMPARTIR PANTALLA"; Layout.topMargin: 10 }
                            Combo {
                                model: ["Fluida · hasta 1280×720, 30 fps (movimiento, vídeos)",
                                        "Equilibrada · hasta 1920×1080, 15 fps",
                                        "Nítida · hasta 2560×1440, 8 fps (texto, pantallas grandes)"]
                                currentIndex: video.screenQualityIndex
                                onActivated: (i) => video.setScreenQuality(i)
                            }
                            Hint { text: "Son topes: si tu equipo no puede con ellos, LanSpeak baja solo los fotogramas y la resolución." }
                        }

                        // ================================================== SONIDOS
                        Page {
                            key: "sounds"
                            Toggle {
                                title: "Sonidos de LanSpeak"
                                detail: "Tono de llamada, mensajes, toques y avisos de la sala."
                                checked: sounds.enabled
                                onToggled: (on) => sounds.setEnabled(on)
                            }
                            Label_ { text: "VOLUMEN"; Layout.topMargin: 10 }
                            RowLayout {
                                Layout.fillWidth: true
                                enabled: sounds.enabled
                                opacity: enabled ? 1 : 0.4
                                spacing: 10
                                Icon { name: "volume-2"; size: 16; color: Theme.textMuted }
                                ThemedSlider {
                                    Layout.fillWidth: true
                                    from: 0; to: 1
                                    value: sounds.volume
                                    onMoved: sounds.setVolume(value)
                                    onPressedChanged: if (!pressed) sounds.preview()
                                }
                                IconButton { icon_: "play"; text: ""; implicitWidth: 32; implicitHeight: 30; tip: "Probar"; onClicked: sounds.preview() }
                            }
                            Label_ { text: "QUÉ SUENA"; Layout.topMargin: 10 }
                            Toggle {
                                enabled: sounds.enabled
                                title: "Tono de llamada"
                                detail: "Al recibir una llamada, y al llamar, conectar y colgar."
                                checked: (sounds.volume, sounds.category("calls"))
                                onToggled: (on) => sounds.setCategory("calls", on)
                            }
                            Toggle {
                                enabled: sounds.enabled
                                title: "Mensajes y toques"
                                checked: (sounds.volume, sounds.category("messages"))
                                onToggled: (on) => sounds.setCategory("messages", on)
                            }
                            Toggle {
                                enabled: sounds.enabled
                                title: "Sala y micrófono"
                                detail: "Cuando alguien entra o sale de tu sala, y al silenciar el micro."
                                checked: (sounds.volume, sounds.category("room"))
                                onToggled: (on) => sounds.setCategory("room", on)
                            }
                            Hint { text: "Para silenciar a un colega concreto: clic derecho sobre él › Silenciar llamadas y mensajes." }
                        }

                        // =========================================== NOTIFICACIONES
                        Page {
                            key: "notifications"
                            Toggle {
                                enabled: notifier.available
                                title: "Notificaciones del sistema"
                                detail: notifier.available ? "Llamadas, mensajes y toques cuando LanSpeak está en segundo plano. En «Ocupado» solo avisan las llamadas y los toques."
                                                           : "Este sistema no permite notificaciones."
                                checked: notifier.enabled
                                onToggled: (on) => notifier.setEnabled(on)
                            }
                            Rectangle {
                                visible: notifier.enabled && (notifier.permission === "denied" || notifier.permission === "silent")
                                Layout.fillWidth: true
                                implicitHeight: permCol.implicitHeight + 20
                                radius: Theme.radius
                                color: "#2A1A1C"; border.color: "#5A2A2E"
                                ColumnLayout {
                                    id: permCol
                                    anchors.fill: parent; anchors.margins: 10
                                    spacing: 6
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Icon { name: "triangle-alert"; size: 15; color: "#FFB4B4"; Layout.alignment: Qt.AlignTop }
                                        Text {
                                            Layout.fillWidth: true
                                            text: notifier.permission === "silent"
                                                  ? "macOS entrega las notificaciones de LanSpeak sin mostrarlas (estilo «Ninguno»)."
                                                  : "macOS tiene bloqueadas las notificaciones de LanSpeak."
                                            color: "#FFB4B4"; font.pixelSize: 11; wrapMode: Text.WordWrap
                                        }
                                    }
                                    IconButton {
                                        implicitHeight: 30
                                        text: "Abrir ajustes de notificaciones"
                                        onClicked: notifier.openSystemSettings()
                                    }
                                }
                            }

                            // Dónde salen las ventanas del toque y de la llamada
                            Label_ { text: "POSICIÓN DE LAS VENTANAS EMERGENTES"; Layout.topMargin: 10 }
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 16
                                Rectangle {  // pantalla en miniatura
                                    id: miniScreen
                                    Layout.preferredWidth: 150; Layout.preferredHeight: 94
                                    Layout.bottomMargin: 8
                                    radius: 8
                                    color: Theme.bg
                                    border.color: Theme.border; border.width: 1.5
                                    Rectangle {  // peana
                                        anchors.top: parent.bottom; anchors.horizontalCenter: parent.horizontalCenter
                                        width: 34; height: 6; radius: 2; color: Theme.border
                                    }
                                    Repeater {
                                        model: [
                                            { pos: "top-left", ax: 0, ay: 0 }, { pos: "top-right", ax: 1, ay: 0 },
                                            { pos: "center", ax: 0.5, ay: 0.42 },
                                            { pos: "bottom-left", ax: 0, ay: 1 }, { pos: "bottom-right", ax: 1, ay: 1 }
                                        ]
                                        Rectangle {
                                            required property var modelData
                                            readonly property bool sel: notifier.popupPosition === modelData.pos
                                            width: 40; height: 24; radius: 5
                                            x: 7 + (miniScreen.width - 14 - width) * modelData.ax
                                            y: 7 + (miniScreen.height - 14 - height) * modelData.ay
                                            color: sel ? Theme.accent : spotMa.containsMouse ? Theme.surfaceHover : Theme.surfaceAlt
                                            border.color: sel ? Theme.accent : Theme.border
                                            Behavior on color { ColorAnimation { duration: 120 } }
                                            Icon { anchors.centerIn: parent; visible: parent.sel; name: "bell-ring"; size: 12; color: "white" }
                                            MouseArea {
                                                id: spotMa
                                                anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                                onClicked: notifier.setPopupPosition(parent.modelData.pos)
                                            }
                                            ToolTip.visible: spotMa.containsMouse
                                            ToolTip.delay: 400
                                            ToolTip.text: ({ "center": "Centro", "top-left": "Arriba a la izquierda", "top-right": "Arriba a la derecha",
                                                             "bottom-left": "Abajo a la izquierda", "bottom-right": "Abajo a la derecha" })[modelData.pos]
                                        }
                                    }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: ({ "center": "Centro de la pantalla", "top-left": "Arriba a la izquierda", "top-right": "Arriba a la derecha",
                                                 "bottom-left": "Abajo a la izquierda", "bottom-right": "Abajo a la derecha" })[notifier.popupPosition]
                                        color: Theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap
                                    }
                                    Hint { text: "Toques y llamadas con LanSpeak en segundo plano." }
                                    IconButton { implicitHeight: 30; icon_: "bell-ring"; text: "Probar"; onClicked: pop.previewPopup() }
                                }
                            }
                        }

                        // =================================================== ATAJOS
                        Page {
                            key: "hotkeys"
                            Toggle {
                                title: "Activar atajos globales"
                                detail: "Funcionan aunque LanSpeak esté minimizado o en segundo plano."
                                checked: voice.hotkeysEnabled
                                onToggled: (on) => voice.setHotkeysEnabled(on)
                            }
                            Rectangle {
                                visible: voice.hotkeysStatus !== ""
                                Layout.fillWidth: true
                                implicitHeight: warn.implicitHeight + 20
                                radius: Theme.radius
                                color: "#2A1A1C"
                                border.color: "#5A2A2E"
                                ColumnLayout {
                                    id: warn
                                    anchors.fill: parent; anchors.margins: 10
                                    spacing: 6
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Icon { name: "triangle-alert"; size: 15; color: "#FFB4B4"; Layout.alignment: Qt.AlignTop }
                                        Text {
                                            Layout.fillWidth: true
                                            text: voice.hotkeysStatus
                                            color: "#FFB4B4"; font.pixelSize: 11; wrapMode: Text.WordWrap
                                        }
                                    }
                                    IconButton {
                                        visible: Qt.platform.os === "osx"
                                        text: "Abrir ajustes de privacidad"
                                        onClicked: voice.openPermissionSettings()
                                    }
                                }
                            }
                            Label_ { text: "TECLAS"; Layout.topMargin: 10 }
                            KeyRow { action: "ptt"; title: "Pulsar para hablar"; key: voice.pttKey; enabled: voice.hotkeysEnabled }
                            KeyRow { action: "mute"; title: "Silenciar micro"; key: voice.muteKey; enabled: voice.hotkeysEnabled }
                            KeyRow { action: "deafen"; title: "Ensordecer"; key: voice.deafenKey; enabled: voice.hotkeysEnabled }
                            Hint { text: "Dentro de LanSpeak también valen Ctrl+Shift+M (micro), Ctrl+Shift+D (ensordecer) y Ctrl+Shift+V (cámara)." }
                        }

                        // ================================================== GENERAL
                        Page {
                            key: "general"
                            Label_ { text: "INICIO" }
                            Toggle {
                                enabled: app.autostartSupported
                                title: "Abrir LanSpeak al iniciar sesión"
                                detail: app.autostartSupported ? "Arranca minimizado para recibir llamadas y mensajes desde el principio."
                                                               : "Disponible en la versión instalada."
                                checked: app.autostartEnabled
                                onToggled: (on) => app.setAutostart(on)
                            }
                            Toggle {
                                enabled: app.backgroundSupported
                                title: "Seguir en segundo plano al cerrar la ventana"
                                detail: !app.backgroundSupported ? "Tu escritorio no tiene bandeja del sistema: cerrar la ventana cierra LanSpeak."
                                      : Qt.platform.os === "osx" ? "Vuelve a abrirla desde el Dock. Para salir del todo: Cmd+Q."
                                      : "Vuelve a abrirla desde el icono de la bandeja. Para salir del todo: clic derecho › Salir."
                                checked: app.closeToBackground
                                onToggled: (on) => app.setCloseToBackground(on)
                            }
                            Toggle {
                                title: "Modo compacto al minimizar en llamada"
                                detail: "Al minimizar LanSpeak durante una llamada o en una sala aparece una ventana pequeña con quién habla y los controles de voz."
                                property bool on_: app.uiSetting("compactOnMinimize", "1") === "1"
                                checked: on_
                                onToggled: (on) => { app.setUiSetting("compactOnMinimize", on ? "1" : "0"); on_ = on }
                            }

                            Label_ { text: "PRIVACIDAD"; Layout.topMargin: 10 }
                            Toggle {
                                title: "Enviar confirmaciones de lectura"
                                detail: "Los demás ven cuándo has leído sus mensajes (privados y de sala). Que te ha llegado se confirma siempre."
                                checked: app.readReceipts
                                onToggled: (on) => app.setReadReceipts(on)
                            }

                            Label_ { text: "ACTUALIZACIONES"; Layout.topMargin: 10 }
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    Text {
                                        text: "Versión " + updates.currentVersion
                                        color: Theme.text; font.pixelSize: 13; font.weight: Font.Medium
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 5
                                        Icon {
                                            visible: updates.upToDate || updates.available || updates.error !== ""
                                            name: updates.error !== "" ? "triangle-alert" : updates.available ? "download" : "check"
                                            size: 13
                                            color: updates.error !== "" ? Theme.busy : updates.available ? Theme.accent : Theme.online
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            elide: Text.ElideRight
                                            text: updates.state === "checking" ? "Buscando…"
                                                  : updates.error !== "" ? updates.error
                                                  : updates.available ? "Hay una versión nueva: " + updates.latestVersion
                                                  : updates.upToDate ? "Tienes la última versión"
                                                  : "Última comprobación: " + updates.lastCheck
                                            color: updates.error !== "" ? Theme.busy : updates.available ? Theme.accent : Theme.textFaint
                                            font.pixelSize: 11
                                            ToolTip.visible: updates.error !== "" && errHover.hovered
                                            ToolTip.text: updates.error
                                            HoverHandler { id: errHover }
                                        }
                                    }
                                }
                                IconButton {
                                    implicitHeight: 32
                                    icon_: updates.available ? "download" : "rotate-ccw"
                                    text: updates.available ? "Ver" : "Buscar"
                                    enabled: updates.state !== "checking" && updates.state !== "downloading"
                                    onClicked: updates.available ? updatePopup.open() : updates.check()
                                }
                            }
                            Toggle {
                                title: "Buscar automáticamente"
                                detail: "Al abrir LanSpeak y cada 6 horas (GitHub o colegas de la red)."
                                checked: updates.autoCheck
                                onToggled: (on) => updates.setAutoCheck(on)
                            }
                        }
                    }
                }
            }
        }
    }
}

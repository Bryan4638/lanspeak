import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "components"

ApplicationWindow {
    id: win
    width: 1100
    height: 700
    minimumWidth: 760
    minimumHeight: 480
    visible: true
    title: app.appName + " — " + app.nickname
    color: Theme.bg
    font.family: Theme.font

    // Qué se ve a la derecha: "" (inicio) | "chat" (privado) | "room" (mi sala)
    property string view: ""
    function markRoomRead() { if (win.active && win.view === "room" && rooms.myRoomId !== "") rooms.markRead() }
    onViewChanged: Qt.callLater(markRoomRead)
    // Barra lateral plegada (solo iconos y avatares); se recuerda entre sesiones
    property bool sidebarCollapsed: app.uiSetting("sidebarCollapsed", "0") === "1"
    function toggleSidebar() {
        sidebarCollapsed = !sidebarCollapsed
        app.setUiSetting("sidebarCollapsed", sidebarCollapsed ? "1" : "0")
    }
    Shortcut { sequence: "Ctrl+B"; onActivated: win.toggleSidebar() }

    // Modo compacto: ventana flotante pequeña durante una llamada o en una sala
    readonly property bool inVoice: voice.callState === "active" || voice.callState === "outgoing" || rooms.myRoomId !== ""
    property bool compact: false
    property double compactSince: 0
    function enterCompact(hideMain) {
        if (!inVoice) return
        compact = true
        compactSince = Date.now()
        compactWin.placeInitial()
        compactWin.show()
        if (hideMain) win.hide()
    }
    // La ventana principal recibió el foco (lo avisa main.py: `active` también vale para
    // sus ventanitas). Si estaba detrás de otra app con el modo compacto abierto, se
    // vuelve a la ventana completa. El margen evita cerrarlo nada más abrirlo: al
    // retirarse la emergente de llamada, el sistema pasa el foco por la principal.
    function mainFocused() {
        if (compact && Date.now() - compactSince > 800
                && visibility !== Window.Minimized && visibility !== Window.Hidden) {
            compact = false; compactWin.hide()
        }
    }
    function leaveCompact() {
        if (!compact) return
        compact = false
        compactWin.hide()
        win.bringToFront()
    }
    // La llamada terminó en modo compacto: se vuelve a la ventana completa, salvo que se
    // contestara desde la emergente (LanSpeak estaba en segundo plano y ahí se queda).
    property bool compactQuiet: false
    onInVoiceChanged: {
        if (inVoice || !compact) return
        if (compactQuiet) { compact = false; compactWin.hide() }
        else leaveCompact()
    }
    onCompactChanged: if (!compact) compactQuiet = false
    onVisibilityChanged: {
        const v = win.visibility
        if (v === Window.Minimized && inVoice && !compact && app.uiSetting("compactOnMinimize", "1") === "1")
            enterCompact(false)
        else if (compact && v !== Window.Minimized && v !== Window.Hidden) {
            compact = false; compactWin.hide()   // volvió a la ventana completa (Dock, barra de tareas…)
        }
    }
    CompactWindow {
        id: compactWin
        objectName: "compactWindow"
        anchorWindow: win
        onExpandRequested: win.leaveCompact()
    }
    function openPeer(peerId) {
        if (peerId === "") return
        app.openChat(peerId); app.markCurrentRead(); view = "chat"
    }

    Connections {
        target: rooms
        property string lastRoom: ""
        function onRoomChanged() {
            if (rooms.myRoomId !== "" && rooms.myRoomId !== lastRoom) { win.view = "room"; app.openChat("") }
            if (rooms.myRoomId === "" && win.view === "room") win.view = ""
            lastRoom = rooms.myRoomId
        }
        function onPasswordRequired(roomId, name) { passwordDialog.ask(roomId, name) }
        function onNotify(msg) { toast.show(msg) }
        function onRoomMessage(author, text, senderId) {
            if (win.active && win.view === "room" && win.visible) rooms.markRead()
            else {
                sounds.message(senderId)
                toast.show(author + ": " + (text.length > 60 ? text.substring(0, 60) + "…" : text), "message-square")
                if (sounds.isMuted(senderId)) return
                win.alert(0)
                if (!win.active && app.status !== "busy")
                    notifier.notify(author + " · " + rooms.myRoomName, text, "room", "room")
            }
        }
    }

    Connections {
        target: app
        function onNotify(msg) { toast.show(msg) }
        function onIncomingMessage(peerId, name, text, kind) {
            if (win.active && win.view === "chat" && peerId === app.currentId) {
                app.markCurrentRead()
            } else if (kind !== "poke") {  // los toques ya avisan con su ventana y su sonido
                sounds.message(peerId)
                toast.show(name + ": " + (text.length > 60 ? text.substring(0, 60) + "…" : text), "message-circle")
                if (sounds.isMuted(peerId)) return  // silenciado: sin notificación ni rebote
                win.alert(0)  // rebota el icono del dock / parpadea la barra de tareas
                if (!win.active && app.status !== "busy")
                    notifier.notify(name, text, "peer:" + peerId, "msg:" + peerId)
            }
        }
    }
    onActiveChanged: {
        if (active) { app.markCurrentRead(); win.markRoomRead(); notifier.refreshPermission() }
        else if (!voice.globalPtt) voice.setPtt(false)  // si se pierde el foco con Ctrl pulsado
    }

    Connections {
        target: video
        function onError(msg) { toast.show(msg, "triangle-alert") }
    }
    Shortcut {
        sequence: "Ctrl+Shift+V"
        enabled: video.context !== ""
        onActivated: video.toggleCamera()
    }

    Connections {
        target: files
        function onError(msg) { toast.show(msg, "triangle-alert") }
        function onInfo(msg) { toast.show(msg, "play") }
    }
    AvatarEditor { id: avatarEditor; objectName: "avatarEditor" }
    Connections {
        target: avatars
        function onError(msg) { toast.show(msg, "triangle-alert") }
    }
    Connections {
        target: voicemsg
        function onError(msg) { toast.show(msg, "mic-off") }
    }

    Connections {
        target: voice
        function onIncomingCall(name) {
            if (sounds.isMuted(voice.callPeerId)) return  // silenciado: sale el aviso, sin tono ni notificación
            win.alert(0)  // con la app en segundo plano sale además la ventana flotante (CallWindow)
            if (!win.active) notifier.notify("Llamada de " + name, "Llamada de voz entrante · abre LanSpeak para contestar", "call", "call")
        }
        function onCallChanged() { if (voice.callState !== "incoming") notifier.withdraw("call") }
        function onCallEnded(text) { toast.show(text, "phone-off") }
        function onError(msg) { toast.show(msg, "triangle-alert") }
    }
    Shortcut { sequence: "Ctrl+Shift+M"; enabled: voice.callState === "active" || rooms.myRoomId !== ""; onActivated: voice.toggleMute() }
    Shortcut { sequence: "Ctrl+Shift+D"; enabled: voice.callState === "active" || rooms.myRoomId !== ""; onActivated: voice.toggleDeafen() }

    // Cerrar la ventana: seguir en segundo plano (si se puede volver a ella) o salir
    onClosing: (close) => {
        close.accepted = false
        if (app.closeToBackground) { win.hide(); app.hiddenToBackground() }
        else app.quitApp()
    }

    // Notificaciones del sistema: al pulsarlas, traer la ventana y abrir la conversación
    function bringToFront() {
        if (win.visibility === Window.Minimized) win.showNormal()
        win.show(); win.raise(); win.requestActivate()
    }
    Connections {
        target: notifier
        function onActivated(target) {
            win.bringToFront()
            if (target.startsWith("peer:")) win.openPeer(target.substring(5))
            else if (target === "room" && rooms.myRoomId !== "") win.view = "room"
        }
        function onOpenRequested() { win.bringToFront() }
    }

    // Pila de ventanas emergentes (toque, llamada): si coinciden, una debajo de otra
    QtObject {
        id: popupStack
        property var items: []
        function lastExcept(w) {
            const rest = items.filter(it => it !== w)
            return rest.length ? rest[rest.length - 1] : null
        }
        function add(w) { if (items.indexOf(w) < 0) items = items.concat([w]); relayout() }
        function remove(w) { items = items.filter(it => it !== w); relayout() }
        function relayout() {
            let prev = null
            for (const it of items) { it.place(prev); prev = it }
        }
    }
    Connections { target: notifier; function onPopupPositionChanged() { popupStack.relayout() } }

    // Toques: ventana centrada en la pantalla + sonido (y notificación si estoy en otra app)
    PokeDialog { id: pokeDialog; objectName: "pokeDialog" }
    PokeWindow {
        id: pokeWindow
        objectName: "pokeWindow"
        anchorWindow: win
        stack: popupStack
        onReplyRequested: (peerId) => { win.bringToFront(); win.openPeer(peerId) }
    }
    Connections {
        target: pokes
        function onReceived(peerId, name, tint, text, time) {
            pokeWindow.push(peerId, name, tint, text, time)
            win.alert(0)
            if (!win.active) notifier.notify(name + " te ha dado un toque", text !== "" ? text : "Toque", "peer:" + peerId, "poke:" + peerId)
        }
        function onResult(ok, msg) { toast.show(msg, ok ? "bell-ring" : "triangle-alert") }
    }

    ToolTipStyle {}  // estilo de todos los tooltips
    IncomingCallPopup {}
    // Llamada entrante con LanSpeak minimizado o detrás de otras apps
    CallWindow {
        id: callWindow
        objectName: "callWindow"
        anchorWindow: win
        stack: popupStack
        // Mientras se está usando (activa) no se retira, aunque el clic active LanSpeak
        wanted: voice.callState === "incoming" && !(sounds.mutedRevision, sounds.isMuted(voice.callPeerId))
                && (callWindow.active || !win.active || win.visibility === Window.Minimized || win.visibility === Window.Hidden)
        // Contestar desde la emergente no abre LanSpeak: la llamada sigue en la ventanita
        // del modo compacto. Con el modo compacto automático desactivado, sí se abre.
        onAnswered: {
            if (app.uiSetting("compactOnMinimize", "1") === "1") win.answeredFromPopup = true
            else win.bringToFront()
        }
    }
    property bool answeredFromPopup: false
    readonly property string callStateNow: voice.callState
    onCallStateNowChanged: {
        if (callStateNow === "incoming") return
        if (answeredFromPopup && callStateNow === "active") { enterCompact(false); compactQuiet = compact }
        answeredFromPopup = false
    }
    VoiceSettingsPopup {
        id: voiceSettings; objectName: "voiceSettings"
        onPreviewPopup: {
            pokeWindow.queue = []; pokeWindow.hide()
            pokeWindow.push("", "LanSpeak", Theme.accent, "Así se verán los toques y las llamadas en esta posición.", Qt.formatTime(new Date(), "hh:mm"))
        }
    }
    PasswordDialog { id: passwordDialog }
    RoomDialog { id: roomDialog; objectName: "roomDialog" }
    UpdatePopup { id: updatePopup; objectName: "updatePopup" }

    // Esc vuelve al inicio
    Shortcut { sequence: "Esc"; onActivated: { app.openChat(""); win.view = "" } }

    // ------------------------------------------------ menús contextuales
    component MenuEntry: MenuItem {
        id: me_
        property bool danger: false
        height: visible ? implicitHeight : 0
        contentItem: Text { text: me_.text; color: me_.danger ? Theme.busy : Theme.text; font.pixelSize: 13; leftPadding: 6 }
        background: Rectangle { color: me_.highlighted ? Theme.surfaceHover : "transparent"; radius: 6 }
    }
    Menu {
        id: roomMenu
        property string roomId: ""
        property string roomName: ""
        property string role: "none"
        readonly property bool admin: role === "owner" || role === "admin"
        background: Rectangle { implicitWidth: 210; color: Theme.surfaceAlt; radius: Theme.radius; border.color: Theme.border }
        MenuEntry { text: rooms.myRoomId === roomMenu.roomId ? "Ver sala" : "Entrar"; onTriggered: rooms.myRoomId === roomMenu.roomId ? win.view = "room" : rooms.join(roomMenu.roomId) }
        MenuEntry { text: "Crear subsala…"; visible: roomMenu.admin; onTriggered: roomDialog.create(roomMenu.roomId, roomMenu.roomName) }
        MenuEntry { text: "Editar…"; visible: roomMenu.admin && roomMenu.roomId !== "lobby"; onTriggered: roomDialog.edit(roomMenu.roomId) }
        MenuEntry { text: "Vaciar chat…"; onTriggered: confirmClear.askRoom(roomMenu.roomId, roomMenu.roomName) }
        MenuEntry { text: "Eliminar sala"; danger: true; visible: roomMenu.admin && roomMenu.roomId !== "lobby"; onTriggered: confirmDelete.ask(roomMenu.roomId, roomMenu.roomName) }
    }
    Menu {
        id: userMenu
        property string peerId: ""
        property string roomId: ""
        property string name: ""
        property bool connected: true
        property bool canMod: false
        property bool isOwner: false
        property bool targetAdmin: false
        background: Rectangle { implicitWidth: 210; color: Theme.surfaceAlt; radius: Theme.radius; border.color: Theme.border }
        MenuEntry { text: "Enviar mensaje"; onTriggered: win.openPeer(userMenu.peerId) }
        MenuEntry { text: "Dar un toque…"; visible: userMenu.connected; onTriggered: pokeDialog.ask(userMenu.peerId, userMenu.name) }
        MenuEntry {
            readonly property bool isMuted: (sounds.mutedRevision, sounds.isMuted(userMenu.peerId))
            text: isMuted ? "Quitar silencio" : "Silenciar llamadas y mensajes"
            onTriggered: {
                const was = isMuted
                sounds.setMuted(userMenu.peerId, !was)
                toast.show(was ? userMenu.name + " ya no está silenciado" : "Has silenciado a " + userMenu.name, was ? "bell-ring" : "bell-off")
            }
        }
        MenuEntry {
            text: "Llamada privada"
            visible: userMenu.connected && voice.callState === "" && rooms.myRoomId === ""
            onTriggered: { win.openPeer(userMenu.peerId); voice.call(userMenu.peerId) }
        }
        MenuEntry { text: "Vaciar chat…"; onTriggered: confirmClear.askPeer(userMenu.peerId, userMenu.name) }
        MenuEntry { text: "Expulsar de la sala"; visible: userMenu.canMod; danger: true; onTriggered: rooms.kick(userMenu.peerId) }
        MenuEntry { text: "Vetar en esta sala"; visible: userMenu.canMod; danger: true; onTriggered: rooms.setBanned(userMenu.roomId, userMenu.peerId, true) }
        MenuEntry {
            text: userMenu.targetAdmin ? "Quitar admin" : "Hacer admin"
            visible: userMenu.isOwner && userMenu.roomId !== ""
            onTriggered: rooms.setAdmin(userMenu.roomId, userMenu.peerId, !userMenu.targetAdmin)
        }
    }
    // Vaciar un chat (privado o de sala): borra solo la copia de este equipo.
    Popup {
        id: confirmClear
        objectName: "confirmClear"
        property string targetId: ""
        property string targetName: ""
        property bool room: false
        function askPeer(id, name) { targetId = id; targetName = name; room = false; open() }
        function askRoom(id, name) { targetId = id; targetName = name; room = true; open() }
        function accept() {
            if (room) rooms.clearChat(targetId); else app.clearChat(targetId)
            close()
        }
        anchors.centerIn: Overlay.overlay
        width: 380; modal: true; padding: 24
        background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
        Overlay.modal: Rectangle { color: "#99000000" }
        contentItem: ColumnLayout {
            spacing: 12
            Text {
                text: confirmClear.room ? "¿Vaciar el chat de «" + confirmClear.targetName + "»?"
                                        : "¿Vaciar el chat con " + confirmClear.targetName + "?"
                color: Theme.text; font.pixelSize: 17; font.weight: Font.Bold; Layout.fillWidth: true; wrapMode: Text.WordWrap
            }
            Text {
                text: "Se borrarán todos los mensajes de esta conversación en este equipo. "
                      + (confirmClear.room ? "Los demás conservan su copia." : confirmClear.targetName + " conserva su copia.")
                      + " Los archivos ya descargados no se borran. No se puede deshacer."
                color: Theme.textMuted; font.pixelSize: 12; Layout.fillWidth: true; wrapMode: Text.WordWrap
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                IconButton { text: "Cancelar"; onClicked: confirmClear.close() }
                IconButton { objectName: "confirmClearOk"; text: "Vaciar"; primary: true; onClicked: confirmClear.accept() }
            }
        }
    }
    Popup {
        id: confirmDelete
        property string roomId: ""
        property string roomName: ""
        function ask(id, name) { roomId = id; roomName = name; open() }
        anchors.centerIn: Overlay.overlay
        width: 360; modal: true; padding: 24
        background: Rectangle { radius: Theme.radiusLg; color: Theme.surface; border.color: Theme.border }
        Overlay.modal: Rectangle { color: "#99000000" }
        contentItem: ColumnLayout {
            spacing: 12
            Text { text: "¿Eliminar «" + confirmDelete.roomName + "»?"; color: Theme.text; font.pixelSize: 17; font.weight: Font.Bold; Layout.fillWidth: true; wrapMode: Text.WordWrap }
            Text { text: "También se eliminarán sus subsalas y quien esté dentro saldrá."; color: Theme.textMuted; font.pixelSize: 12; Layout.fillWidth: true; wrapMode: Text.WordWrap }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                IconButton { text: "Cancelar"; onClicked: confirmDelete.close() }
                IconButton { text: "Eliminar"; primary: true; onClicked: { rooms.deleteRoom(confirmDelete.roomId); confirmDelete.close() } }
            }
        }
    }

    RowLayout {
        anchors.fill: parent
        spacing: 0
        focus: true

        // Pulsar para hablar: Ctrl mantenido. Las teclas no consumidas por los
        // campos de texto suben hasta aquí.
        // Ctrl en la ventana = pulsar para hablar (salvo que haya tecla global asignada)
        Keys.onPressed: (e) => { if (!voice.globalPtt && e.key === Qt.Key_Control && !e.isAutoRepeat) voice.setPtt(true) }
        Keys.onReleased: (e) => { if (!voice.globalPtt && e.key === Qt.Key_Control && !e.isAutoRepeat) voice.setPtt(false) }

        // ============================================================ SIDEBAR
        Rectangle {
            Layout.preferredWidth: win.sidebarCollapsed ? 64 : 300
            Behavior on Layout.preferredWidth { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
            Layout.fillHeight: true
            color: Theme.surface
            clip: true

            ColumnLayout {
                anchors.fill: parent
                spacing: 0

                // ---- Mi perfil
                Item {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 76

                    Avatar {
                        id: myAvatar
                        x: win.sidebarCollapsed ? (parent.width - width) / 2 : 20
                        TapHandler { onTapped: win.sidebarCollapsed ? statusMenu.popup() : avatarEditor.open() }
                        HoverHandler { id: myAvHover; cursorShape: Qt.PointingHandCursor }
                        ToolTip.visible: myAvHover.hovered && !win.sidebarCollapsed
                        ToolTip.delay: 600
                        ToolTip.text: "Cambiar avatar"
                        anchors.verticalCenter: parent.verticalCenter
                        size: 42
                        name: app.nickname
                        tint: app.avatarColor
                        peerId: avatars.myId
                        status: app.status
                    }
                    Column {
                        visible: !win.sidebarCollapsed
                        anchors.left: myAvatar.right; anchors.leftMargin: 12
                        anchors.right: gearBtn.left; anchors.rightMargin: 8
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 2

                        TextInput {
                            id: nickInput
                            width: parent.width
                            text: app.nickname
                            color: Theme.text
                            font.pixelSize: 15; font.weight: Font.DemiBold
                            selectByMouse: true
                            maximumLength: 32
                            clip: true
                            onEditingFinished: { app.setNickname(text); focus = false }
                            HoverHandler { cursorShape: Qt.IBeamCursor }
                        }
                        Row {
                            spacing: 4
                            Text { text: Theme.statusLabel(app.status); color: Theme.textMuted; font.pixelSize: 12 }
                            Icon { name: "chevron-down"; size: 13; color: Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            TapHandler { onTapped: statusMenu.popup() }
                        }
                    }
                    RoundIcon {
                        id: gearBtn
                        visible: !win.sidebarCollapsed
                        anchors.right: parent.right; anchors.rightMargin: 14
                        anchors.verticalCenter: parent.verticalCenter
                        size: 34; glyph: "settings"
                        tip: "Ajustes de voz"
                        onClicked: voiceSettings.open()
                    }
                    Menu {
                        id: statusMenu
                        background: Rectangle { implicitWidth: 180; color: Theme.surfaceAlt; radius: Theme.radius; border.color: Theme.border }
                        Repeater {
                            model: ["online", "away", "busy"]
                            MenuItem {
                                required property string modelData
                                text: Theme.statusLabel(modelData)
                                onTriggered: app.setStatus(modelData)
                                contentItem: Row {
                                    spacing: 10
                                    leftPadding: 4
                                    StatusDot { status: modelData; anchors.verticalCenter: parent.verticalCenter; border.width: 0 }
                                    Text { text: Theme.statusLabel(modelData); color: Theme.text; font.pixelSize: 13 }
                                }
                                background: Rectangle { color: parent.highlighted ? Theme.surfaceHover : "transparent"; radius: 6 }
                            }
                        }
                        MenuSeparator { contentItem: Rectangle { implicitHeight: 1; color: Theme.border } }
                        MenuItem {
                            text: "Cambiar avatar…"
                            onTriggered: avatarEditor.open()
                            contentItem: Row {
                                spacing: 10
                                leftPadding: 2
                                Icon { name: "smile"; size: 14; color: Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                                Text { text: "Cambiar avatar…"; color: Theme.text; font.pixelSize: 13 }
                            }
                            background: Rectangle { color: parent.highlighted ? Theme.surfaceHover : "transparent"; radius: 6 }
                        }
                        MenuItem {
                            text: "Salir de LanSpeak"
                            onTriggered: app.quitApp()
                            contentItem: Row {
                                spacing: 10
                                leftPadding: 2
                                Icon { name: "log-out"; size: 14; color: Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                                Text { text: "Salir de LanSpeak"; color: Theme.text; font.pixelSize: 13 }
                            }
                            background: Rectangle { color: parent.highlighted ? Theme.surfaceHover : "transparent"; radius: 6 }
                        }
                    }
                }

                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.border }

                // ---- Cabecera del árbol
                RowLayout {
                    visible: !win.sidebarCollapsed
                    Layout.fillWidth: true
                    Layout.leftMargin: 20; Layout.rightMargin: 12; Layout.topMargin: 10
                    Text {
                        Layout.fillWidth: true
                        text: "SALAS"
                        color: Theme.textFaint
                        font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 1.2
                    }
                    RoundIcon { size: 26; glyph: "panel-left-close"; tip: "Plegar la barra lateral (Ctrl+B)"; onClicked: win.toggleSidebar() }
                    RoundIcon { size: 26; glyph: "plus"; tip: "Crear sala"; onClicked: roomDialog.create("", "") }
                }

                // ---- Árbol de salas y gente (estilo TeamSpeak)
                ListView {
                    id: tree
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    model: treeModel
                    boundsBehavior: Flickable.StopAtBounds
                    Layout.topMargin: win.sidebarCollapsed ? 8 : 0
                    ScrollBar.vertical: ScrollBar { policy: win.sidebarCollapsed ? ScrollBar.AlwaysOff : ScrollBar.AsNeeded }

                    delegate: TreeDelegate {
                        width: tree.width
                        compact: win.sidebarCollapsed
                        selected: (kind === "user" && win.view === "chat" && peerId === app.currentId)
                                  || (kind === "room" && win.view === "room" && mine)
                        onClicked: {
                            if (kind === "user" && !mine) win.openPeer(peerId)
                            else if (kind === "room" && mine) win.view = "room"
                        }
                        onActivated: if (kind === "room") rooms.join(roomId)
                        onMenuRequested: {
                            if (kind === "room") {
                                roomMenu.roomId = roomId; roomMenu.roomName = name
                                roomMenu.role = rooms.roleIn(roomId)
                                roomMenu.popup()
                            } else if (kind === "user" && !mine) {
                                userMenu.peerId = peerId; userMenu.roomId = roomId; userMenu.name = name
                                userMenu.connected = connected
                                userMenu.canMod = roomId !== "" && rooms.canModerate(roomId, peerId)
                                userMenu.isOwner = roomId !== "" && rooms.roleIn(roomId) === "owner"
                                userMenu.targetAdmin = role === "admin"
                                userMenu.popup()
                            }
                        }
                    }

                    Text {
                        anchors.bottom: parent.bottom
                        anchors.bottomMargin: 12
                        anchors.horizontalCenter: parent.horizontalCenter
                        visible: peersModel.onlineCount === 0 && !win.sidebarCollapsed
                        width: parent.width - 48
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        text: "Aún no hay nadie más.\nAbre LanSpeak en otro equipo de la red."
                        color: Theme.textFaint
                        font.pixelSize: 12
                    }
                }

                // ---- Actualización disponible
                UpdateCard {
                    Layout.fillWidth: true
                    Layout.leftMargin: 12; Layout.rightMargin: 12; Layout.bottomMargin: 10
                    visible: updates.showBanner && !win.sidebarCollapsed
                    onDetailsRequested: updatePopup.open()
                }

                // ---- Llamada en curso
                VoiceBar {
                    Layout.fillWidth: true
                    visible: (voice.callState === "active" || voice.callState === "outgoing" || rooms.myRoomId !== "") && !win.sidebarCollapsed
                    onOpenChat: (peerId) => win.openPeer(peerId)
                    onOpenRoom: win.view = "room"
                }

                // ---- Plegada: controles de voz, ajustes y desplegar
                Rectangle { visible: win.sidebarCollapsed; Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.border }
                ColumnLayout {
                    visible: win.sidebarCollapsed
                    Layout.alignment: Qt.AlignHCenter
                    Layout.topMargin: 10; Layout.bottomMargin: 12
                    spacing: 8
                    readonly property bool inVoice: voice.callState === "active" || voice.callState === "outgoing" || rooms.myRoomId !== ""
                    RoundIcon {
                        visible: parent.inVoice
                        Layout.alignment: Qt.AlignHCenter
                        size: 36; glyph: voice.muted ? "mic-off" : "mic"
                        danger: voice.muted
                        tip: voice.muted ? "Activar micrófono" : "Silenciar micrófono"
                        onClicked: voice.toggleMute()
                    }
                    RoundIcon {
                        visible: parent.inVoice
                        Layout.alignment: Qt.AlignHCenter
                        size: 36; glyph: voice.deafened ? "headphone-off" : "headphones"
                        danger: voice.deafened
                        tip: voice.deafened ? "Dejar de estar ensordecido" : "Ensordecer"
                        onClicked: voice.toggleDeafen()
                    }
                    RoundIcon {
                        visible: parent.inVoice
                        Layout.alignment: Qt.AlignHCenter
                        size: 36; glyph: "phone-off"; danger: true
                        tip: voice.callState !== "" ? "Colgar" : "Salir de la sala"
                        onClicked: voice.callState !== "" ? voice.hangup() : rooms.leave()
                    }
                    Rectangle { visible: parent.inVoice; Layout.alignment: Qt.AlignHCenter; width: 28; height: 1; color: Theme.border }
                    RoundIcon { Layout.alignment: Qt.AlignHCenter; size: 34; glyph: "settings"; tip: "Ajustes"; onClicked: voiceSettings.open() }
                    RoundIcon { Layout.alignment: Qt.AlignHCenter; size: 34; glyph: "panel-left-open"; tip: "Desplegar la barra lateral (Ctrl+B)"; onClicked: win.toggleSidebar() }
                }

                // ---- Conexión manual
                Rectangle { visible: !win.sidebarCollapsed; Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.border }
                ColumnLayout {
                    visible: !win.sidebarCollapsed
                    Layout.fillWidth: true
                    Layout.margins: 14
                    spacing: 8

                    TextField {
                        id: manualField
                        Layout.fillWidth: true
                        placeholderText: "Conectar por IP:puerto"
                        placeholderTextColor: Theme.textFaint
                        color: Theme.text
                        font.pixelSize: 13
                        leftPadding: 12
                        background: Rectangle {
                            implicitHeight: 36
                            radius: Theme.radius
                            color: Theme.surfaceAlt
                            border.color: manualField.activeFocus ? Theme.accent : Theme.border
                        }
                        onAccepted: { app.connectManual(text); text = "" }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Tu dirección: " + app.localAddress
                        color: Theme.textFaint
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                }
            }
        }

        Rectangle { Layout.preferredWidth: 1; Layout.fillHeight: true; color: Theme.border }

        // ======================================================= ÁREA PRINCIPAL
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            // ---- Estado vacío: radar buscando
            Item {
                anchors.fill: parent
                visible: win.view === "" || (win.view === "chat" && app.currentId === "")

                Item {
                    id: radar
                    width: 200; height: 200
                    anchors.centerIn: parent
                    anchors.verticalCenterOffset: -40

                    Repeater {
                        model: 3
                        Rectangle {
                            required property int index
                            anchors.centerIn: parent
                            width: 200; height: 200; radius: 100
                            color: "transparent"
                            border.color: Theme.accent
                            border.width: 2
                            scale: 0.2; opacity: 0
                            // Solo con la ventana en uso y el radar a la vista: una animación infinita
                            // obliga a redibujar la ventana entera en cada refresco, aunque esté
                            // tapada por otra vista, minimizada o detrás de otra aplicación.
                            readonly property bool pulsing: radar.visible && win.active
                                                            && win.visibility !== Window.Minimized
                                                            && win.visibility !== Window.Hidden
                            onPulsingChanged: if (!pulsing) { scale = 0.2; opacity = 0 }
                            SequentialAnimation on scale {
                                running: pulsing
                                loops: Animation.Infinite
                                PauseAnimation { duration: index * 800 }
                                NumberAnimation { from: 0.2; to: 1; duration: 2400; easing.type: Easing.OutCubic }
                            }
                            SequentialAnimation on opacity {
                                running: pulsing
                                loops: Animation.Infinite
                                PauseAnimation { duration: index * 800 }
                                NumberAnimation { from: 0.8; to: 0; duration: 2400 }
                            }
                        }
                    }
                    Avatar {
                        anchors.centerIn: parent
                        size: 64
                        name: app.nickname
                        tint: app.avatarColor
                        peerId: avatars.myId
                    }
                }
                Column {
                    anchors.top: radar.bottom; anchors.topMargin: 24
                    anchors.horizontalCenter: parent.horizontalCenter
                    spacing: 8
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: peersModel.onlineCount === 0 ? "Buscando colegas en la red…"
                              : peersModel.onlineCount === 1 ? "1 colega en la red"
                              : peersModel.onlineCount + " colegas en la red"
                        color: Theme.text
                        font.pixelSize: 20; font.weight: Font.DemiBold
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: "Doble clic en una sala para entrar · clic en alguien para chatear"
                        color: Theme.textMuted
                        font.pixelSize: 13
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: "Tu huella: " + app.fingerprint
                        color: Theme.textMuted
                        font.pixelSize: 13
                        font.family: Theme.mono
                    }
                }
            }

            // ---- Conversación
            ChatView {
                anchors.fill: parent
                visible: win.view === "chat" && app.currentId !== ""
            }

            // ---- Sala
            RoomView {
                anchors.fill: parent
                visible: win.view === "room" && rooms.myRoomId !== ""
                onEditRequested: (roomId) => roomDialog.edit(roomId)
            }
        }
    }

    // ---- Toast
    Rectangle {
        id: toast
        property alias text: toastText.text
        property string icon: ""
        function show(msg, icon) {
            toast.icon = icon || ""
            if (msg.startsWith("⚠")) { msg = msg.replace(/^⚠\uFE0F?\s*/, ""); toast.icon = "triangle-alert" }
            text = msg; opacity = 1; toastTimer.restart()
        }
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top
        anchors.topMargin: 76
        width: Math.min(toastRow.implicitWidth + 32, win.width - 40)
        height: 40
        radius: 20
        color: Theme.surfaceAlt
        border.color: Theme.border
        opacity: 0
        visible: opacity > 0
        Behavior on opacity { NumberAnimation { duration: 200 } }
        Row {
            id: toastRow
            anchors.centerIn: parent
            spacing: 8
            Icon {
                name: toast.icon
                size: 16
                anchors.verticalCenter: parent.verticalCenter
                color: toast.icon === "triangle-alert" ? Theme.away : Theme.accent
            }
            Text {
                id: toastText
                anchors.verticalCenter: parent.verticalCenter
                width: Math.min(implicitWidth, win.width - 100)
                elide: Text.ElideRight
                color: Theme.text; font.pixelSize: 13
            }
        }
        Timer { id: toastTimer; interval: 3000; onTriggered: toast.opacity = 0 }
    }
}

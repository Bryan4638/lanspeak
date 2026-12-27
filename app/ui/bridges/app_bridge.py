"""Puente entre el núcleo asyncio y QML (propiedades + slots)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication

from app import config
from app.core.chat import ChatMessage
from app.core import autostart
from app.core.node import Node
from app.core.peers import PeerState
from app.ui.bridges.messages_model import MessagesModel, last_seen_label, when_label
from app.ui.bridges.peers_model import PeersModel, avatar_color, display_status

TYPING_VISIBLE_MS = 4000


EMOJI_FILE = Path(__file__).resolve().parents[1] / "assets" / "emojis.json"

class AppBridge(QObject):
    nicknameChanged = Signal()
    statusChanged = Signal()
    currentChanged = Signal()
    typingChanged = Signal()
    networkChanged = Signal()
    notify = Signal(str)  # mensajes tipo "toast"
    # Mensaje entrante: (peerId, nombre, texto). QML decide si alertar/marcar leído.
    incomingMessage = Signal(str, str, str, str)  # peerId, nombre, texto, tipo ("" | "poke")

    def __init__(self, node: Node, peers_model: PeersModel, messages_model: MessagesModel, parent=None) -> None:
        super().__init__(parent)
        self._node = node
        self._peers = peers_model
        self._msgs = messages_model
        self._tasks: set[asyncio.Task] = set()
        self._current: str = ""
        self._typing = False
        self._typing_timer = QTimer(self, singleShot=True, interval=TYPING_VISIBLE_MS)
        self._typing_timer.timeout.connect(lambda: self._set_typing(False))

        node.peers.on_update(self._peer_updated)
        node.peers.on_remove(self._peer_removed)
        node.chat.on_message.append(self._chat_message)
        node.chat.on_status.append(self._chat_status)
        node.chat.on_reaction.append(lambda peer, mid: self._msgs.refresh_reactions(mid))
        node.chat.on_typing.append(self._chat_typing)
        node.chat.on_cleared.append(self._chat_cleared)

        # Colegas con historial: visibles en la lista aunque estén desconectados.
        for peer_id, name in node.db.chat_peers():
            self._peers.upsert(PeerState(peer_id, name))
        for peer_id, n in node.chat.unread_counts().items():
            self._peers.set_unread(peer_id, n)

    def _run(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------ eventos núcleo
    def _peer_updated(self, p: PeerState) -> None:
        self._peers.upsert(p)
        if p.peer_id == self._current:
            self.currentChanged.emit()

    def _peer_removed(self, peer_id: str) -> None:
        old = self._peers.get(peer_id)
        if old and (self._node.db.messages(peer_id, 1) or peer_id == self._current):
            self._peers.upsert(PeerState(peer_id, old.name))  # queda como desconectado
        else:
            self._peers.remove(peer_id)
        if peer_id == self._current:
            self._set_typing(False)
            self.currentChanged.emit()

    def _chat_message(self, m: ChatMessage) -> None:
        self._msgs.append(m)
        if m.outgoing:
            return
        if self._peers.get(m.peer_id) is None:
            self._peers.upsert(PeerState(m.peer_id, "?"))
        if m.peer_id == self._current:
            self._set_typing(False)
        self._peers.set_unread(m.peer_id, self._peers.unread(m.peer_id) + 1)
        p = self._peers.get(m.peer_id)
        self.incomingMessage.emit(m.peer_id, p.name if p else "?", m.text, m.kind)

    def _chat_cleared(self, peer_id: str) -> None:
        self._peers.set_unread(peer_id, 0)
        if peer_id == self._msgs.peer_id:
            self._msgs.load(peer_id, [])

    def _chat_status(self, peer_id: str, mid: str, status: str) -> None:
        if peer_id == self._msgs.peer_id:
            self._msgs.update_status(mid, status)

    def _chat_typing(self, peer_id: str) -> None:
        if peer_id == self._current:
            self._set_typing(True)
            self._typing_timer.start()

    def _set_typing(self, v: bool) -> None:
        if self._typing != v:
            self._typing = v
            self.typingChanged.emit()

    # --------------------------------------------------------- propiedades
    @Property(str, constant=True)
    def appName(self) -> str:
        return config.APP_NAME

    @Property(str, constant=True)
    def appVersion(self) -> str:
        return config.APP_VERSION

    @Property(str, notify=nicknameChanged)
    def nickname(self) -> str:
        return self._node.nickname

    @Property(str, notify=statusChanged)
    def status(self) -> str:
        return self._node.status

    @Property(str, constant=True)
    def fingerprint(self) -> str:
        return self._node.identity.fingerprint

    @Property(str, constant=True)
    def avatarColor(self) -> str:
        return avatar_color(self._node.identity.peer_id)

    def network_ready(self) -> None:
        """Llamar tras node.start(): el puerto TCP ya es conocido."""
        self.networkChanged.emit()

    @Property(str, notify=networkChanged)
    def localAddress(self) -> str:
        return f"{', '.join(self._node.addresses)} : {self._node.peers.port}"

    # --- conversación abierta
    def _cur(self) -> PeerState | None:
        return self._peers.get(self._current) if self._current else None

    @Property(str, notify=currentChanged)
    def currentId(self) -> str:
        return self._current

    @Property(str, notify=currentChanged)
    def currentName(self) -> str:
        p = self._cur()
        return p.name if p else ""

    @Property(str, notify=currentChanged)
    def currentStatus(self) -> str:
        p = self._cur()
        return display_status(p) if p else "offline"

    @Property(bool, notify=currentChanged)
    def currentConnected(self) -> bool:
        p = self._cur()
        return bool(p and p.connected)

    @Property(str, notify=currentChanged)
    def currentColor(self) -> str:
        return avatar_color(self._current) if self._current else "#7C5CFF"

    @Property(str, notify=currentChanged)
    def currentFingerprint(self) -> str:
        p = self._cur()
        return p.fingerprint if p else ""

    @Property(str, notify=currentChanged)
    def currentAddress(self) -> str:
        p = self._cur()
        if not p or not p.address:
            return "—"
        return f"{p.address}:{p.port}" if p.port else p.address

    @Property(str, notify=currentChanged)
    def currentLastSeen(self) -> str:
        p = self._cur()
        if not self._current or (p and p.connected):
            return ""
        return last_seen_label(self._node.db.last_seen(self._current))

    @Property(int, notify=currentChanged)
    def currentLatency(self) -> int:
        p = self._cur()
        return p.latency_ms if p and p.latency_ms is not None else -1

    @Property(bool, notify=typingChanged)
    def peerTyping(self) -> bool:
        return self._typing

    # ------------------------------------------------------------ acciones
    # Abrir al iniciar sesión (solo la app instalada). Activado por defecto la 1.ª vez.
    autostartChanged = Signal()

    def _init_autostart(self) -> None:
        if autostart.supported() and self._node.db.get("autostart.initialized") != "1":
            autostart.set_enabled(True)
            self._node.db.set("autostart.initialized", "1")

    @Property(bool, constant=True)
    def autostartSupported(self) -> bool:
        return autostart.supported()

    @Property(bool, notify=autostartChanged)
    def autostartEnabled(self) -> bool:
        return autostart.supported() and autostart.is_enabled()

    @Slot(bool)
    def setAutostart(self, on: bool) -> None:
        if autostart.supported():
            autostart.set_enabled(on)
            self.autostartChanged.emit()

    # ---- Privacidad: confirmaciones de lectura
    readReceiptsChanged = Signal()

    @Property(bool, notify=readReceiptsChanged)
    def readReceipts(self) -> bool:
        return self._node.chat.send_read_receipts

    @Slot(bool)
    def setReadReceipts(self, on: bool) -> None:
        self._node.set_read_receipts(on)
        self.readReceiptsChanged.emit()

    # ---- Info de un mensaje propio: entregado / visto / descargado por persona
    @Slot(str, bool, result="QVariantMap")
    def messageInfo(self, mid: str, room: bool) -> dict:
        db, me = self._node.db, self._node.identity.peer_id
        if room:
            row = db.room_message(mid)
            if not row or row[2] != me:
                return {}
            ts, fid = row[5], row[6]
        else:
            row = db.message(mid)
            if not row or not row[2]:
                return {}
            ts, fid = row[4], row[6]
        names = {}
        if room:  # nombre con el que cada uno firmó en la sala
            for r in db.room_messages(row[1], 500):
                names[r[2]] = r[3]
        receipts = {r["peer_id"]: r for r in db.receipts(mid)}
        if fid and fid != mid:
            for r in db.receipts(fid):
                receipts.setdefault(r["peer_id"], {"peer_id": r["peer_id"], "delivered": None, "read": None})
                receipts[r["peer_id"]]["downloaded"] = r["downloaded"]
        if not room and row[1] not in receipts:  # mensajes antiguos: solo el estado, sin hora
            receipts[row[1]] = {"peer_id": row[1], "delivered": None, "read": None, "downloaded": None,
                                "legacy": row[5]}
        people = []
        for pid, r in receipts.items():
            p = self._node.peers.peers.get(pid)
            legacy = r.get("legacy", "")
            people.append({
                "peerId": pid, "name": p.name if p else names.get(pid, pid[:8]), "color": avatar_color(pid),
                "delivered": when_label(r.get("delivered")) or ("sí" if legacy in ("delivered", "read") else ""),
                "read": when_label(r.get("read")) or ("sí" if legacy == "read" else ""),
                "downloaded": when_label(r.get("downloaded")),
                "_order": (0 if r.get("read") or legacy == "read" else 1 if r.get("delivered") else 2,
                           -(r.get("read") or r.get("delivered") or 0)),
            })
        people.sort(key=lambda x: x.pop("_order"))
        return {"sent": when_label(ts), "isFile": bool(fid), "room": room, "people": people,
                "readReceipts": self._node.chat.send_read_receipts}

    # ---- Segundo plano: cerrar la ventana no cierra LanSpeak
    quitRequested = Signal()        # salir de verdad (menú, bandeja, Cmd+Q)
    wentToBackground = Signal()     # la ventana se ocultó (Python avisa la 1.ª vez)
    backgroundChanged = Signal()
    background_supported = False    # lo fija main.py: macOS (Dock) o bandeja disponible

    @Property(bool, constant=True)
    def backgroundSupported(self) -> bool:
        return self.background_supported

    @Property(bool, notify=backgroundChanged)
    def closeToBackground(self) -> bool:
        return self.background_supported and (self._node.db.get("ui.closeToBackground", "1") or "1") == "1"

    @Slot(bool)
    def setCloseToBackground(self, on: bool) -> None:
        self._node.db.set("ui.closeToBackground", "1" if on else "0")
        self.backgroundChanged.emit()

    @Slot()
    def quitApp(self) -> None:
        self.quitRequested.emit()

    @Slot()
    def hiddenToBackground(self) -> None:
        self.wentToBackground.emit()

    # ---- Emojis (selector): lista generada por scripts/gen_emojis.py
    _emojis: dict | None = None

    @Property("QVariantMap", constant=True)
    def emojiData(self) -> dict:
        if AppBridge._emojis is None:
            try:
                AppBridge._emojis = json.loads(EMOJI_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                AppBridge._emojis = {"groups": [], "emojis": []}
        return AppBridge._emojis

    emojiRecentChanged = Signal()

    @Property(list, notify=emojiRecentChanged)
    def emojiRecent(self) -> list:
        raw = self._node.db.get("ui.emoji.recent", "") or ""
        return [e for e in raw.split(" ") if e]

    @Slot(str)
    def useEmoji(self, e: str) -> None:
        rec = [e] + [x for x in self.emojiRecent if x != e]
        self._node.db.set("ui.emoji.recent", " ".join(rec[:32]))
        self.emojiRecentChanged.emit()

    # Preferencias de la interfaz (barra lateral plegada, etc.)
    @Slot(str, str, result=str)
    def uiSetting(self, key: str, default: str) -> str:
        return self._node.db.get("ui." + key, default) or default

    @Slot(str, str)
    def setUiSetting(self, key: str, value: str) -> None:
        self._node.db.set("ui." + key, value)

    @Slot(str)
    def setNickname(self, nick: str) -> None:
        async def go():
            await self._node.set_nickname(nick)
            self.nicknameChanged.emit()
        self._run(go())

    @Slot(str)
    def setStatus(self, status: str) -> None:
        async def go():
            await self._node.set_status(status)
            self.statusChanged.emit()
        self._run(go())

    @Slot(str)
    def connectManual(self, target: str) -> None:
        host, _, port = target.strip().rpartition(":")
        if not host or not port.isdigit():
            self.notify.emit("Formato esperado: IP:puerto (ej. 192.168.1.20:50123)")
            return
        self._node.peers.connect_manual(host, int(port))
        self.notify.emit(f"Conectando con {host}:{port}…")

    @Slot(str)
    def openChat(self, peer_id: str) -> None:
        if peer_id == self._current:
            return
        self._current = peer_id
        self._set_typing(False)
        self._msgs.load(peer_id or None, self._node.chat.history(peer_id) if peer_id else [])
        self.currentChanged.emit()

    @Slot(str)
    def clearChat(self, peer_id: str) -> None:
        """Vacía la conversación con ese colega, solo en este equipo."""
        async def go() -> None:
            n = await self._node.clear_chat(peer_id)
            self.notify.emit("Chat vaciado" if n else "El chat ya estaba vacío")
        if peer_id:
            self._run(go())

    @Slot()
    def markCurrentRead(self) -> None:
        peer_id = self._current
        if not peer_id or not self._peers.unread(peer_id):
            return
        self._peers.set_unread(peer_id, 0)
        self._run(self._node.chat.mark_read(peer_id))

    @Slot(str, str)
    def sendMessage(self, text: str, reply_to: str = "") -> None:
        if self._current and text.strip():
            self._run(self._node.chat.send_text(self._current, text, reply_to or None))

    @Slot(str)
    def copyText(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)

    @Slot(str, str)
    def react(self, mid: str, emoji: str) -> None:
        if self._current:
            self._run(self._node.chat.react(self._current, mid, emoji))

    @Slot()
    def userTyping(self) -> None:
        p = self._cur()
        if p and p.connected:
            self._run(self._node.chat.notify_typing(p.peer_id))

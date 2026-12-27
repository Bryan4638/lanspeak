"""Puente QML para las salas (expuesto como `rooms`)."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime

from PySide6.QtCore import QAbstractListModel, QByteArray, QModelIndex, Property, QObject, Qt, QTimer, QUrl, Signal, Slot

from app.core.avatars import clean_room_icon
from app.core.node import Node
from app.core.rooms import LOBBY_ID, Room, RoomError, RoomMessage
from app.ui.bridges.files_bridge import FILE_ROLES, file_role
from app.ui.bridges.messages_model import (day_label, group_reactions, last_seen_label, receipt_state,
                                           reply_view)
from app.ui.bridges.peers_model import PeersModel, avatar_color
from app.ui.bridges.tree_model import Row, TreeModel

KEEP_ICON = "-"   # updateRoom sin icono indicado: no tocarlo

LEFT_REASONS = {
    "kicked": "Te han expulsado de «{room}»",
    "banned": "Te han vetado en «{room}»",
    "deleted": "La sala «{room}» se ha eliminado",
}


class RoomMessagesModel(QAbstractListModel):
    """Chat de la sala: como el privado pero con autor y color por persona."""

    ROLES = ["mid", "text", "outgoing", "time", "senderName", "senderColor", "day", "grouped",
             "reply", "reactions", "receipt"] + FILE_ROLES

    def __init__(self, me: str, parent=None, file_lookup=lambda fid: None,
                 reactions_lookup=lambda mid: [], name_lookup=lambda pid: pid[:6],
                 receipt_lookup=lambda mid: (0, 0, 0)) -> None:
        super().__init__(parent)
        self._me = me
        self._receipts = receipt_lookup
        self._file_lookup = file_lookup
        self._reactions = reactions_lookup
        self._name = name_lookup
        self._items: list[RoomMessage] = []
        self.room_id: str | None = None

    def roleNames(self):
        return {Qt.UserRole + 1 + i: QByteArray(n.encode()) for i, n in enumerate(self.ROLES)}

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        i = index.row()
        if not index.isValid() or not 0 <= i < len(self._items):
            return None
        m, prev = self._items[i], (self._items[i - 1] if i > 0 else None)
        name = self.ROLES[role - Qt.UserRole - 1] if Qt.UserRole < role <= Qt.UserRole + len(self.ROLES) else None
        if name in FILE_ROLES:
            return file_role(self._file_lookup(m.fid) if m.fid else None, m.fid, name)
        if name == "mid":
            return m.mid
        if name == "text":
            return m.text
        if name == "outgoing":
            return m.sender_id == self._me
        if name == "time":
            return datetime.fromtimestamp(m.ts).strftime("%H:%M")
        if name == "senderName":
            return m.sender_name
        if name == "senderColor":
            return avatar_color(m.sender_id)
        if name == "day":
            label = day_label(m.ts)
            return label if prev is None or day_label(prev.ts) != label else ""
        if name == "grouped":
            return bool(prev and prev.sender_id == m.sender_id and m.ts - prev.ts < 120
                        and day_label(prev.ts) == day_label(m.ts) and not m.reply)
        if name == "reply":
            return reply_view(m.reply, self._me, self._room_name)
        if name == "reactions":
            return group_reactions(self._reactions(m.mid), self._me, self._room_name)
        if name == "receipt":
            return receipt_state(self._receipts(m.mid)) if m.sender_id == self._me else ""
        return None

    def _room_name(self, pid: str) -> str:
        # Nombre con el que firmó en la sala (si no, el del colega conectado)
        m = next((x for x in reversed(self._items) if x.sender_id == pid), None)
        return m.sender_name if m else self._name(pid)

    @Slot(str, result=int)
    def indexOfMid(self, mid: str) -> int:
        return next((i for i in range(len(self._items) - 1, -1, -1) if self._items[i].mid == mid), -1)

    def refresh_reactions(self, mid: str) -> None:
        self._refresh_role(mid, "reactions")

    def refresh_receipt(self, mid: str) -> None:
        self._refresh_role(mid, "receipt")

    def _refresh_role(self, mid: str, role: str) -> None:
        i = self.indexOfMid(mid)
        if i >= 0:
            idx = self.index(i)
            self.dataChanged.emit(idx, idx, [Qt.UserRole + 1 + self.ROLES.index(role)])

    def load(self, room_id: str | None, items: list[RoomMessage]) -> None:
        self.beginResetModel()
        self.room_id, self._items = room_id, list(items)
        self.endResetModel()

    def refresh_file(self, fid: str) -> None:
        for i in range(len(self._items) - 1, -1, -1):
            if self._items[i].fid == fid:
                idx = self.index(i)
                self.dataChanged.emit(idx, idx)
                return

    def append(self, m: RoomMessage) -> None:
        if m.room_id != self.room_id:
            return
        n = len(self._items)
        self.beginInsertRows(QModelIndex(), n, n)
        self._items.append(m)
        self.endInsertRows()


class RoomsBridge(QObject):
    roomChanged = Signal()  # mi sala o sus datos
    busyChanged = Signal()
    speakingChanged = Signal()
    passwordRequired = Signal(str, str)  # (roomId, nombre)
    notify = Signal(str)
    roomMessage = Signal(str, str, str)  # (autor, texto, id del autor) de otros, para avisos

    def __init__(self, node: Node, peers_model: PeersModel, parent=None) -> None:
        super().__init__(parent)
        self._node = node
        self._r = node.rooms
        self._peers = peers_model
        self.tree = TreeModel(self)
        self.messages = RoomMessagesModel(node.identity.peer_id, self, file_lookup=node.files.get,
                                          reactions_lookup=node.db.reactions,
                                          name_lookup=lambda pid: node.peers.peers[pid].name if pid in node.peers.peers else "?",
                                          receipt_lookup=node.db.receipt_counts)
        self._tasks: set[asyncio.Task] = set()
        self._busy = False
        self._speaking: set[str] = set()
        self._lat: dict[str, list[int]] = {}  # últimas medidas de latencia por colega

        # Recalcular el árbol como mucho cada 50 ms (agrupa ráfagas de eventos)
        self._rebuild_timer = QTimer(self, singleShot=True, interval=50)
        self._rebuild_timer.timeout.connect(self._rebuild)

        self._icon_rev = 0
        self._r.on_changed.append(self._changed)
        self._r.on_message.append(self._message)
        self._r.on_reaction.append(self.messages.refresh_reactions)
        self._r.on_receipt.append(self.messages.refresh_receipt)
        self._r.on_left.append(self._left)
        self._r.on_cleared.append(self._cleared)
        node.room_voice.on_speaking.append(self._speaking_changed)
        node.room_voice.on_mode.append(lambda sn: self.roomChanged.emit())
        node.peers.on_update(lambda p: self.schedule())
        node.peers.on_remove(lambda pid: self.schedule())
        peers_model.dataChanged.connect(lambda *a: self.schedule())
        peers_model.rowsInserted.connect(lambda *a: self.schedule())
        peers_model.rowsRemoved.connect(lambda *a: self.schedule())
        self._rebuild()

    def _run(self, coro, *, busy: bool = False) -> None:
        async def wrapped():
            if busy:
                self._set_busy(True)
            try:
                await coro
            except RoomError as e:
                self.notify.emit(f"⚠ {e}")
            finally:
                if busy:
                    self._set_busy(False)
        t = asyncio.ensure_future(wrapped())
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def _set_busy(self, v: bool) -> None:
        self._busy = v
        self.busyChanged.emit()

    def schedule(self) -> None:
        if not self._rebuild_timer.isActive():
            self._rebuild_timer.start()

    # ------------------------------------------------------------ eventos
    def _changed(self) -> None:
        self._icon_rev += 1
        self.schedule()
        self.roomChanged.emit()

    @Slot()
    def markRead(self) -> None:
        """La sala está a la vista (ventana activa): confirma los mensajes como vistos."""
        self._r.mark_read()

    def _message(self, m: RoomMessage) -> None:
        self.messages.append(m)
        if m.sender_id != self._node.identity.peer_id:
            self.roomMessage.emit(m.sender_name, m.text, m.sender_id)

    def _cleared(self, room_id: str) -> None:
        if room_id == self._r.my_room:
            self.messages.load(room_id, [])

    @Slot(str)
    def clearChat(self, room_id: str) -> None:
        """Vacía el chat guardado de esa sala, solo en este equipo."""
        async def go() -> None:
            n = await self._node.clear_room_chat(room_id)
            self.notify.emit("Chat de la sala vaciado" if n else "El chat de la sala ya estaba vacío")
        if room_id:
            self._run(go())

    def _left(self, room_id: str, reason: str) -> None:
        room = self._r.state.rooms.get(room_id)
        text = LEFT_REASONS.get(reason)
        if text:
            self.notify.emit(text.format(room=room.name if room else "?"))
        self.messages.load(None, [])
        self.roomChanged.emit()

    def _speaking_changed(self, peer_id: str, v: bool) -> None:
        (self._speaking.add if v else self._speaking.discard)(peer_id)
        self.speakingChanged.emit()
        self.schedule()

    # -------------------------------------------------------- árbol
    LAT_SAMPLES = 3

    def _latency(self, pid: str, p) -> int:
        """Media de las últimas medidas: un pico aislado no pone a nadie en rojo."""
        ms = getattr(p, "latency_ms", None) if p and p.connected else None
        if ms is None:
            self._lat.pop(pid, None)
            return -1
        hist = self._lat.setdefault(pid, [])
        if not hist or hist[-1] != ms:  # el árbol se recalcula a menudo: no repetir la misma medida
            hist.append(ms)
            del hist[:-self.LAT_SAMPLES]
        return round(sum(hist) / len(hist))
    def _peer_name(self, peer_id: str) -> str:
        if peer_id == self._node.identity.peer_id:
            return self._node.nickname
        p = self._peers.get(peer_id)
        return p.name if p else peer_id[:8]

    def _rebuild(self) -> None:
        st, me = self._r.state, self._node.identity.peer_id
        rows: list[Row] = []
        placed: set[str] = set()

        def user_row(pid: str, room: Room, depth: int) -> Row:
            pres = self._r.presence.get(pid)
            is_me = pid == me
            p = self._peers.get(pid)
            role = st.role(room.id, pid)
            return Row(
                key=f"u:{pid}", kind="user", depth=depth, roomId=room.id, peerId=pid,
                name=self._peer_name(pid), color=avatar_color(pid),
                status=self._node.status if is_me else (p.status if p else "online"),
                speaking=(pid in self._speaking) if not is_me else False,
                muted=self._r.muted if is_me else bool(pres and pres.muted),
                deafened=self._r.deafened if is_me else bool(pres and pres.deafened),
                mine=is_me, role=role if role in ("owner", "admin") else "",
                unread=self._peers.unread(pid),
                latency=-1 if is_me else self._latency(pid, p),
            )

        def add_room(room: Room, depth: int) -> None:
            members = sorted(self._r.members(room.id), key=lambda pid: self._peer_name(pid).lower())
            my_role = st.role(room.id, me)
            rows.append(Row(
                key=f"r:{room.id}", kind="room", depth=depth, roomId=room.id, name=room.name,
                subtitle=room.topic, locked=room.has_password, mine=self._r.my_room == room.id,
                count=len(members), role=my_role if my_role != "none" else "",
                # en salas con límite, "status" muestra la ocupación (3/5)
                status=f"{len(members)}/{room.max_users}" if room.max_users else "",
            ))
            for pid in members:
                rows.append(user_row(pid, room, depth + 1))
                placed.add(pid)
            for child in st.children(room.id):
                add_room(child, depth + 1)

        add_room(st.rooms[LOBBY_ID], 0)
        for room in st.children(None):
            add_room(room, 0)

        # Gente fuera de las salas
        online = [p for p in self._peers._items if p.visible and p.peer_id not in placed]
        offline = [p for p in self._peers._items if not p.visible and p.peer_id not in placed]
        rows.append(Row(key="s:online", kind="section", name="EN LÍNEA — SIN SALA", count=len(online)))
        for p in online:
            rows.append(Row(key=f"u:{p.peer_id}", kind="user", peerId=p.peer_id, name=p.name,
                            color=avatar_color(p.peer_id), status=p.status, connected=p.connected,
                            unread=self._peers.unread(p.peer_id), latency=self._latency(p.peer_id, p)))
        if offline:
            rows.append(Row(key="s:offline", kind="section", name="DESCONECTADOS", count=len(offline)))
            for p in offline:
                rows.append(Row(key=f"u:{p.peer_id}", kind="user", peerId=p.peer_id, name=p.name,
                                color=avatar_color(p.peer_id), status="offline", connected=False,
                                unread=self._peers.unread(p.peer_id),
                                subtitle=last_seen_label(self._node.db.last_seen(p.peer_id))))
        self.tree.set_rows(rows)

    # ------------------------------------------------------ propiedades
    @Property(list, notify=speakingChanged)
    def speakingPeers(self) -> list:
        return sorted(self._speaking)

    @Property(bool, notify=busyChanged)
    def busy(self) -> bool:
        return self._busy

    def _my(self) -> Room | None:
        return self._r.state.alive(self._r.my_room)

    @Property(str, notify=roomChanged)
    def myRoomId(self) -> str:
        return self._r.my_room or ""

    @Property(int, notify=roomChanged)
    def iconRevision(self) -> int:
        """Sube con cada cambio en las salas: quien dibuja un icono lo vuelve a pedir."""
        return self._icon_rev

    @Property(str, notify=roomChanged)
    def myRoomName(self) -> str:
        r = self._my()
        return r.name if r else ""

    @Property(str, notify=roomChanged)
    def voiceMode(self) -> str:
        """"" sin sala · "mesh" · "supernode" (yo mezclo) · "relay" (mezcla otro)."""
        rv = self._node.room_voice
        if not rv.active:
            return ""
        return "mesh" if not rv.supernode else "supernode" if rv.is_supernode else "relay"

    @Property(str, notify=roomChanged)
    def supernodeName(self) -> str:
        sn = self._node.room_voice.supernode
        if not sn:
            return ""
        if sn == self._node.identity.peer_id:
            return "tú"
        p = self._peers.get(sn)
        return p.name if p else sn[:8]

    @Property(str, notify=roomChanged)
    def myRoomTopic(self) -> str:
        r = self._my()
        return r.topic if r else ""

    @Property(bool, notify=roomChanged)
    def myRoomLocked(self) -> bool:
        r = self._my()
        return bool(r and r.has_password)

    @Property(str, notify=roomChanged)
    def myRole(self) -> str:
        return self._r.role(self._r.my_room) if self._r.my_room else "none"

    @Property(list, notify=roomChanged)
    def myRoomMembers(self) -> list:
        """[{peerId, name, color, me, muted, deafened}] para la tira de participantes."""
        if not self._r.my_room:
            return []
        me = self._node.identity.peer_id
        out = []
        for pid in sorted(self._r.members(self._r.my_room), key=lambda p: (p != me, self._peer_name(p).lower())):
            pres = self._r.presence.get(pid)
            out.append({
                "peerId": pid, "name": self._peer_name(pid), "color": avatar_color(pid), "me": pid == me,
                "muted": self._r.muted if pid == me else bool(pres and pres.muted),
                "deafened": self._r.deafened if pid == me else bool(pres and pres.deafened),
            })
        return out

    # ------------------------------------------------------ consultas QML
    @Slot(str, result=str)
    def roleIn(self, room_id: str) -> str:
        return self._r.role(room_id) if room_id else "none"

    @Slot(str, str, result=str)
    def roleOf(self, room_id: str, peer_id: str) -> str:
        return self._r.role(room_id, peer_id) if room_id else "none"

    @Slot(str, str, result=bool)
    def canModerate(self, room_id: str, peer_id: str) -> bool:
        rank = {"none": 0, "member": 0, "admin": 1, "owner": 2}
        return bool(room_id) and rank[self._r.role(room_id)] >= 1 and rank[self._r.role(room_id)] > rank[self._r.role(room_id, peer_id)]

    @Slot(str, result=str)
    def roomName(self, room_id: str) -> str:
        r = self._r.state.alive(room_id)
        return r.name if r else ""

    # ------------------------------------------------------------- iconos
    def _look(self, spec: dict | None) -> dict:
        """Icono de sala tal como lo dibuja RoomIcon.qml ({type: ""} = el de por defecto)."""
        if not spec:
            return {"type": "", "color": "", "emoji": "", "icon": "", "photo": ""}
        look = {"type": spec["type"], "color": spec["color"], "emoji": spec["emoji"], "icon": spec["icon"], "photo": ""}
        if spec["type"] == "photo":
            av = self._node.avatars
            if av.has_photo(spec["hash"]):
                look["photo"] = QUrl.fromLocalFile(str(av.photo_path(spec["hash"]))).toString()
            else:
                look["type"] = ""  # la foto aún no ha llegado
        return look

    @Slot(str, result="QVariantMap")
    def roomLook(self, room_id: str) -> dict:
        r = self._r.state.alive(room_id)
        return self._look(r.icon if r else None)

    @Slot(str, result="QVariantMap")
    def iconLook(self, spec_json: str) -> dict:
        """Vista previa de un icono aún sin guardar (el borrador del diálogo de sala)."""
        return self._look(clean_room_icon(spec_json) if spec_json else None)

    @Slot(str, result="QVariantMap")
    def roomInfo(self, room_id: str) -> dict:
        r = self._r.state.alive(room_id)
        if not r:
            return {}
        return {
            "icon": json.dumps(r.icon) if r.icon else "",
            "id": r.id, "name": r.name, "topic": r.topic, "maxUsers": r.max_users, "locked": r.has_password,
            "banned": [{"peerId": pid, "name": self._peer_name(pid)} for pid in sorted(r.banned)],
        }

    # ------------------------------------------------------------ acciones
    @Slot(str)
    def join(self, room_id: str) -> None:
        if room_id == self._r.my_room:
            return
        if self._r.needs_password(room_id):
            self.passwordRequired.emit(room_id, self.roomName(room_id))
            return
        self._run(self._join(room_id, None), busy=True)

    @Slot(str, str)
    def joinWithPassword(self, room_id: str, password: str) -> None:
        self._run(self._join(room_id, password), busy=True)

    async def _join(self, room_id: str, password: str | None) -> None:
        await self._r.join(room_id, password)
        self.messages.load(room_id, self._r.history(room_id))
        self.roomChanged.emit()

    @Slot()
    def leave(self) -> None:
        self._run(self._r.leave())

    @Slot(str, str, str, int, str)
    @Slot(str, str, str, int, str, str)
    def createRoom(self, name: str, parent_id: str, topic: str, max_users: int, password: str, icon: str = "") -> None:
        """`icon`: JSON del icono elegido, o vacío para el de por defecto."""
        self._run(self._r.create_room(name, parent_id or None, topic, max_users, password,
                                      icon=clean_room_icon(icon) if icon else None), busy=True)

    @Slot(str, str, str, int, str, bool)
    @Slot(str, str, str, int, str, bool, str)
    def updateRoom(self, room_id: str, name: str, topic: str, max_users: int, password: str, remove_pw: bool,
                   icon: str = KEEP_ICON) -> None:
        """`icon`: JSON del icono, vacío para quitarlo; sin indicar, se deja como está."""
        r = self._r.state.alive(room_id)
        new = ... if icon == KEEP_ICON else (clean_room_icon(icon) if icon else None)
        if r and new is not ... and new == r.icon:
            new = ...  # sin cambios: no hace falta publicarlo
        self._run(self._r.update_room(room_id, name=name, topic=topic, max_users=max_users,
                                      password=password or None, remove_password=remove_pw, icon=new), busy=True)

    @Slot(str)
    def deleteRoom(self, room_id: str) -> None:
        self._run(self._r.delete_room(room_id))

    @Slot(str, str, bool)
    def setAdmin(self, room_id: str, peer_id: str, admin: bool) -> None:
        self._run(self._r.set_admin(room_id, peer_id, admin))

    @Slot(str, str, bool)
    def setBanned(self, room_id: str, peer_id: str, banned: bool) -> None:
        self._run(self._r.set_banned(room_id, peer_id, banned))

    @Slot(str)
    def kick(self, peer_id: str) -> None:
        self._run(self._r.kick(peer_id))

    @Slot(str, str)
    def sendMessage(self, text: str, reply_to: str = "") -> None:
        if text.strip():
            self._run(self._r.send_message(text, reply_to or None))

    @Slot(str, str)
    def react(self, mid: str, emoji: str) -> None:
        self._run(self._r.react(mid, emoji))

"""Salas (canales) sin servidor.

ESTADO REPLICADO
  Cada cambio estructural es una *operación firmada* (crear, editar, borrar,
  roles, vetos). Todos los clientes guardan el mismo conjunto de operaciones
  (se sincronizan al conectar y se reenvían por inundación) y calculan el
  estado aplicándolas en orden determinista (reloj de Lamport, actor, id),
  validando permisos en cada paso. Resultado: todos llegan al mismo árbol de
  salas sin coordinador, y nadie puede saltarse los permisos.

PRESENCIA (efímera)
  Quién está en qué sala, con su puerto UDP de voz y si está muteado. Se
  anuncia a todos los peers conectados.

CONTRASEÑAS
  La clave de la sala se deriva de la contraseña (Argon2id). El chat y la voz
  de la sala van cifrados con esa clave: sin contraseña no se lee ni se oye
  nada, aunque se use un cliente modificado.

ROLES
  owner (creador) > admin > member. El rol efectivo en una sala es el mejor
  entre la sala y sus ancestros (el dueño de una sala manda en sus subsalas).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from nacl import pwhash
from nacl.exceptions import CryptoError
from nacl.secret import SecretBox

from app.core import protocol
from app.core.avatars import clean_room_icon
from app.core.chat import make_reply, parse_reply, valid_emoji
from app.core.identity import Identity, verify
from app.core.peers import PeerManager, PeerState
from app.storage.db import Database

log = logging.getLogger(__name__)

LOBBY_ID = "lobby"
LOBBY_NAME = "Sala general"
# La sala general no tiene dueño, así que nadie puede cambiarle el icono: lleva este.
LOBBY_ICON = {"type": "icon", "color": "#7C5CFF", "emoji": "", "icon": "users", "hash": ""}
MAX_NAME = 40
MAX_TOPIC = 200
MAX_OPS_PER_SYNC = 5000

ROLE_RANK = {"none": 0, "member": 0, "admin": 1, "owner": 2}

# Mensajes
ROOM_OPS = "room_ops"  # {ops: [{raw, sig}]}
PRESENCE = "presence"  # {room, udp, muted, deafened}
ROOM_MSG = "room_msg"  # {room, mid, ct}   ct = cifrado con la clave de sala {text, name, reply?}
ROOM_REACT = "room_react"  # {room, ct}   ct = cifrado {mid, emoji, on}
ROOM_ACK = "room_ack"      # {room, mids, state: delivered|read}  solo al autor de esos mensajes
ACK_DELAY = 0.4            # agrupa confirmaciones para no mandar una por mensaje
MAX_ACK_MIDS = 500
ROOM_KICK = "room_kick"  # {room}


# ============================================================ operaciones
@dataclass(frozen=True)
class Op:
    id: str
    actor: str
    lc: int
    kind: str
    data: dict
    raw: bytes
    sig: bytes

    @property
    def order(self) -> tuple:
        return (self.lc, self.actor, self.id)

    def wire(self) -> dict:
        return {"raw": self.raw, "sig": self.sig}

    @staticmethod
    def make(identity: Identity, lc: int, kind: str, data: dict) -> Op:
        body = {"k": kind, "a": identity.peer_id, "lc": lc, "d": data, "n": os.urandom(8)}
        raw = protocol.pack(body)
        return Op(hashlib.blake2b(raw, digest_size=16).hexdigest(), identity.peer_id, lc, kind, data,
                  raw, identity.sign(raw))

    @staticmethod
    def parse(wire: Any) -> Op | None:
        """Valida firma y formato. Devuelve None si algo no cuadra."""
        try:
            raw, sig = wire["raw"], wire["sig"]
            body = protocol.unpack_any(raw)
            actor, lc, kind, data = body["a"], body["lc"], body["k"], body["d"]
            if not (isinstance(actor, str) and isinstance(lc, int) and isinstance(kind, str) and isinstance(data, dict)):
                return None
            if not verify(actor, raw, sig):
                return None
            return Op(hashlib.blake2b(raw, digest_size=16).hexdigest(), actor, lc, kind, data, bytes(raw), bytes(sig))
        except Exception:
            return None


# ================================================================= estado
@dataclass
class Room:
    id: str
    name: str
    parent: str | None
    owner: str | None
    topic: str = ""
    max_users: int = 0  # 0 = sin límite
    pw_salt: bytes | None = None
    pw_check: bytes | None = None
    admins: set[str] = field(default_factory=set)
    banned: set[str] = field(default_factory=set)
    order: tuple = (0, "", "")
    deleted: bool = False
    icon: dict | None = None   # emoji, icono o foto (formato de avatars.py); None = el de por defecto
    icon_by: str = ""          # quién lo puso (a quien pedirle la foto primero)

    @property
    def has_password(self) -> bool:
        return self.pw_salt is not None


def _clean_name(v: Any) -> str | None:
    if not isinstance(v, str):
        return None
    v = " ".join(v.split())[:MAX_NAME]
    return v or None


class RoomState:
    """Estado derivado de las operaciones (función pura de ellas)."""

    def __init__(self) -> None:
        self.rooms: dict[str, Room] = {LOBBY_ID: Room(LOBBY_ID, LOBBY_NAME, None, None, icon=dict(LOBBY_ICON))}

    # ----------------------------------------------------------- consultas
    def alive(self, room_id: str | None) -> Room | None:
        r = self.rooms.get(room_id) if room_id else None
        return r if r and not r.deleted else None

    def ancestors(self, room_id: str) -> list[Room]:
        out, seen = [], set()
        r = self.rooms.get(room_id)
        while r and r.id not in seen:
            out.append(r)
            seen.add(r.id)
            r = self.rooms.get(r.parent) if r.parent else None
        return out

    def role(self, room_id: str, peer_id: str) -> str:
        best = "none"
        for r in self.ancestors(room_id):
            if r.owner == peer_id:
                return "owner"
            if peer_id in r.admins:
                best = "admin"
        return best

    def is_banned(self, room_id: str, peer_id: str) -> bool:
        return any(peer_id in r.banned for r in self.ancestors(room_id))

    def children(self, room_id: str | None) -> list[Room]:
        kids = [r for r in self.rooms.values() if r.parent == room_id and not r.deleted and r.id != LOBBY_ID]
        return sorted(kids, key=lambda r: r.order)

    def _descends_from(self, room_id: str, ancestor: str) -> bool:
        return any(r.id == ancestor for r in self.ancestors(room_id))

    # -------------------------------------------------------------- fold
    @classmethod
    def build(cls, ops: list[Op]) -> RoomState:
        st = cls()
        for op in sorted(ops, key=lambda o: o.order):
            try:
                st._apply(op)
            except Exception:
                log.debug("op %s inválida", op.id, exc_info=True)
        return st

    def _apply(self, op: Op) -> None:
        d, a = op.data, op.actor
        handler = getattr(self, f"_op_{op.kind.replace('.', '_')}", None)
        if handler:
            handler(op, d, a)

    def _op_room_create(self, op: Op, d: dict, a: str) -> None:
        name = _clean_name(d.get("name"))
        parent = d.get("parent")
        if not name:
            return
        if parent is not None:
            if not self.alive(parent) or ROLE_RANK[self.role(parent, a)] < ROLE_RANK["admin"]:
                return
        salt, check = d.get("salt"), d.get("check")
        if (salt is None) != (check is None):
            return
        self.rooms[op.id] = Room(
            op.id, name, parent, a,
            topic=str(d.get("topic", ""))[:MAX_TOPIC],
            max_users=max(0, min(500, int(d.get("max", 0) or 0))),
            pw_salt=salt, pw_check=check, order=op.order,
            icon=clean_room_icon(d.get("icon")), icon_by=a,
        )

    def _op_room_update(self, op: Op, d: dict, a: str) -> None:
        r = self.alive(d.get("room"))
        if not r or r.id == LOBBY_ID or ROLE_RANK[self.role(r.id, a)] < ROLE_RANK["admin"]:
            return
        if "name" in d and (name := _clean_name(d["name"])):
            r.name = name
        if "topic" in d:
            r.topic = str(d["topic"])[:MAX_TOPIC]
        if "max" in d:
            r.max_users = max(0, min(500, int(d["max"] or 0)))
        if "icon" in d:  # None (o algo no válido) = volver al icono por defecto
            r.icon, r.icon_by = clean_room_icon(d["icon"]), a
        if "salt" in d and "check" in d and (d["salt"] is None) == (d["check"] is None):
            r.pw_salt, r.pw_check = d["salt"], d["check"]
        if "parent" in d:
            p = d["parent"]
            if p is None:
                r.parent = None
            elif (self.alive(p) and p != r.id and not self._descends_from(p, r.id)
                  and ROLE_RANK[self.role(p, a)] >= ROLE_RANK["admin"]):
                r.parent = p

    def _op_room_delete(self, op: Op, d: dict, a: str) -> None:
        r = self.alive(d.get("room"))
        if not r or r.id == LOBBY_ID or ROLE_RANK[self.role(r.id, a)] < ROLE_RANK["admin"]:
            return
        for x in self.rooms.values():
            if self._descends_from(x.id, r.id):
                x.deleted = True

    def _op_room_role(self, op: Op, d: dict, a: str) -> None:
        r, target, role = self.alive(d.get("room")), d.get("target"), d.get("role")
        if not r or not isinstance(target, str) or role not in ("admin", "member"):
            return
        if self.role(r.id, a) != "owner" or target == r.owner:
            return
        (r.admins.add if role == "admin" else r.admins.discard)(target)

    def _op_room_ban(self, op: Op, d: dict, a: str) -> None:
        r, target = self.alive(d.get("room")), d.get("target")
        if not r or not isinstance(target, str) or target == a:
            return
        mine, theirs = ROLE_RANK[self.role(r.id, a)], ROLE_RANK[self.role(r.id, target)]
        if mine < ROLE_RANK["admin"] or theirs >= mine:
            return
        (r.banned.add if d.get("banned", True) else r.banned.discard)(target)


# ============================================================ contraseñas
def derive_room_key(room: Room, password: str | None) -> bytes | None:
    """Clave de cifrado de la sala. None si la contraseña es incorrecta."""
    if not room.has_password:
        return hashlib.blake2b(room.id.encode(), key=b"lanspeak-open-room", digest_size=32).digest()
    if not password:
        return None
    key = pwhash.argon2id.kdf(32, password.encode(), room.pw_salt,
                              opslimit=pwhash.argon2id.OPSLIMIT_INTERACTIVE,
                              memlimit=pwhash.argon2id.MEMLIMIT_INTERACTIVE)
    return key if password_check(key) == room.pw_check else None


def password_check(key: bytes) -> bytes:
    return hashlib.blake2b(key, person=b"lanspeak-pwchk", digest_size=16).digest()


def new_password_fields(password: str) -> tuple[bytes, bytes]:
    salt = os.urandom(pwhash.argon2id.SALTBYTES)
    key = pwhash.argon2id.kdf(32, password.encode(), salt,
                              opslimit=pwhash.argon2id.OPSLIMIT_INTERACTIVE,
                              memlimit=pwhash.argon2id.MEMLIMIT_INTERACTIVE)
    return salt, password_check(key)


# ============================================================== servicio
@dataclass
class Presence:
    room: str | None
    udp: int = 0
    muted: bool = False
    deafened: bool = False
    vudp: int = 0  # puerto de video
    video: str | None = None  # "camera" | "screen"
    vts: float = 0.0  # cuándo encendió el video (desempate del límite)


@dataclass
class RoomMessage:
    mid: str
    room_id: str
    sender_id: str
    sender_name: str
    text: str
    ts: float
    fid: str | None = None
    reply: dict | None = None

    @classmethod
    def from_row(cls, row: tuple) -> RoomMessage:
        mid, room_id, sender_id, sender_name, text, ts, fid, *rest = row
        return cls(mid, room_id, sender_id, sender_name, text, ts, fid,
                   parse_reply(rest[0]) if rest and rest[0] else None)


class RoomError(Exception):
    pass


class RoomsService:
    def __init__(self, identity: Identity, peers: PeerManager, db: Database) -> None:
        self.identity = identity
        self.peers = peers
        self.db = db
        self.ops: dict[str, Op] = {}
        self.lamport = 0
        self.state = RoomState()
        self.presence: dict[str, Presence] = {}  # de los demás
        self.my_room: str | None = None
        self.my_key: bytes | None = None
        self.my_udp = 0
        self.muted = False
        self.deafened = False

        # Integración con voz (RoomVoice) y con llamadas privadas
        self.voice_start: Callable[[str, bytes], Awaitable[int]] | None = None
        self.voice_stop: Callable[[], Awaitable[None]] | None = None
        self.video_start: Callable[[str, bytes], Awaitable[int]] | None = None
        self.video_stop: Callable[[], Awaitable[None]] | None = None
        self.my_vudp = 0
        self.my_video: str | None = None
        self.my_vts = 0.0
        self.is_busy: Callable[[], bool] = lambda: False

        self.on_changed: list[Callable[[], None]] = []  # árbol o presencia
        self.on_message: list[Callable[[RoomMessage], None]] = []
        self.on_reaction: list[Callable[[str], None]] = []  # (mid)
        self.on_receipt: list[Callable[[str], None]] = []   # (mid) cambió quién lo recibió/vio
        self.on_cleared: list[Callable[[str], None]] = []   # (room_id) vacié el chat de la sala
        self.send_read_receipts = True  # privacidad: avisar de que he visto los mensajes
        self._acks: dict[tuple[str, str, str], set[str]] = {}  # (autor, sala, estado) -> mids
        self._ack_task: asyncio.Task | None = None
        self.on_left: list[Callable[[str, str], None]] = []  # (room_id, motivo)

        for t, h in [(ROOM_OPS, self._rx_ops), (PRESENCE, self._rx_presence),
                     (ROOM_MSG, self._rx_msg), (ROOM_KICK, self._rx_kick), (ROOM_REACT, self._rx_react),
                         (ROOM_ACK, self._rx_ack)]:
            peers.on_message(t, h)
        peers.on_update(self._peer_updated)
        peers.on_remove(self._peer_removed)
        self._synced: set[str] = set()
        self._load()

    # ============================================================ estado
    def _load(self) -> None:
        for raw, sig in self.db.room_ops():
            op = Op.parse({"raw": raw, "sig": sig})
            if op:
                self.ops[op.id] = op
                self.lamport = max(self.lamport, op.lc)
        self.state = RoomState.build(list(self.ops.values()))

    def _rebuild(self) -> None:
        self.state = RoomState.build(list(self.ops.values()))
        # ¿Sigo pudiendo estar en mi sala?
        if self.my_room:
            r = self.state.alive(self.my_room)
            if not r:
                self.peers.spawn(self._leave_with("deleted"))
            elif self.state.is_banned(self.my_room, self.identity.peer_id):
                self.peers.spawn(self._leave_with("banned"))
        self._emit_changed()

    def _add_ops(self, ops: list[Op]) -> list[Op]:
        new = [op for op in ops if op.id not in self.ops]
        for op in new:
            self.ops[op.id] = op
            self.lamport = max(self.lamport, op.lc)
            self.db.add_room_op(op.id, op.raw, op.sig)
        if new:
            self._rebuild()
        return new

    async def _commit(self, kind: str, data: dict) -> Op:
        self.lamport += 1
        op = Op.make(self.identity, self.lamport, kind, data)
        self._add_ops([op])
        await self.peers.broadcast({"t": ROOM_OPS, "ops": [op.wire()]})
        return op

    # ======================================================= consultas
    def role(self, room_id: str, peer_id: str | None = None) -> str:
        return self.state.role(room_id, peer_id or self.identity.peer_id)

    def members(self, room_id: str) -> list[str]:
        """Peers presentes en la sala (incluido yo), excluyendo vetados."""
        out = [pid for pid, p in self.presence.items()
               if p.room == room_id and pid in self.peers.connections and not self.state.is_banned(room_id, pid)]
        if self.my_room == room_id:
            out.append(self.identity.peer_id)
        return out

    def peer_room(self, peer_id: str) -> str | None:
        if peer_id == self.identity.peer_id:
            return self.my_room
        p = self.presence.get(peer_id)
        if not p or not p.room or peer_id not in self.peers.connections:
            return None
        if not self.state.alive(p.room) or self.state.is_banned(p.room, peer_id):
            return None
        return p.room

    def voice_endpoints(self) -> list[tuple[str, tuple[str, int]]]:
        """[(peer_id, (ip, udp))] de los que comparten mi sala."""
        if not self.my_room:
            return []
        out = []
        for pid in self.members(self.my_room):
            if pid == self.identity.peer_id:
                continue
            p, conn = self.presence.get(pid), self.peers.connections.get(pid)
            if p and p.udp and conn:
                out.append((pid, (conn.remote_host, p.udp)))
        return out

    # ========================================================= acciones
    async def create_room(self, name: str, parent: str | None = None, topic: str = "",
                          max_users: int = 0, password: str = "", icon: dict | None = None) -> str:
        if not _clean_name(name):
            raise RoomError("El nombre no puede estar vacío")
        if parent and ROLE_RANK[self.role(parent)] < ROLE_RANK["admin"]:
            raise RoomError("Necesitas ser admin de la sala padre para crear subsalas")
        data: dict = {"name": name, "parent": parent, "topic": topic, "max": max_users}
        if clean_room_icon(icon):
            data["icon"] = clean_room_icon(icon)
        if password:
            loop = asyncio.get_running_loop()
            data["salt"], data["check"] = await loop.run_in_executor(None, new_password_fields, password)
        op = await self._commit("room.create", data)
        if password:  # el creador ya conoce la clave
            room = self.state.rooms[op.id]
            key = await asyncio.get_running_loop().run_in_executor(None, derive_room_key, room, password)
            if key:
                self.db.set(f"roomkey.{op.id}", key.hex())
        return op.id

    async def update_room(self, room_id: str, *, name: str | None = None, topic: str | None = None,
                          max_users: int | None = None, password: str | None = None,
                          remove_password: bool = False, icon: Any = ...) -> None:
        """`icon`: un icono (formato de avatars.py), None para quitarlo, o sin indicar
        para dejarlo como está."""
        self._require(room_id, "admin")
        data: dict = {"room": room_id}
        if icon is not ...:
            data["icon"] = clean_room_icon(icon)
        if name is not None:
            data["name"] = name
        if topic is not None:
            data["topic"] = topic
        if max_users is not None:
            data["max"] = max_users
        if remove_password:
            data["salt"] = data["check"] = None
        elif password:
            loop = asyncio.get_running_loop()
            data["salt"], data["check"] = await loop.run_in_executor(None, new_password_fields, password)
        await self._commit("room.update", data)
        if password and not remove_password:
            room = self.state.rooms[room_id]
            key = await asyncio.get_running_loop().run_in_executor(None, derive_room_key, room, password)
            if key:
                self.db.set(f"roomkey.{room_id}", key.hex())
                if self.my_room == room_id:
                    self.my_key = key
                    await self._restart_voice()

    async def move_room(self, room_id: str, parent: str | None) -> None:
        self._require(room_id, "admin")
        await self._commit("room.update", {"room": room_id, "parent": parent})

    async def delete_room(self, room_id: str) -> None:
        self._require(room_id, "admin")
        await self._commit("room.delete", {"room": room_id})

    async def set_admin(self, room_id: str, target: str, admin: bool) -> None:
        if self.role(room_id) != "owner":
            raise RoomError("Solo el dueño puede nombrar admins")
        await self._commit("room.role", {"room": room_id, "target": target, "role": "admin" if admin else "member"})

    async def set_banned(self, room_id: str, target: str, banned: bool) -> None:
        mine, theirs = ROLE_RANK[self.role(room_id)], ROLE_RANK[self.role(room_id, target)]
        if mine < ROLE_RANK["admin"] or theirs >= mine:
            raise RoomError("No tienes permisos para vetar a este usuario")
        await self._commit("room.ban", {"room": room_id, "target": target, "banned": banned})
        if banned:
            await self.peers.send(target, {"t": ROOM_KICK, "room": room_id})

    async def kick(self, target: str) -> None:
        room = self.peer_room(target)
        if not room:
            return
        mine, theirs = ROLE_RANK[self.role(room)], ROLE_RANK[self.role(room, target)]
        if mine < ROLE_RANK["admin"] or theirs >= mine:
            raise RoomError("No tienes permisos para expulsar a este usuario")
        await self.peers.send(target, {"t": ROOM_KICK, "room": room})

    def _require(self, room_id: str, min_role: str) -> None:
        if not self.state.alive(room_id) or room_id == LOBBY_ID:
            raise RoomError("Esa sala no se puede modificar")
        if ROLE_RANK[self.role(room_id)] < ROLE_RANK[min_role]:
            raise RoomError("No tienes permisos en esta sala")

    # ------------------------------------------------------ entrar / salir
    def saved_key(self, room_id: str) -> bytes | None:
        """Clave recordada de una sala con contraseña (si sigue siendo válida)."""
        room = self.state.alive(room_id)
        raw = self.db.get(f"roomkey.{room_id}")
        if room and raw:
            key = bytes.fromhex(raw)
            if room.pw_check and password_check(key) == room.pw_check:
                return key
        return None

    def needs_password(self, room_id: str) -> bool:
        room = self.state.alive(room_id)
        return bool(room and room.has_password and not self.saved_key(room_id))

    async def join(self, room_id: str, password: str | None = None) -> None:
        room = self.state.alive(room_id)
        if not room:
            raise RoomError("La sala ya no existe")
        if self.my_room == room_id:
            return
        if self.is_busy():
            raise RoomError("Cuelga la llamada privada antes de entrar en una sala")
        if self.state.is_banned(room_id, self.identity.peer_id):
            raise RoomError("Estás vetado en esta sala")
        if room.max_users and len(self.members(room_id)) >= room.max_users:
            raise RoomError(f"La sala está llena ({room.max_users} máx.)")
        key = self.saved_key(room_id) if room.has_password else None
        if key is None:
            key = await asyncio.get_running_loop().run_in_executor(None, derive_room_key, room, password)
        if key is None:
            raise RoomError("Contraseña incorrecta")
        if room.has_password:
            self.db.set(f"roomkey.{room_id}", key.hex())

        if self.my_room:
            await self._stop_voice()
        self.my_room, self.my_key = room_id, key
        await self._start_voice()
        await self._announce()
        self._emit_changed()

    async def leave(self) -> None:
        await self._leave_with("left")

    async def _leave_with(self, reason: str) -> None:
        room = self.my_room
        if not room:
            return
        self.my_room, self.my_key = None, None
        await self._stop_voice()
        await self._announce()
        self._emit_changed()
        for cb in self.on_left:
            cb(room, reason)

    async def set_voice_flags(self, muted: bool, deafened: bool) -> None:
        self.muted, self.deafened = muted, deafened
        if self.my_room:
            await self._announce()
            self._emit_changed()

    async def _start_voice(self) -> None:
        self.my_udp = 0
        if self.voice_start and self.my_room and self.my_key:
            try:
                self.my_udp = await self.voice_start(self.my_room, self.my_key)
            except Exception:
                log.exception("No se pudo iniciar la voz de la sala")
        self.my_vudp, self.my_video = 0, None
        if self.video_start and self.my_room and self.my_key:
            try:
                self.my_vudp = await self.video_start(self.my_room, self.my_key)
            except Exception:
                log.exception("No se pudo iniciar el video de la sala")

    async def _stop_voice(self) -> None:
        if self.voice_stop:
            await self.voice_stop()
        if self.video_stop:
            await self.video_stop()
        self.my_udp = self.my_vudp = 0
        self.my_video = None

    async def _restart_voice(self) -> None:
        await self._stop_voice()
        await self._start_voice()
        await self._announce()

    def _presence_msg(self) -> dict:
        return {"t": PRESENCE, "room": self.my_room, "udp": self.my_udp,
                "muted": self.muted, "deafened": self.deafened,
                "vudp": self.my_vudp, "video": self.my_video, "vts": self.my_vts}

    async def set_video(self, kind: str | None) -> None:
        self.my_video = kind if kind in ("camera", "screen") else None
        self.my_vts = time.time() if self.my_video else 0.0
        if self.my_room:
            await self._announce()
            self._emit_changed()

    async def _announce(self) -> None:
        await self.peers.broadcast(self._presence_msg())

    # --------------------------------------------------------------- chat
    async def send_message(self, text: str, reply_to: str | None = None) -> RoomMessage | None:
        text = text.strip()[:4000]
        if not text or not self.my_room or not self.my_key:
            return None
        reply = None
        row = self.db.room_message(reply_to) if reply_to else None
        if row and row[1] == self.my_room:
            q = RoomMessage.from_row(row)
            reply = make_reply(q.mid, q.sender_id, q.text, q.fid)
        msg = RoomMessage(uuid.uuid4().hex, self.my_room, self.identity.peer_id, self.peers.name, text, time.time(),
                          reply=reply)
        body = {"text": text, "name": msg.sender_name}
        if reply:
            body["reply"] = reply
        ct = bytes(SecretBox(self.my_key).encrypt(protocol.pack(body)))
        self.db.add_room_message(msg.mid, msg.room_id, msg.sender_id, msg.sender_name, text, msg.ts, reply=reply)
        others = [pid for pid in self.members(self.my_room) if pid != self.identity.peer_id]
        self.db.expect_receipts(msg.mid, others)
        self._emit_message(msg)
        payload = {"t": ROOM_MSG, "room": self.my_room, "mid": msg.mid, "ct": ct}
        for pid in others:
            await self.peers.send(pid, payload)
        return msg

    def add_file_message(self, room_id: str, sender_id: str, sender_name: str, fid: str, name: str) -> None:
        msg = RoomMessage(fid, room_id, sender_id, sender_name, name, time.time(), fid)
        if self.db.add_room_message(fid, room_id, sender_id, sender_name, name, msg.ts, fid):
            if sender_id == self.identity.peer_id:
                self.db.expect_receipts(fid, [p for p in self.members(room_id) if p != sender_id])
            else:
                self._queue_ack(sender_id, room_id, "delivered", [fid])
            self._emit_message(msg)

    # ------------------------------------------------- entregado / visto
    def mark_read(self) -> int:
        """La sala está a la vista: confirma como vistos los mensajes recibidos."""
        if not self.my_room:
            return 0
        rows = self.db.unseen_room_messages(self.my_room, self.identity.peer_id)
        if not rows:
            return 0
        self.db.mark_room_seen([mid for mid, _ in rows])
        if self.send_read_receipts:
            by: dict[str, list[str]] = {}
            for mid, sender in rows:
                by.setdefault(sender, []).append(mid)
            for sender, mids in by.items():
                self._queue_ack(sender, self.my_room, "read", mids)
        return len(rows)

    def _queue_ack(self, author: str, room_id: str, state: str, mids: list[str]) -> None:
        self._acks.setdefault((author, room_id, state), set()).update(mids)
        if self._ack_task is None or self._ack_task.done():
            try:
                self._ack_task = asyncio.ensure_future(self._flush_acks())
            except RuntimeError:  # sin bucle (tests síncronos)
                self._ack_task = None

    async def _flush_acks(self) -> None:
        await asyncio.sleep(ACK_DELAY)
        acks, self._acks = self._acks, {}
        for (author, room_id, state), mids in acks.items():
            mids = sorted(mids)
            for i in range(0, len(mids), MAX_ACK_MIDS):
                await self.peers.send(author, {"t": ROOM_ACK, "room": room_id, "state": state,
                                               "mids": mids[i:i + MAX_ACK_MIDS]})

    def _rx_ack(self, peer_id: str, m: dict) -> None:
        room, state, mids = m.get("room"), m.get("state"), m.get("mids")
        if state not in ("delivered", "read") or not isinstance(mids, list) or not isinstance(room, str):
            return
        me, now = self.identity.peer_id, time.time()
        for mid in mids[:MAX_ACK_MIDS]:
            row = self.db.room_message(mid) if isinstance(mid, str) else None
            if not row or row[1] != room or row[2] != me or peer_id == me:
                continue  # solo confirmaciones de mis propios mensajes
            if self.db.set_receipt(mid, peer_id, state, now):
                for cb in self.on_receipt:
                    cb(mid)

    def history(self, room_id: str, limit: int = 200) -> list[RoomMessage]:
        return [RoomMessage.from_row(row) for row in self.db.room_messages(room_id, limit)]

    def clear_chat(self, room_id: str) -> tuple[int, list[str]]:
        """Vacía mi copia del chat de la sala (esté dentro o no): los demás conservan la
        suya. Devuelve (mensajes borrados, fids de los archivos que había)."""
        n, fids = self.db.clear_room_chat(room_id)
        for cb in self.on_cleared:
            cb(room_id)
        return n, fids

    async def react(self, mid: str, emoji: str) -> bool:
        """Pone o quita mi reacción a un mensaje de mi sala. Devuelve si quedó puesta."""
        row = self.db.room_message(mid)
        if not row or row[1] != self.my_room or not self.my_key or not valid_emoji(emoji):
            return False
        me = self.identity.peer_id
        on = (emoji, me) not in self.db.reactions(mid)
        self.db.set_reaction(mid, me, emoji, on)
        self._emit_reaction(mid)
        ct = bytes(SecretBox(self.my_key).encrypt(protocol.pack({"mid": mid, "emoji": emoji, "on": on})))
        payload = {"t": ROOM_REACT, "room": self.my_room, "ct": ct}
        for pid in self.members(self.my_room):
            if pid != me:
                await self.peers.send(pid, payload)
        return on

    # ============================================================ red
    def _peer_updated(self, p: PeerState) -> None:
        if p.connected and p.peer_id not in self._synced:
            self._synced.add(p.peer_id)
            self.peers.spawn(self._sync_with(p.peer_id))
        elif not p.connected:
            self._synced.discard(p.peer_id)
            if self.presence.pop(p.peer_id, None):
                self._emit_changed()

    def _peer_removed(self, peer_id: str) -> None:
        self._synced.discard(peer_id)
        if self.presence.pop(peer_id, None):
            self._emit_changed()

    async def _sync_with(self, peer_id: str) -> None:
        ops = sorted(self.ops.values(), key=lambda o: o.order)[-MAX_OPS_PER_SYNC:]
        if ops:
            await self.peers.send(peer_id, {"t": ROOM_OPS, "ops": [o.wire() for o in ops]})
        await self.peers.send(peer_id, self._presence_msg())

    async def _rx_ops(self, peer_id: str, m: dict) -> None:
        wires = m.get("ops")
        if not isinstance(wires, list):
            return
        parsed = [op for w in wires[:MAX_OPS_PER_SYNC] if (op := Op.parse(w))]
        new = self._add_ops(parsed)
        if new:  # reenviar a los demás (por si alguno no está conectado a quien la creó)
            msg = {"t": ROOM_OPS, "ops": [o.wire() for o in new]}
            for pid in list(self.peers.connections):
                if pid != peer_id:
                    await self.peers.send(pid, msg)

    def _rx_presence(self, peer_id: str, m: dict) -> None:
        room = m.get("room")
        udp, vudp, video, vts = m.get("udp"), m.get("vudp"), m.get("video"), m.get("vts")
        self.presence[peer_id] = Presence(
            room if isinstance(room, str) else None,
            udp if isinstance(udp, int) and 0 < udp < 65536 else 0,
            bool(m.get("muted")), bool(m.get("deafened")),
            vudp if isinstance(vudp, int) and 0 < vudp < 65536 else 0,
            video if video in ("camera", "screen") else None,
            float(vts) if isinstance(vts, (int, float)) else 0.0,
        )
        self._emit_changed()

    def _rx_msg(self, peer_id: str, m: dict) -> None:
        room, mid, ct = m.get("room"), m.get("mid"), m.get("ct")
        if room != self.my_room or not self.my_key or not isinstance(ct, bytes) or not isinstance(mid, str):
            return
        if self.peer_room(peer_id) != room:
            return  # no está (o está vetado) en la sala
        try:
            body = protocol.unpack_any(SecretBox(self.my_key).decrypt(ct))
        except (CryptoError, protocol.ProtocolError):
            return
        text = str(body.get("text", ""))[:4000]
        name = str(body.get("name", "?"))[:40]
        reply = parse_reply(body.get("reply"))
        msg = RoomMessage(mid[:64], room, peer_id, name, text, time.time(), reply=reply)
        if text and self.db.add_room_message(msg.mid, room, peer_id, name, text, msg.ts, reply=reply):
            self._queue_ack(peer_id, room, "delivered", [msg.mid])
            self._emit_message(msg)

    def _rx_react(self, peer_id: str, m: dict) -> None:
        room, ct = m.get("room"), m.get("ct")
        if room != self.my_room or not self.my_key or not isinstance(ct, bytes) or self.peer_room(peer_id) != room:
            return
        try:
            body = protocol.unpack_any(SecretBox(self.my_key).decrypt(ct))
        except (CryptoError, protocol.ProtocolError):
            return
        mid, emoji = body.get("mid"), body.get("emoji")
        row = self.db.room_message(mid) if isinstance(mid, str) else None
        if not row or row[1] != room or not valid_emoji(emoji):
            return
        if self.db.set_reaction(mid, peer_id, emoji, bool(body.get("on"))):
            self._emit_reaction(mid)

    def _emit_reaction(self, mid: str) -> None:
        for cb in self.on_reaction:
            cb(mid)

    async def _rx_kick(self, peer_id: str, m: dict) -> None:
        room = m.get("room")
        if room != self.my_room or not room:
            return
        mine = ROLE_RANK[self.role(room)]
        if ROLE_RANK[self.role(room, peer_id)] > mine or self.state.is_banned(room, self.identity.peer_id):
            await self._leave_with("kicked")

    # ========================================================= eventos
    def _emit_changed(self) -> None:
        for cb in self.on_changed:
            cb()

    def _emit_message(self, msg: RoomMessage) -> None:
        for cb in self.on_message:
            cb(msg)

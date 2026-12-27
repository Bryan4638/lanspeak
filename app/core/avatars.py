"""Avatares: iniciales, emoji o icono sobre un color, o una foto.

Cada uno anuncia su avatar a quien se conecta (`avatar {spec}`) y lo vuelve a
enviar cuando cambia. Las fotos no viajan en el anuncio: van por su hash y cada
colega la pide una sola vez (`avatar_get {hash}` → `avatar_data {hash, data}`)
y la guarda en caché en disco.

spec = {"type": "initials" | "emoji" | "icon" | "photo",
        "color": "#RRGGBB" | "", "emoji": str, "icon": str, "hash": str}

Las salas usan el mismo formato para su icono (emoji, icono o foto; ver
`clean_room_icon`). Su foto tampoco viaja con los datos de la sala: va por su
hash y se pide igual, a quien la puso o a cualquier colega que ya la tenga.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Callable
from pathlib import Path

from app.core.peers import PeerManager, PeerState
from app.storage.db import Database

log = logging.getLogger(__name__)

AVATAR = "avatar"
AVATAR_GET = "avatar_get"
AVATAR_DATA = "avatar_data"

MAX_PHOTO = 64 * 1024
TYPES = ("initials", "emoji", "icon", "photo")
ICONS = ["cat", "dog", "rabbit", "bird", "fish", "squirrel", "turtle", "snail",
         "rocket", "ghost", "bot", "gamepad-2", "music", "coffee", "pizza", "leaf",
         "flame", "star", "crown", "skull", "zap", "heart", "sun", "moon"]
# Iconos para las salas (además de los de arriba)
ROOM_ICONS = ["users", "message-circle", "hash", "headphones", "mic", "video", "film", "monitor",
              "gamepad-2", "music", "coffee", "pizza", "rocket", "star", "flame", "zap",
              "heart", "crown", "bot", "ghost", "palette", "package", "folder-open", "radio-tower"]
ASK_WAIT = 4.0      # s que se espera la foto de un colega antes de pedírsela a otro
ASK_AGAIN = 20.0    # s hasta volver a preguntar a todos cuando nadie la tenía
PALETTE = ["#7C5CFF", "#3B82F6", "#06B6D4", "#10B981", "#84CC16", "#F59E0B",
           "#F97316", "#EF4444", "#EC4899", "#A855F7", "#64748B", "#0EA5E9"]
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_HASH = re.compile(r"^[0-9a-f]{32}$")


def photo_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:32]


def clean_room_icon(obj) -> dict | None:
    """Valida el icono de una sala: emoji, icono o foto. None = sin icono propio."""
    spec = clean_spec(obj, icons=(*ROOM_ICONS, *ICONS))
    return spec if spec and spec["type"] != "initials" else None


def clean_spec(obj, icons=ICONS) -> dict | None:
    """Valida un avatar recibido (o leído de la base de datos)."""
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except ValueError:
            return None
    if not isinstance(obj, dict) or obj.get("type") not in TYPES:
        return None
    color = obj.get("color") if isinstance(obj.get("color"), str) and _COLOR.match(obj.get("color", "")) else ""
    spec = {"type": obj["type"], "color": color, "emoji": "", "icon": "", "hash": ""}
    if spec["type"] == "emoji":
        e = obj.get("emoji")
        if not isinstance(e, str) or not 0 < len(e) <= 16 or e.isascii():
            return None
        spec["emoji"] = e
    elif spec["type"] == "icon":
        if obj.get("icon") not in icons:
            return None
        spec["icon"] = obj["icon"]
    elif spec["type"] == "photo":
        h = obj.get("hash")
        if not isinstance(h, str) or not _HASH.match(h):
            return None
        spec["hash"] = h
    return spec


class AvatarService:
    def __init__(self, peers: PeerManager, db: Database, cache_dir: Path,
                 image_ok: Callable[[bytes], bool] = lambda b: True) -> None:
        self.peers = peers
        self.db = db
        self.cache = cache_dir
        self.image_ok = image_ok          # la UI comprueba que los bytes son una imagen
        self.mine: dict = clean_spec(db.get("avatar.spec") or "") or {"type": "initials", "color": "", "emoji": "",
                                                                       "icon": "", "hash": ""}
        self.specs: dict[str, dict] = {}  # de los colegas (también los desconectados)
        for key, raw in db.items_with_prefix("avatar.peer."):
            spec = clean_spec(raw)
            if spec:
                self.specs[key[len("avatar.peer."):]] = spec
        self._asked: set[tuple[str, str]] = set()
        self._online: set[str] = set()
        # Fotos que no son de un avatar (iconos de sala): las que puedo servir a quien
        # las pida y las que me faltan (hash -> colegas a los que ya pregunté).
        self.shared_hashes: Callable[[], set[str]] = set
        self._wanted: dict[str, set[str]] = {}
        self.on_changed: list[Callable[[str], None]] = []  # (peer_id; el mío = mi peer_id)

        peers.on_message(AVATAR, self._rx_avatar)
        peers.on_message(AVATAR_GET, self._rx_get)
        peers.on_message(AVATAR_DATA, self._rx_data)
        peers.on_update(self._peer_updated)

    # ------------------------------------------------------------ consultas
    def photo_path(self, h: str) -> Path:
        return self.cache / f"{h}.img"

    def spec(self, peer_id: str) -> dict:
        if peer_id == self.peers.identity.peer_id:
            return self.mine
        return self.specs.get(peer_id) or {"type": "initials", "color": "", "emoji": "", "icon": "", "hash": ""}

    def has_photo(self, h: str) -> bool:
        return bool(h) and self.photo_path(h).exists()

    def store_photo(self, data: bytes) -> str | None:
        """Guarda una foto ya preparada (≤ 64 KB) y devuelve su hash."""
        if not data or len(data) > MAX_PHOTO:
            return None
        h = photo_hash(data)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.photo_path(h).write_bytes(data)
        return h

    def want(self, h: str, prefer: tuple[str, ...] = ()) -> None:
        """Consigue una foto compartida (el icono de una sala) que aún no tengo. Se la
        pide a un colega cada vez, primero a `prefer` (quien la puso), hasta tenerla."""
        if not isinstance(h, str) or not _HASH.match(h) or self.has_photo(h) or h in self._wanted:
            return
        self._wanted[h] = set()
        self.peers.spawn(self._fetch(h, tuple(prefer)))

    async def _fetch(self, h: str, prefer: tuple[str, ...]) -> None:
        asked = self._wanted[h]
        try:
            while not self.has_photo(h) and h in self.shared_hashes():
                order = [p for p in prefer if p in self._online] + [p for p in self._online if p not in prefer]
                target = next((p for p in order if p not in asked), None)
                if target is None:      # nadie conectado la tenía: se vuelve a preguntar más tarde
                    asked.clear()
                    await asyncio.sleep(ASK_AGAIN)
                    continue
                asked.add(target)
                await self.peers.send(target, {"t": AVATAR_GET, "hash": h})
                waited = 0.0
                while waited < ASK_WAIT and not self.has_photo(h):
                    await asyncio.sleep(0.1)
                    waited += 0.1
        finally:
            self._wanted.pop(h, None)

    # --------------------------------------------------------------- cambios
    async def set_mine(self, spec: dict, photo: bytes | None = None) -> bool:
        if photo is not None:
            if len(photo) > MAX_PHOTO:
                return False
            spec = {**spec, "type": "photo", "hash": photo_hash(photo)}
            self.cache.mkdir(parents=True, exist_ok=True)
            self.photo_path(spec["hash"]).write_bytes(photo)
        spec = clean_spec(spec)
        if not spec:
            return False
        self.mine = spec
        self.db.set("avatar.spec", json.dumps(spec))
        self._emit(self.peers.identity.peer_id)
        await self.peers.broadcast({"t": AVATAR, "spec": spec})
        return True

    # ------------------------------------------------------------------- red
    def _peer_updated(self, p: PeerState) -> None:
        if p.connected and p.peer_id not in self._online:
            self._online.add(p.peer_id)
            self.peers.spawn(self.peers.send(p.peer_id, {"t": AVATAR, "spec": self.mine}))
        elif not p.connected:
            self._online.discard(p.peer_id)

    async def _rx_avatar(self, peer_id: str, m: dict) -> None:
        spec = clean_spec(m.get("spec"))
        if not spec:
            return
        if self.specs.get(peer_id) != spec:
            self.specs[peer_id] = spec
            self.db.set(f"avatar.peer.{peer_id}", json.dumps(spec))
            self._emit(peer_id)
        h = spec["hash"]
        if spec["type"] == "photo" and not self.has_photo(h) and (peer_id, h) not in self._asked:
            self._asked.add((peer_id, h))
            await self.peers.send(peer_id, {"t": AVATAR_GET, "hash": h})

    async def _rx_get(self, peer_id: str, m: dict) -> None:
        h = m.get("hash")
        if not isinstance(h, str) or not _HASH.match(h):
            return
        mine = self.mine["type"] == "photo" and self.mine.get("hash") == h
        if (mine or h in self.shared_hashes()) and self.has_photo(h):  # mi foto o el icono de una sala
            await self.peers.send(peer_id, {"t": AVATAR_DATA, "hash": h, "data": self.photo_path(h).read_bytes()})

    def _rx_data(self, peer_id: str, m: dict) -> None:
        h, data = m.get("hash"), m.get("data")
        spec = self.specs.get(peer_id)
        theirs = bool(spec and spec["type"] == "photo" and spec["hash"] == h)
        if not isinstance(data, bytes) or not (theirs or h in self._wanted):
            return  # solo la foto de su avatar actual, o una compartida que estoy pidiendo
        if len(data) > MAX_PHOTO or photo_hash(data) != h or not self.image_ok(data):
            log.info("Foto de perfil rechazada de %s", peer_id[:8])
            return
        self.cache.mkdir(parents=True, exist_ok=True)
        self.photo_path(h).write_bytes(data)
        self._emit(peer_id if theirs else "")

    def _emit(self, peer_id: str) -> None:
        for cb in self.on_changed:
            cb(peer_id)

"""Nodo: une identidad, descubrimiento, peers y almacenamiento.

Es la fachada del núcleo; la UI solo habla con esta clase.
"""

from __future__ import annotations

import getpass
import logging
import socket

from app.config import Settings
from app.core.avatars import AvatarService
from app.core.chat import ChatService
from app.core.discovery import Discovery
from app.core.files import FileService
from app.core.hotkeys import ACTIONS, HotkeyManager
from app.core.identity import Identity
from app.core.netutil import local_ipv4_addresses
from app.core.peers import PeerManager, PeerState
from app.core.pokes import PokeService
from app.core.room_voice import RoomVoice
from app.core.rooms import RoomsService
from app.core.updates import UpdateService
from app.core.video.service import VideoService
from app.core.voice import CallManager
from app.storage.db import Database

log = logging.getLogger(__name__)


def _default_nick() -> str:
    try:
        return getpass.getuser().capitalize()
    except Exception:
        return socket.gethostname().split(".")[0]


class Node:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db = Database(settings.db_path)
        self.identity = Identity.load_or_create(settings.key_path)

        nick = settings.nickname or self.db.get("nickname") or _default_nick()
        self.db.set("nickname", nick)
        self.nickname = nick
        self.status = self.db.get("status", "online") or "online"

        self.peers = PeerManager(self.identity, nick, port=settings.tcp_port)
        self.peers.status = self.status
        self.discovery: Discovery | None = None
        self._online: set[str] = set()
        self.peers.on_update(self._remember)
        self.chat = ChatService(self.peers, self.db)
        self.voice = CallManager(self.peers)
        self._load_voice_settings()
        self.rooms = RoomsService(self.identity, self.peers, self.db)
        self.room_voice = RoomVoice(self.rooms, self.voice)
        # Llamada privada y sala de voz se excluyen (un solo flujo de audio)
        self.voice.is_busy = lambda: self.rooms.my_room is not None
        self.rooms.is_busy = lambda: self.voice.call is not None

        self.hotkeys = HotkeyManager()
        for a in ACTIONS:
            kid = self.db.get(f"hotkey.{a}")
            if kid:
                self.hotkeys.bindings[a] = kid
                self.hotkeys.labels[kid] = self.db.get(f"hotkey.{a}.label") or ""
        self.hotkeys.on_changed.append(self._save_hotkeys)

        self.video = VideoService(self.peers, self.voice, self.rooms)
        self.video.camera_device = int(self.db.get("video.camera", "0") or 0)
        self.video.screen_quality = self.db.get("video.screen_quality", "balanced") or "balanced"

        self.files = FileService(self.peers, self.db, settings.download_dir)
        self.files.add_chat_message = lambda peer, fid, name, out: self.chat.add_file_message(peer, fid, name, out)
        self.files.add_room_message = self.rooms.add_file_message
        self.files.room_members = lambda: (self.rooms.my_room, self.rooms.members(self.rooms.my_room) if self.rooms.my_room else [])
        self.files.peer_name = lambda pid: self.peers.peers[pid].name if pid in self.peers.peers else pid[:8]
        self.files.voice_dir = (settings.data_dir / "voz").resolve()

        self.pokes = PokeService(self.peers, self.chat)
        self.updates = UpdateService(self.peers, self.db, settings.data_dir / "updates")
        self.avatars = AvatarService(self.peers, self.db, settings.data_dir / "avatars")
        # Fotos de los iconos de sala: se sirven a quien las pida y se piden las que falten
        self.avatars.shared_hashes = self._room_photo_hashes
        self.rooms.on_changed.append(self._fetch_room_photos)
        self.set_read_receipts(self.db.get("privacy.read_receipts", "1") == "1", save=False)

    def set_read_receipts(self, on: bool, save: bool = True) -> None:
        """Privacidad: si está desactivado, nadie sabe cuándo he visto sus mensajes."""
        self.chat.send_read_receipts = self.rooms.send_read_receipts = on
        if save:
            self.db.set("privacy.read_receipts", "1" if on else "0")

    def _room_photo_hashes(self) -> set[str]:
        return {r.icon["hash"] for r in self.rooms.state.rooms.values()
                if not r.deleted and r.icon and r.icon["type"] == "photo"}

    def _fetch_room_photos(self) -> None:
        for r in self.rooms.state.rooms.values():
            if not r.deleted and r.icon and r.icon["type"] == "photo":
                self.avatars.want(r.icon["hash"], (r.icon_by,))

    async def clear_chat(self, peer_id: str) -> int:
        """Vacía la conversación privada con ese colega (solo en este equipo). Devuelve
        cuántos mensajes se borraron."""
        n, fids = self.chat.clear(peer_id)
        await self.files.forget(fids)
        return n

    async def clear_room_chat(self, room_id: str) -> int:
        """Vacía el chat guardado de esa sala (solo en este equipo)."""
        n, fids = self.rooms.clear_chat(room_id)
        await self.files.forget(fids)
        return n

    @property
    def addresses(self) -> list[str]:
        return local_ipv4_addresses()

    async def start(self) -> None:
        await self.peers.start()
        self.discovery = Discovery(
            self.identity, self.nickname, self.peers.port,
            on_peer=self.peers.peer_discovered, on_gone=self.peers.peer_lost,
        )
        self.discovery.status = self.status
        self.discovery.on_network_change = self.peers.network_changed
        self.discovery.known_hosts = lambda: [addr for _, _, addr, _ in self.db.known_peers() if addr]
        await self.discovery.start()
        await self.updates.start()
        self._fetch_room_photos()
        self.hotkeys.set_enabled(self.db.get("hotkeys.enabled", "1") == "1")
        log.info("Nodo %s (%s) listo en %s:%d", self.nickname, self.identity.fingerprint,
                 ",".join(self.addresses), self.peers.port)

    async def stop(self) -> None:
        try:
            self.hotkeys.stop()
            await self.video.close()
            await self.voice.close()
            await self.rooms.leave()
            await self.files.close()
            await self.updates.close()
        except Exception:
            log.exception("Error cerrando la voz")
        if self.discovery:
            await self.discovery.stop()
        await self.peers.stop()
        self.db.close()

    async def set_nickname(self, nick: str) -> None:
        nick = nick.strip()[:32]
        if not nick or nick == self.nickname:
            return
        self.nickname = nick
        self.db.set("nickname", nick)
        await self.peers.set_profile(name=nick)
        if self.discovery:
            await self.discovery.update(name=nick)

    async def set_status(self, status: str) -> None:
        if status not in ("online", "away", "busy"):
            return
        self.status = status
        self.db.set("status", status)
        await self.peers.set_profile(status=status)
        if self.discovery:
            await self.discovery.update(status=status)

    # ---- ajustes de voz (persisten en SQLite)
    def _load_voice_settings(self) -> None:
        v = self.voice
        v.set_mode(self.db.get("voice.mode", "vad") or "vad")
        v.set_vad_threshold(float(self.db.get("voice.vad_db", "-45") or -45))
        for key, attr in (("voice.input", "input_device"), ("voice.output", "output_device")):
            raw = self.db.get(key)
            setattr(v.settings, attr, int(raw) if raw not in (None, "", "-1") else None)
        flag = lambda k, d: (self.db.get(k, d) or d) == "1"
        v.set_processing(noise=flag("voice.ns", "1"), echo=flag("voice.aec", "1"), agc=flag("voice.agc", "0"))

    def save_voice_settings(self) -> None:
        s = self.voice.settings
        self.db.set("voice.mode", s.mode)
        self.db.set("voice.vad_db", f"{s.vad_threshold_db:.1f}")
        self.db.set("voice.input", str(-1 if s.input_device is None else s.input_device))
        self.db.set("voice.output", str(-1 if s.output_device is None else s.output_device))
        self.db.set("voice.ns", "1" if s.noise_suppression else "0")
        self.db.set("voice.aec", "1" if s.echo_cancellation else "0")
        self.db.set("voice.agc", "1" if s.auto_gain else "0")

    def _save_hotkeys(self) -> None:
        h = self.hotkeys
        for a in ACTIONS:
            kid = h.bindings.get(a) or ""
            self.db.set(f"hotkey.{a}", kid)
            self.db.set(f"hotkey.{a}.label", h.label(a))

    def set_hotkeys_enabled(self, on: bool) -> None:
        self.db.set("hotkeys.enabled", "1" if on else "0")
        self.hotkeys.set_enabled(on)

    def _remember(self, p: PeerState) -> None:
        online = self._online
        if p.connected:
            online.add(p.peer_id)
            self.db.remember_peer(p.peer_id, p.name, p.address, p.port)
        elif p.peer_id in online:  # acaba de desconectarse: «últ. vez» exacta
            online.discard(p.peer_id)
            self.db.touch_peer(p.peer_id)

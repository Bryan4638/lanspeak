"""Video en llamadas privadas y en salas.

Una sola fuente propia a la vez (cámara o pantalla) que se envía al contexto
activo: la llamada privada si hay una, si no la sala. En salas, como mucho
MAX_ROOM_VIDEOS fuentes a la vez; si dos se encienden a la vez y se pasan del
límite, se apaga la más reciente (orden por (vts, peer_id), igual en todos).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from collections.abc import Callable

import numpy as np

from app.core import video as V
from app.core.peers import PeerManager
from app.core.rooms import RoomsService
from app.core.video.session import VideoSession
from app.core.video.sources import CameraSource, ScreenSource, PatternSource, VideoSource
from app.core.voice import Call, CallManager

log = logging.getLogger(__name__)

SourceFactory = Callable[[str, int], VideoSource]  # (kind, dispositivo)


def default_source_factory(kind: str, device: int) -> VideoSource:
    fps = V.PROFILES[kind].fps
    if os.environ.get("LANSPEAK_FAKE_VIDEO"):
        return PatternSource(fps, kind, (1280, 720) if kind == "screen" else (640, 360))
    if kind == "screen":
        return ScreenSource(fps, device or 1)
    return CameraSource(fps, device)


class VideoService:
    def __init__(self, peers: PeerManager, calls: CallManager, rooms: RoomsService,
                 source_factory: SourceFactory | None = None) -> None:
        self.peers = peers
        self.calls = calls
        self.rooms = rooms
        self.source_factory = source_factory or default_source_factory
        self.camera_device = 0
        self.screen_monitor = 1
        self.screen_quality = "balanced"
        self.call_session: VideoSession | None = None
        self.room_session: VideoSession | None = None
        self.my_kind: str | None = None
        self._my_ctx: str | None = None  # "call" | "room"

        self.view_boxes: dict[str, tuple[int, int, bool]] = {}  # tamaño de la vista de cada colega

        self.on_frame: list[Callable[[str, np.ndarray, bool], None]] = []  # (peer_id | "me", rgba, espejo)
        self.on_changed: list[Callable[[], None]] = []
        self.on_error: list[Callable[[str], None]] = []

        calls.video_open = self._call_open
        calls.video_close = self._call_close
        calls.on_call.append(lambda c: self._refresh())
        rooms.video_start = self._room_open
        rooms.video_stop = self._room_close
        rooms.on_changed.append(self._rooms_changed)

    # ------------------------------------------------------------ consultas
    @property
    def context(self) -> str | None:
        c = self.calls.call
        if c and c.state == "active" and self.call_session:
            return "call"
        if self.rooms.my_room and self.room_session:
            return "room"
        return None

    def _session(self) -> VideoSession | None:
        return {"call": self.call_session, "room": self.room_session}.get(self.context or "")

    def streams(self) -> list[str]:
        """Emisores remotos de los que llega video en el contexto activo."""
        s = self._session()
        return s.streams() if s else []

    def room_videos(self) -> list[tuple[str, str]]:
        """[(peer_id, tipo)] con video en mi sala, en orden de encendido."""
        room = self.rooms.my_room
        if not room:
            return []
        out = []
        for pid in self.rooms.members(room):
            if pid == self.peers.identity.peer_id:
                if self.rooms.my_video:
                    out.append((self.rooms.my_vts, pid, self.rooms.my_video))
            else:
                p = self.rooms.presence.get(pid)
                if p and p.video:
                    out.append((p.vts, pid, p.video))
        return [(pid, kind) for _, pid, kind in sorted(out)]

    def slots_free(self) -> int:
        others = [p for p, _ in self.room_videos() if p != self.peers.identity.peer_id]
        return max(0, V.MAX_ROOM_VIDEOS - len(others))

    def profile(self, kind: str) -> V.Profile:
        if kind == "screen":
            return V.SCREEN_QUALITIES.get(self.screen_quality, V.SCREEN)
        return V.PROFILES[kind]

    async def set_screen_quality(self, quality: str) -> None:
        """Cambia la calidad; si ya estoy compartiendo pantalla, se aplica al momento."""
        if quality not in V.SCREEN_QUALITIES or quality == self.screen_quality:
            return
        self.screen_quality = quality
        if self.my_kind == "screen":
            await self.start("screen")

    # ------------------------------------------------------------- acciones
    async def start(self, kind: str) -> bool:
        if kind not in V.PROFILES:
            return False
        ctx = self.context
        s = self._session()
        if not s:
            self._error("Inicia una llamada o entra en una sala para usar video")
            return False
        if ctx == "room" and self.my_kind is None and self.slots_free() == 0:
            self._error(f"Ya hay {V.MAX_ROOM_VIDEOS} videos activos en la sala (máximo para que la red aguante)")
            return False
        device = self.screen_monitor if kind == "screen" else self.camera_device
        prof = self.profile(kind)
        try:
            src = self.source_factory(kind, device)
            src.fps = prof.fps
        except Exception as e:
            self._error(f"No se pudo iniciar el video: {e}")
            return False
        loop = asyncio.get_running_loop()
        src.on_error = lambda msg: loop.call_soon_threadsafe(self._source_failed, src, msg)
        s.start_source(src, prof)
        self.my_kind, self._my_ctx = kind, ctx
        await self._signal(kind)
        self._emit_changed()
        return True

    async def stop(self) -> None:
        if not self.my_kind:
            return
        for s in (self.call_session, self.room_session):
            if s:
                s.stop_source()
        self.my_kind = None
        await self._signal(None)
        self._my_ctx = None
        self._emit_changed()

    async def toggle(self, kind: str) -> None:
        if self.my_kind == kind:
            await self.stop()
        else:
            await self.start(kind)

    async def _signal(self, kind: str | None) -> None:
        if self._my_ctx == "call" and self.calls.call:
            await self.calls.set_video(kind)
        elif self._my_ctx == "room" and self.rooms.my_room:
            await self.rooms.set_video(kind)

    def _source_failed(self, src: VideoSource, msg: str) -> None:
        s = self.call_session if self._my_ctx == "call" else self.room_session
        if s and s.source is src:
            self._error(msg)
            asyncio.ensure_future(self.stop())

    # --------------------------------------------------------- llamadas
    def _call_peers(self, call: Call) -> dict:
        conn = self.peers.connections.get(call.peer_id)
        return {call.peer_id: (conn.remote_host, call.remote_vudp) if conn and call.remote_vudp else None}

    async def _call_open(self, call: Call) -> int:
        if self.call_session:
            self.call_session.close()
        s = VideoSession(self.peers.identity.peer_id, call.key, bytes.fromhex(call.cid)[4:8],
                         lambda: self._call_peers(call))
        self._wire(s)
        self.call_session = s
        return await s.open()

    async def _call_close(self) -> None:
        s, self.call_session = self.call_session, None
        if s:
            s.close()
        if self._my_ctx == "call":
            self.my_kind = self._my_ctx = None
        self._emit_changed()

    # ------------------------------------------------------------ salas
    def _room_peers(self) -> dict:
        room = self.rooms.my_room
        out = {}
        if not room:
            return out
        for pid in self.rooms.members(room):
            if pid == self.peers.identity.peer_id:
                continue
            p, conn = self.rooms.presence.get(pid), self.peers.connections.get(pid)
            out[pid] = (conn.remote_host, p.vudp) if p and p.vudp and conn else None
        return out

    async def _room_open(self, room_id: str, key: bytes) -> int:
        await self._room_close()
        tag = hashlib.blake2b(room_id.encode(), key=b"lanspeak-video", digest_size=4).digest()
        s = VideoSession(self.peers.identity.peer_id, key, tag, self._room_peers)
        self._wire(s)
        self.room_session = s
        return await s.open()

    async def _room_close(self) -> None:
        s, self.room_session = self.room_session, None
        if s:
            s.close()
        if self._my_ctx == "room":
            self.my_kind = self._my_ctx = None
        self._emit_changed()

    def _rooms_changed(self) -> None:
        self._refresh()
        # Desempate si se pasaron del límite encendiendo a la vez
        if self._my_ctx == "room" and self.my_kind:
            order = [p for p, _ in self.room_videos()]
            me = self.peers.identity.peer_id
            if me in order and order.index(me) >= V.MAX_ROOM_VIDEOS:
                self._error(f"Se llenaron los {V.MAX_ROOM_VIDEOS} huecos de video de la sala; tu video se apagó")
                asyncio.ensure_future(self.stop())

    # ---------------------------------------------------------- comunes
    def _wire(self, s: VideoSession) -> None:
        def frame(pid: str, img: np.ndarray, mirror: bool) -> None:
            for cb in self.on_frame:
                cb(pid, img, mirror)
        s.on_frame = frame
        s.on_streams = self._emit_changed
        s.view_boxes = self.view_boxes

    def set_view_box(self, peer_id: str, box: tuple[int, int, bool] | None) -> None:
        """La interfaz avisa del tamaño (píxeles reales) al que pinta el vídeo de un
        colega; None = sin vista. Sus frames llegan ya a ese tamaño."""
        if self.view_boxes.get(peer_id) == box:
            return
        if box is None:
            self.view_boxes.pop(peer_id, None)
        else:
            self.view_boxes[peer_id] = box
        for s in (self.call_session, self.room_session):
            if s:
                s.redraw(peer_id)

    def _refresh(self) -> None:
        c = self.calls.call
        if self.call_session:
            want = {c.peer_id} if c and c.state == "active" and c.peer_video else set()
            self.call_session.set_watching(want)
        if self.room_session:
            me = self.peers.identity.peer_id
            vids = [p for p, _ in self.room_videos() if p != me][:V.MAX_ROOM_VIDEOS]
            self.room_session.set_watching(set(vids))
        self._emit_changed()

    def _emit_changed(self) -> None:
        for cb in self.on_changed:
            cb()

    def _error(self, msg: str) -> None:
        for cb in self.on_error:
            cb(msg)

    async def close(self) -> None:
        await self.stop()
        for s in (self.call_session, self.room_session):
            if s:
                s.close()
        self.call_session = self.room_session = None


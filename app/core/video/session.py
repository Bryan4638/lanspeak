"""Sesión de video sobre UDP cifrado (una por llamada y una por sala).

Paquete: [tag:4][emisor:8][sesión:8][seq:4][cifrado]   (igual que la voz de sala)
Clave por emisor = H(clave_llamada_o_sala, id_emisor, "video").

Suscripción: un emisor solo envía a quien le manda SUB (cada ~1 s). Así no se
gasta ancho de banda en quien no está mirando, y la ausencia de SUB corta el
envío solo. El SUB también pide keyframes cuando se pierde algo.

Hilos:
  * captura + codificación: hilo de la fuente (no bloquea la interfaz)
  * decodificación: un hilo por emisor remoto
  * red y cifrado: bucle asyncio
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import socket
import struct
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import av
import numpy as np
from nacl.exceptions import CryptoError
from nacl.secret import SecretBox

from app.core.video import Profile
from app.core.video.codec import VideoDecoder, VideoEncoder, fit_size, is_keyframe
from app.core.video.packets import Reassembler, SendCache, fragment, nack_packet, parse, sub_packet
from app.core.video.sources import VideoSource

log = logging.getLogger(__name__)

_HDR = struct.Struct(">4s8s8sI")
SUB_INTERVAL = 1.0
SUB_EXPIRY = 3.5
STREAM_TIMEOUT = 2.5
KEEPALIVE = 1.0  # con la pantalla quieta, un frame por segundo para que no caduque
KEY_THROTTLE = 0.3
NACK_TICK = 0.01        # cada cuánto se revisa si falta algo por pedir
BURST = 24              # datagramas seguidos antes de ceder (no saturar el WiFi)
BURST_PAUSE = 0.002
PREVIEW_WIDTH = 480
PREVIEW_FPS = 15

PeersFn = Callable[[], dict[str, tuple[str, int] | None]]  # peer_id -> (ip, puerto video) permitidos


def _box(key: bytes, peer_id: str) -> SecretBox:
    return SecretBox(hashlib.blake2b(key + bytes.fromhex(peer_id), key=b"lanspeak-video", digest_size=32).digest())


def _nonce(session: bytes, seq: int) -> bytes:
    return session + struct.pack(">I", seq) + bytes(12)


@dataclass
class _Remote:
    peer_id: str
    box: SecretBox
    session: bytes = b""
    reasm: Reassembler = field(default_factory=Reassembler)
    decoder: VideoDecoder = field(default_factory=VideoDecoder)
    pool: ThreadPoolExecutor = field(default_factory=lambda: ThreadPoolExecutor(1, thread_name_prefix="lanspeak-vdec"))
    backlog: int = 0
    last_frame: float = 0.0
    last_key_req: float = 0.0
    active: bool = False
    frames: int = 0


class _Sender:
    """Corre en el hilo de la fuente: escala, codifica, fragmenta."""

    def __init__(self, profile: Profile, mirror: bool, out: Callable[[list[bytes]], None],
                 preview: Callable[[np.ndarray, bool], None], wanted: Callable[[], bool]) -> None:
        self.profile = profile
        self.mirror = mirror
        self.out, self.preview, self.wanted = out, preview, wanted
        self.key_req = threading.Event()
        self.enc: VideoEncoder | None = None
        self.fid = 0
        self.frames = 0
        self.skipped = 0
        self._last_hash = b""
        self._last_sent = 0.0
        self._last_preview = 0.0
        self.preview_fps = min(PREVIEW_FPS, profile.fps)

    def __call__(self, frame: av.VideoFrame) -> None:
        # Escalar una sola vez: lo usan el codificador y la vista propia
        w, h = fit_size(frame.width, frame.height, self.profile)
        scaled = frame.reformat(w, h, "yuv420p")
        now = time.monotonic()
        if now - self._last_preview >= 1 / self.preview_fps:
            self._last_preview = now
            pw = min(PREVIEW_WIDTH, w)
            ph = max(2, int(h * pw / w) // 2 * 2)
            self.preview(scaled.reformat(pw, ph, "rgba").to_ndarray(), self.mirror)
        if not self.wanted():
            return  # nadie mirando: no gastar CPU codificando
        force = self.key_req.is_set()
        # Pantalla quieta: no codificar ni enviar el mismo frame una y otra vez
        digest = hashlib.blake2b(bytes(scaled.planes[0]), digest_size=16).digest()
        if digest == self._last_hash and not force and now - self._last_sent < KEEPALIVE and self.enc:
            self.skipped += 1
            return
        self._last_hash, self._last_sent = digest, now
        if not self.enc or (self.enc.width, self.enc.height) != (w, h):
            self.enc = VideoEncoder(w, h, self.profile)
            force = True
        self.key_req.clear()
        for data in self.enc.encode(scaled, keyframe=force):
            self.fid += 1
            self.frames += 1
            self.out(fragment(self.fid, data, is_keyframe(data)))


class _Proto(asyncio.DatagramProtocol):
    def __init__(self, owner: VideoSession) -> None:
        self.owner = owner
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:
        self.owner._on_datagram(data, addr)

    def error_received(self, exc) -> None:
        pass


class VideoSession:
    def __init__(self, my_id: str, key: bytes, tag: bytes, peers_fn: PeersFn) -> None:
        self.my_id = my_id
        self._my_tag = bytes.fromhex(my_id)[:8]
        self._key = key
        self._tag = tag
        self._my_box = _box(key, my_id)
        self._session = os.urandom(8)
        self._seq = 0
        self.peers_fn = peers_fn
        self.watching: set[str] = set()
        self._subs: dict[str, tuple[tuple[str, int], float]] = {}
        self._remotes: dict[bytes, _Remote] = {}
        self._proto: _Proto | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._source: VideoSource | None = None
        self._sender: _Sender | None = None
        self._last_key_force = 0.0
        # Numeración de frames continua durante toda la sesión: si cada vez que se
        # vuelve a compartir empezara de 0, el receptor (que descarta lo «viejo»)
        # ignoraría todo hasta alcanzar el número anterior.
        self._next_fid = 0
        self._cache = SendCache()
        self._outq: deque[tuple[bytes, tuple[str, int]]] = deque()
        self._draining = False
        self._nack_task: asyncio.Task | None = None
        self._media = asyncio.Event()  # llegó vídeo: despierta al bucle de NACK
        self.tx_packets = 0
        self.resent = 0
        self.rx_packets = 0

        self.on_frame: Callable[[str, np.ndarray, bool], None] = lambda pid, img, mirror: None
        self.on_streams: Callable[[], None] = lambda: None

    # ----------------------------------------------------------- ciclo de vida
    async def open(self) -> int:
        self._loop = asyncio.get_running_loop()
        _, self._proto = await self._loop.create_datagram_endpoint(lambda: _Proto(self), local_addr=("0.0.0.0", 0))
        sock = self._proto.transport.get_extra_info("socket")
        for opt in (socket.SO_RCVBUF, socket.SO_SNDBUF):
            try:
                sock.setsockopt(socket.SOL_SOCKET, opt, 4 * 1024 * 1024)
            except OSError:
                pass
        self._task = asyncio.ensure_future(self._tick())
        self._nack_task = asyncio.ensure_future(self._nack_loop())
        return self.port

    @property
    def port(self) -> int:
        return self._proto.transport.get_extra_info("sockname")[1] if self._proto and self._proto.transport else 0

    def close(self) -> None:
        self.stop_source()
        for t in (self._task, self._nack_task):
            if t:
                t.cancel()
        self._task = self._nack_task = None
        self._outq.clear()
        if self._proto and self._proto.transport:
            self._proto.transport.close()
        self._proto = None
        for r in self._remotes.values():
            r.pool.shutdown(wait=False, cancel_futures=True)
        self._remotes.clear()

    # ------------------------------------------------------------------ envío
    @property
    def source(self) -> VideoSource | None:
        return self._source

    def start_source(self, source: VideoSource, profile: Profile) -> None:
        self.stop_source()
        loop = self._loop

        def out(frags: list[bytes]) -> None:
            self._threadsafe(self._send_frags, frags)

        def preview(img: np.ndarray, mirror: bool) -> None:
            self._threadsafe(self.on_frame, "me", img, mirror)

        self._sender = _Sender(profile, source.mirror, out, preview, lambda: bool(self._subs))
        self._sender.fid = self._next_fid
        self._source = source
        source.start(self._sender)

    def stop_source(self) -> None:
        if self._source:
            self._source.stop()
        if self._sender:
            # margen por si el hilo de captura aún numera algún frame al parar
            self._next_fid = self._sender.fid + 100
        self._source = self._sender = None

    def _threadsafe(self, fn, *args) -> None:
        try:
            if self._loop and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:
            pass

    def _datagram(self, payload: bytes) -> bytes:
        self._seq += 1
        ct = self._my_box.encrypt(payload, _nonce(self._session, self._seq)).ciphertext
        return _HDR.pack(self._tag, self._my_tag, self._session, self._seq) + ct

    def _send_frags(self, frags: list[bytes]) -> None:
        if not self._proto or not self._proto.transport or not self._subs:
            return
        self._cache.add(frags)  # por si hay que reenviar algún fragmento
        targets = [addr for addr, _ in self._subs.values()]
        out = []
        for f in frags:
            dg = self._datagram(f)
            out.extend((dg, addr) for addr in targets)
            self.tx_packets += 1
        self._enqueue(out)

    def _enqueue(self, items: list[tuple[bytes, tuple[str, int]]]) -> None:
        """Envía en tandas de BURST: un frame grande de golpe desborda colas del WiFi."""
        self._outq.extend(items)
        if not self._draining:
            self._drain()

    def _drain(self) -> None:
        tr = self._proto.transport if self._proto else None
        if not tr:
            self._outq.clear()
            self._draining = False
            return
        for _ in range(min(BURST, len(self._outq))):
            dg, addr = self._outq.popleft()
            tr.sendto(dg, addr)
        self._draining = bool(self._outq)
        if self._draining:
            self._loop.call_later(BURST_PAUSE, self._drain)

    def _resend(self, fid: int, idxs: list[int], addr) -> None:
        frags = self._cache.get(fid, idxs)
        if frags:
            self.resent += len(frags)
            self._enqueue([(self._datagram(f), addr) for f in frags])

    def _send_sub(self, peer_id: str, want_key: bool) -> None:
        ep = self.peers_fn().get(peer_id)
        if ep and self._proto and self._proto.transport:
            self._proto.transport.sendto(self._datagram(sub_packet(want_key)), ep)

    def _request_key(self) -> None:
        now = time.monotonic()
        if self._sender and now - self._last_key_force > KEY_THROTTLE:
            self._last_key_force = now
            self._sender.key_req.set()

    # --------------------------------------------------------------- recepción
    def set_watching(self, peers: set[str]) -> None:
        new = peers - self.watching
        self.watching = set(peers)
        for pid in new:
            self._send_sub(pid, True)
        changed = False
        for r in self._remotes.values():
            if r.peer_id not in self.watching and r.active:
                r.active = False
                changed = True
        if changed:
            self.on_streams()

    def streams(self) -> list[str]:
        return [r.peer_id for r in self._remotes.values() if r.active]

    def _remote_for(self, sender: bytes) -> _Remote | None:
        r = self._remotes.get(sender)
        allowed = self.peers_fn()
        if r:
            return r if r.peer_id in allowed else None
        for pid in allowed:
            if bytes.fromhex(pid)[:8] == sender:
                r = self._remotes[sender] = _Remote(pid, _box(self._key, pid))
                return r
        return None

    def _on_datagram(self, data: bytes, addr) -> None:
        if len(data) < _HDR.size + SecretBox.MACBYTES:
            return
        tag, sender, session, seq = _HDR.unpack_from(data)
        if tag != self._tag or sender == self._my_tag:
            return
        r = self._remote_for(sender)
        if not r:
            return
        try:
            payload = r.box.decrypt(data[_HDR.size:], _nonce(session, seq))
        except CryptoError:
            return
        if session != r.session:  # el emisor reinició: decodificador nuevo
            r.session = session
            r.reasm = Reassembler()
            r.decoder = VideoDecoder()
        self.rx_packets += 1
        msg = parse(payload)
        if not msg:
            return
        now = time.monotonic()
        if msg[0] == "sub":
            new = r.peer_id not in self._subs
            self._subs[r.peer_id] = (addr, now)
            if new or msg[1]:
                self._request_key()
            return
        if msg[0] == "nack":
            if r.peer_id in self._subs:
                self._resend(msg[1], msg[2], addr)
            return
        if r.peer_id not in self.watching:
            return
        _, fid, idx, cnt, key, chunk = msg
        for data, _key in r.reasm.push(fid, idx, cnt, key, chunk, now):
            self._decode(r, data)
        self._check_remote(r, now)
        self._media.set()

    def _check_remote(self, r: _Remote, now: float) -> None:
        """Pedir lo perdido (NACK) y, si ya no hay remedio, un keyframe."""
        ep = self.peers_fn().get(r.peer_id)
        if ep and self._proto and self._proto.transport:
            for fid, idxs in r.reasm.tick(now):
                self._proto.transport.sendto(self._datagram(nack_packet(fid, idxs)), ep)
        if r.reasm.need_key and now - r.last_key_req > KEY_THROTTLE:
            r.last_key_req = now
            self._send_sub(r.peer_id, True)

    async def _nack_loop(self) -> None:
        """Revisa cada NACK_TICK si falta algo por pedir, pero solo mientras hay un
        frame a medias: sin vídeo entrante duerme (antes despertaba 100 veces/s
        durante toda la estancia en la sala)."""
        while True:
            await self._media.wait()
            self._media.clear()
            pending = True
            while pending:
                await asyncio.sleep(NACK_TICK)
                now = time.monotonic()
                pending = False
                for r in list(self._remotes.values()):
                    if r.peer_id in self.watching and r.reasm.max_seen > r.reasm.last:
                        pending = True
                        self._check_remote(r, now)

    def _decode(self, r: _Remote, data: bytes) -> None:
        convert = r.backlog <= 1  # si vamos atrasados, decodificar sin pintar
        r.backlog += 1
        dec = r.decoder
        fut = self._loop.run_in_executor(r.pool, _safe_decode, dec, data, convert)
        fut.add_done_callback(lambda f, r=r, dec=dec: self._decoded(r, dec, f))

    def _decoded(self, r: _Remote, dec: VideoDecoder, fut: asyncio.Future) -> None:
        r.backlog -= 1
        if fut.cancelled() or dec is not r.decoder:
            return
        ok, img = fut.result()
        if not ok:
            r.reasm.broken = r.reasm.need_key = True
            return
        r.last_frame = time.monotonic()
        r.frames += 1
        if not r.active and r.peer_id in self.watching:
            r.active = True
            self.on_streams()
        if img is not None and r.active:
            self.on_frame(r.peer_id, img, False)

    async def _tick(self) -> None:
        last_sub = 0.0
        while True:
            await asyncio.sleep(0.25)
            now = time.monotonic()
            if now - last_sub >= SUB_INTERVAL:
                last_sub = now
                for pid in self.watching:
                    r = next((x for x in self._remotes.values() if x.peer_id == pid), None)
                    self._send_sub(pid, bool(r and r.reasm.need_key))
            for pid in [p for p, (_, t) in self._subs.items() if now - t > SUB_EXPIRY]:
                del self._subs[pid]
            allowed = self.peers_fn()
            for pid in [p for p in self._subs if p not in allowed]:
                del self._subs[pid]
            changed = False
            for r in self._remotes.values():
                if r.active and now - r.last_frame > STREAM_TIMEOUT:
                    r.active = False
                    changed = True
            if changed:
                self.on_streams()


def _safe_decode(dec: VideoDecoder, data: bytes, convert: bool) -> tuple[bool, np.ndarray | None]:
    try:
        return True, dec.decode(data, convert)
    except Exception:
        return False, None

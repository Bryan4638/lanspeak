"""Voz de grupo en salas: malla P2P o supernodo mezclador.

MALLA (salas pequeñas, < SUPERNODE_MIN personas)
  Cada miembro envía su Opus a todos los demás mientras habla. Latencia mínima.

SUPERNODO (salas grandes)
  Todos envían su voz SOLO al supernodo, que la decodifica, la mezcla y manda
  UNA pista a cada oyente:
    * a quien no habla: la mezcla completa (se cifra una vez y se manda a todos)
    * a cada hablante: la mezcla sin su propia voz ("mix-minus", sin eco)
  Así cada equipo sube 1 flujo y baja 1 flujo, hablen cuantos hablen.
  El supernodo es el miembro con el peer_id más bajo entre los que tienen voz:
  todos lo calculan igual, sin negociar. Si se va, se elige otro al instante.

Paquete directo: [sala:4][emisor:8][sesión:8][seq:4][cifrado(opus)]
Paquete mezcla:  [mezcla:4][supernodo:8][sesión:8][seq:4][cifrado(frame:4 n:1 hablantes:8·n opus)]
  * Claves = H(clave_sala, id_emisor) (distinta etiqueta para la mezcla): sin
    la clave de la sala no se puede escuchar ni inyectar audio.
  * nonce = sesión ‖ seq, con seq único por paquete cifrado.
  * `frame` es el reloj del mezclador: ordena el búfer de jitter del oyente
    aunque cambie entre mezcla completa y mix-minus.
"""

from __future__ import annotations

import asyncio
import collections
import hashlib
import logging
import os
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
from nacl.exceptions import CryptoError
from nacl.secret import SecretBox

from app.core.audio import FRAME_MS, FRAME_SAMPLES
from app.core.audio.codec import OpusDecoder, OpusEncoder
from app.core.audio.dsp import apply_gain, mix
from app.core.audio.jitter import JitterBuffer
from app.core.rooms import RoomsService
from app.core.voice import CallManager

log = logging.getLogger(__name__)

_HDR = struct.Struct(">4s8s8sI")
_MIXHDR = struct.Struct(">IB")
SPEAKING_HOLD = 0.35
SUPERNODE_MIN = 8  # a partir de cuántas personas (con voz) se usa supernodo
MAX_TAGS = 16  # hablantes anunciados por paquete de mezcla


def _room_tag(room_id: str) -> bytes:
    return hashlib.blake2b(room_id.encode(), digest_size=4).digest()


def _mix_tag(room_id: str) -> bytes:
    return hashlib.blake2b(room_id.encode(), key=b"lanspeak-mix", digest_size=4).digest()


def _sender_box(room_key: bytes, peer_id: str, label: bytes = b"lanspeak-room-voice") -> SecretBox:
    return SecretBox(hashlib.blake2b(room_key + bytes.fromhex(peer_id), key=label, digest_size=32).digest())


def _mix_box(room_key: bytes, peer_id: str) -> SecretBox:
    return _sender_box(room_key, peer_id, b"lanspeak-room-mix")


def _nonce(session: bytes, seq: int) -> bytes:
    return session + struct.pack(">I", seq) + bytes(12)


def elect_supernode(candidates: list[str]) -> str | None:
    """Determinista: mismo resultado en todos los miembros con la misma vista."""
    return min(candidates) if len(candidates) >= SUPERNODE_MIN else None


@dataclass
class _Remote:
    peer_id: str
    box: SecretBox
    decoder: OpusDecoder = field(default_factory=OpusDecoder)
    jitter: JitterBuffer = field(default_factory=JitterBuffer)
    session: bytes = b""
    last_rx: float = 0.0
    speaking: bool = False


class _Proto(asyncio.DatagramProtocol):
    def __init__(self, owner: RoomVoice) -> None:
        self.owner = owner
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:
        self.owner._on_datagram(data)

    def error_received(self, exc) -> None:
        pass


class RoomVoice:
    def __init__(self, rooms: RoomsService, calls: CallManager) -> None:
        self.rooms = rooms
        self.calls = calls  # ajustes, mute/deafen, PTT, VAD y volumen por colega compartidos
        self.me = rooms.identity.peer_id
        self._proto: _Proto | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._room_id: str | None = None
        self._key: bytes = b""
        self._tag = b""
        self._mtag = b""
        self._my_tag = bytes.fromhex(self.me)[:8]
        self._session = b""
        self._seq = 0
        self._seq_lock = threading.Lock()
        self._encoder: OpusEncoder | None = None
        self._remotes: dict[bytes, _Remote] = {}  # sender_tag -> estado
        self._audio = None
        self._watch: asyncio.Task | None = None
        self.tx_packets = 0
        self.rx_packets = 0
        self.tx_datagrams = 0

        # Supernodo
        self.supernode: str | None = None
        self._mix_in: _Remote | None = None  # oyente: la pista que llega del supernodo
        self._mixer: _Mixer | None = None  # si yo soy el supernodo

        self.on_speaking: list[Callable[[str, bool], None]] = []
        self.on_mode: list[Callable[[str | None], None]] = []  # cambia el supernodo

        rooms.voice_start = self.start
        rooms.voice_stop = self.stop
        rooms.on_changed.append(self._update_mode)

    @property
    def active(self) -> bool:
        return self._room_id is not None

    @property
    def is_supernode(self) -> bool:
        return self.supernode == self.me

    def speaking(self) -> set[str]:
        return {r.peer_id for r in self._remotes.values() if r.speaking}

    # ------------------------------------------------------------ ciclo vida
    async def start(self, room_id: str, key: bytes) -> int:
        await self.stop()
        self._loop = asyncio.get_running_loop()
        _, self._proto = await self._loop.create_datagram_endpoint(lambda: _Proto(self), local_addr=("0.0.0.0", 0))
        self._room_id, self._key = room_id, key
        self._tag, self._mtag = _room_tag(room_id), _mix_tag(room_id)
        self._session, self._seq = os.urandom(8), 0
        self._encoder = OpusEncoder()
        self._remotes.clear()
        self.calls.stop_mic_test()
        try:
            self._audio = self.calls.open_audio(self._on_capture, self._pull)
        except Exception as e:
            log.exception("Audio de sala")
            self._audio = None
            self.calls._error(f"No se pudo abrir el audio: {e}")
        self._watch = asyncio.ensure_future(self._speaking_watch())
        self._update_mode()
        return self._proto.transport.get_extra_info("sockname")[1]

    async def stop(self) -> None:
        if self._watch:
            self._watch.cancel()
            self._watch = None
        if self._audio:
            self._audio.stop()
            self._audio = None
        self._set_supernode(None)
        if self._proto and self._proto.transport:
            self._proto.transport.close()
        self._proto = None
        for r in list(self._remotes.values()):
            if r.speaking:
                self._emit(r.peer_id, False)
        self._remotes.clear()
        self._room_id = None
        self._encoder = None

    # ------------------------------------------------------------ supernodo
    def _candidates(self) -> list[str]:
        """Miembros de mi sala con la voz funcionando (incluido yo)."""
        return [self.me] + [pid for pid, _ in self.rooms.voice_endpoints()]

    def _update_mode(self) -> None:
        if not self._room_id:
            return
        self._set_supernode(elect_supernode(self._candidates()))

    def _set_supernode(self, sn: str | None) -> None:
        if sn == self.supernode:
            return
        old, self.supernode = self.supernode, sn
        self._mix_in = None
        if self._mixer and sn != self.me:
            self._mixer.stop()
            self._mixer = None
        if sn == self.me and not self._mixer:
            for r in self._remotes.values():
                r.jitter.reset()
            self._mixer = _Mixer(self)
            self._mixer.start()
        if old is not None or sn is not None:
            log.info("Voz de sala: %s", "malla P2P" if sn is None else
                     "soy el supernodo" if sn == self.me else f"supernodo {sn[:8]}")
            for cb in self.on_mode:
                cb(sn)

    # --------------------------------------------------------------- envío
    def _datagram(self, tag: bytes, box: SecretBox, payload: bytes) -> bytes:
        with self._seq_lock:
            self._seq += 1
            seq = self._seq
        ct = box.encrypt(payload, _nonce(self._session, seq)).ciphertext
        return _HDR.pack(tag, self._my_tag, self._session, seq) + ct

    def _send(self, datagram: bytes, addrs) -> None:
        tr = self._proto.transport if self._proto else None
        if not tr:
            return
        for addr in addrs:
            tr.sendto(datagram, addr)
            self.tx_datagrams += 1

    def _on_capture(self, pcm: np.ndarray) -> None:
        tx = self.calls.process_capture(pcm)
        if not tx or not self._proto or not self._proto.transport or not self._encoder:
            return
        if self._mixer:  # soy el supernodo: mi voz entra directa en la mezcla
            self._mixer.own(pcm)
            return
        targets = self.rooms.voice_endpoints()
        if self.supernode:
            targets = [t for t in targets if t[0] == self.supernode]
        packets = self._encoder.encode(pcm)
        if not targets:
            return
        box = _sender_box(self._key, self.me)
        for pkt in packets:
            self._send(self._datagram(self._tag, box, pkt), [addr for _, addr in targets])
            self.tx_packets += 1

    # ------------------------------------------------------------ recepción
    def _remote_for(self, sender_tag: bytes) -> _Remote | None:
        r = self._remotes.get(sender_tag)
        if r:
            return r
        # Solo aceptamos audio de quien está presente en la sala (y no vetado)
        for pid in self.rooms.members(self._room_id or ""):
            if pid != self.me and bytes.fromhex(pid)[:8] == sender_tag:
                r = _Remote(pid, _sender_box(self._key, pid))
                self._remotes[sender_tag] = r
                return r
        return None

    def _mark_speaking(self, r: _Remote) -> None:
        r.last_rx = time.monotonic()
        if not r.speaking:
            r.speaking = True
            self._emit(r.peer_id, True)

    def _on_datagram(self, data: bytes) -> None:
        if len(data) < _HDR.size + SecretBox.MACBYTES or not self._room_id:
            return
        tag, sender, session, seq = _HDR.unpack_from(data)
        if tag == self._mtag:
            self._on_mix(sender, session, seq, data[_HDR.size:])
            return
        if tag != self._tag:
            return
        if self.supernode and not self._mixer:
            return  # con supernodo solo escuchamos su mezcla (evita oír doble)
        r = self._remote_for(sender)
        if not r or self.rooms.peer_room(r.peer_id) != self._room_id:
            return
        try:
            payload = r.box.decrypt(data[_HDR.size:], _nonce(session, seq))
        except CryptoError:
            return
        if session != r.session:  # volvió a entrar: reiniciar su flujo
            r.session = session
            r.jitter.reset()
            r.decoder = OpusDecoder()
        self.rx_packets += 1
        self._mark_speaking(r)
        if self.calls.deafened and not self._mixer:
            return  # el supernodo decodifica igual: los demás necesitan la mezcla
        try:
            pcm = r.decoder.decode(payload)
        except Exception:
            return
        if pcm is not None:
            r.jitter.push(seq, pcm)

    def _on_mix(self, sender: bytes, session: bytes, seq: int, ct: bytes) -> None:
        sn = self.supernode
        if not sn or self._mixer or bytes.fromhex(sn)[:8] != sender:
            return
        m = self._mix_in
        if not m or m.peer_id != sn:
            m = self._mix_in = _Remote(sn, _mix_box(self._key, sn))
        try:
            payload = m.box.decrypt(ct, _nonce(session, seq))
        except CryptoError:
            return
        if len(payload) < _MIXHDR.size:
            return
        frame_no, n = _MIXHDR.unpack_from(payload)
        off = _MIXHDR.size + 8 * n
        if session != m.session:
            m.session = session
            m.jitter.reset()
            m.decoder = OpusDecoder()
        self.rx_packets += 1
        for i in range(min(n, MAX_TAGS)):  # quién habla (para los indicadores)
            tag = payload[_MIXHDR.size + 8 * i:_MIXHDR.size + 8 * (i + 1)]
            r = self._remote_for(tag)
            if r:
                self._mark_speaking(r)
        if self.calls.deafened:
            return
        try:
            pcm = m.decoder.decode(payload[off:])
        except Exception:
            return
        if pcm is not None:
            m.jitter.push(frame_no, pcm)

    def _pull(self) -> np.ndarray:
        """Hilo de audio: lo que suena por mis altavoces."""
        if self.calls.deafened:
            return np.zeros(FRAME_SAMPLES, np.int16)
        mixer = self._mixer
        if mixer:
            return mixer.playback()
        frames = []
        if self.supernode:
            m = self._mix_in
            f = m.jitter.pop() if m else None
            if f is not None:
                frames.append(f)
        else:
            for r in list(self._remotes.values()):
                f = r.jitter.pop()
                if f is not None:
                    frames.append(apply_gain(f, self.calls.peer_volume.get(r.peer_id, 1.0)))
        return mix(frames, FRAME_SAMPLES)

    async def _speaking_watch(self) -> None:
        while True:
            await asyncio.sleep(0.1)
            now = time.monotonic()
            for r in list(self._remotes.values()):
                if r.speaking and now - r.last_rx > SPEAKING_HOLD:
                    r.speaking = False
                    self._emit(r.peer_id, False)

    def _emit(self, peer_id: str, v: bool) -> None:
        for cb in self.on_speaking:
            cb(peer_id, v)


class _Mixer:
    """Reloj de 20 ms del supernodo (hilo propio: no depende de la interfaz
    ni de que haya tarjeta de sonido)."""

    def __init__(self, rv: RoomVoice) -> None:
        self.rv = rv
        self.frame_no = 0
        self._own: np.ndarray | None = None
        self._play: collections.deque[np.ndarray] = collections.deque(maxlen=5)
        self._full = OpusEncoder()
        self._minus: dict[str, OpusEncoder] = {}
        self._box = _mix_box(rv._key, rv.me)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.ticks_sent = 0

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="lanspeak-mixer")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def own(self, pcm: np.ndarray) -> None:
        self._own = pcm

    def playback(self) -> np.ndarray:
        try:
            return self._play.popleft()
        except IndexError:
            return np.zeros(FRAME_SAMPLES, np.int16)

    def _run(self) -> None:
        period = FRAME_MS / 1000
        nxt = time.monotonic()
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("Mezclador del supernodo")
            nxt += period
            delay = nxt - time.monotonic()
            if delay > 0:
                self._stop.wait(delay)
            elif delay < -0.2:  # nos atrasamos mucho (equipo suspendido): no recuperar a ráfagas
                nxt = time.monotonic()

    def tick(self) -> None:
        rv = self.rv
        self.frame_no = (self.frame_no + 1) & 0xFFFFFFFF
        frames: dict[str, np.ndarray] = {}
        for r in list(rv._remotes.values()):
            f = r.jitter.pop()
            if f is not None:
                frames[r.peer_id] = f
        own, self._own = self._own, None

        # Lo que oigo yo (el supernodo también es un oyente normal)
        if not rv.calls.deafened:
            vol = rv.calls.peer_volume
            self._play.append(mix([apply_gain(f, vol.get(p, 1.0)) for p, f in frames.items()], FRAME_SAMPLES))

        speakers = dict(frames)
        if own is not None:
            speakers[rv.me] = own
        if not speakers or not rv._loop:
            return
        endpoints = dict(rv.rooms.voice_endpoints())

        def packet(opus: bytes, tags: list[str]) -> bytes:
            tags = tags[:MAX_TAGS]
            body = _MIXHDR.pack(self.frame_no, len(tags)) + b"".join(bytes.fromhex(t)[:8] for t in tags) + opus
            return rv._datagram(rv._mtag, self._box, body)

        out: list[tuple[bytes, list]] = []
        names = list(speakers)
        listeners = [addr for pid, addr in endpoints.items() if pid not in speakers]
        for opus in self._full.encode(mix(list(speakers.values()), FRAME_SAMPLES)):
            if listeners:
                out.append((packet(opus, names), listeners))
        for pid in names:  # cada hablante: todo menos su propia voz
            if pid == rv.me or pid not in endpoints:
                continue
            others = [f for q, f in speakers.items() if q != pid]
            if not others:
                continue
            enc = self._minus.setdefault(pid, OpusEncoder())
            for opus in enc.encode(mix(others, FRAME_SAMPLES)):
                out.append((packet(opus, [q for q in names if q != pid]), [endpoints[pid]]))
        for pid in [p for p in self._minus if p not in speakers and p not in endpoints]:
            del self._minus[pid]  # se fue de la sala
        if out:
            self.ticks_sent += 1
            try:
                rv._loop.call_soon_threadsafe(self._flush, out)
            except RuntimeError:
                pass

    def _flush(self, out) -> None:
        for dg, addrs in out:
            self.rv._send(dg, addrs)

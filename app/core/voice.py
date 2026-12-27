"""Llamadas de voz 1:1.

Señalización por la conexión TCP cifrada del peer; audio por UDP cifrado
(media.py) con Opus a 48 kHz y frames de 20 ms.

Estados:  idle → outgoing/incoming (sonando) → active → idle

Pipeline de envío:   micro → nivel → (VAD | PTT) y no muteado → Opus → UDP
Pipeline de llegada: UDP → Opus → jitter buffer → ganancia por colega → altavoz
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import numpy as np

from app.core import protocol
from app.core.audio import FRAME_SAMPLES
from app.core.audio.codec import OpusDecoder, OpusEncoder
from app.core.audio.dsp import VoiceGate, apply_gain, mix, rms_dbfs
from app.core.audio.jitter import JitterBuffer
from app.core.audio.media import MediaSocket
from app.core.audio.processing import AudioProcessor
from app.core.peers import PeerManager, PeerState

log = logging.getLogger(__name__)

RING_TIMEOUT = 30.0
SPEAKING_HOLD = 0.35  # s sin paquetes => el colega dejó de hablar

# Tipos de mensaje de señalización
CALL_INVITE = "call_invite"  # {cid, udp, key}
CALL_ACCEPT = "call_accept"  # {cid, udp}
CALL_REJECT = "call_reject"  # {cid, reason}
CALL_END = "call_end"  # {cid}
CALL_MUTE = "call_mute"  # {cid, muted, deafened}
CALL_VIDEO = "call_video"  # {cid, video: "camera" | "screen" | None}


@dataclass
class Call:
    cid: str
    peer_id: str
    outgoing: bool
    key: bytes
    state: str = "ringing"  # ringing | active
    started_at: float = 0.0
    remote_udp: int = 0
    peer_muted: bool = False
    peer_deafened: bool = False
    sock: MediaSocket | None = None
    ring_task: asyncio.Task | None = None
    speaking_remote: bool = False
    last_rx: float = 0.0
    remote_vudp: int = 0  # puerto de video del otro
    peer_video: str | None = None  # "camera" | "screen" si el otro envía video
    my_video: str | None = None


AudioFactory = Callable[..., object]  # firma de AudioIO


class VoiceSettings:
    def __init__(self) -> None:
        self.mode = "vad"  # vad | ptt
        self.vad_threshold_db = -45.0
        self.input_device: int | None = None
        self.output_device: int | None = None
        self.noise_suppression = True
        self.echo_cancellation = True
        self.auto_gain = False


class CallManager:
    def __init__(self, peers: PeerManager, audio_factory: AudioFactory | None = None) -> None:
        self.peers = peers
        self.settings = VoiceSettings()
        self.call: Call | None = None
        self.muted = False
        self.deafened = False
        self.ptt_pressed = False
        self.peer_volume: dict[str, float] = {}  # 0.0 – 2.0

        if audio_factory is None:
            from app.core.audio.devices import AudioIO
            audio_factory = AudioIO
        self._audio_factory = audio_factory
        s = self.settings
        self.processor = AudioProcessor(s.noise_suppression, s.echo_cancellation, s.auto_gain)
        self._audio = None
        self._test_audio = None  # prueba de micro (sin llamada)
        self._encoder: OpusEncoder | None = None
        self._decoder: OpusDecoder | None = None
        self._jitter = JitterBuffer()
        self._gate = VoiceGate(self.settings.vad_threshold_db)
        self._speaking_task: asyncio.Task | None = None
        self._zero_frames = 0  # micro entregando ceros exactos => sin permiso
        self._warned_silent = False
        # Otra fuente de voz (salas) ocupa el audio: no se aceptan llamadas privadas.
        self.is_busy: Callable[[], bool] = lambda: False
        # Video (lo conecta VideoService): abre la sesión de video → puerto UDP
        self.video_open: Callable[[Call], Awaitable[int]] | None = None
        self.video_close: Callable[[], Awaitable[None]] | None = None

        # eventos
        self.on_call: list[Callable[[Call | None], None]] = []  # cambio de estado
        self.on_level: list[Callable[[float, bool], None]] = []  # (dBFS micro, transmitiendo)
        self.on_remote_speaking: list[Callable[[str, bool], None]] = []
        self.on_error: list[Callable[[str], None]] = []
        self.on_ended: list[Callable[[str, str], None]] = []  # (peer_id, motivo)

        for t, h in [(CALL_INVITE, self._rx_invite), (CALL_ACCEPT, self._rx_accept),
                     (CALL_REJECT, self._rx_reject), (CALL_END, self._rx_end), (CALL_MUTE, self._rx_mute),
                     (CALL_VIDEO, self._rx_video)]:
            peers.on_message(t, h)
        peers.on_update(self._peer_updated)
        peers.on_remove(self._peer_removed)

    # ================================================================== API
    async def start_call(self, peer_id: str) -> bool:
        if self.call:
            self._error("Ya estás en una llamada")
            return False
        if self.is_busy():
            self._error("Sal de la sala de voz para hacer una llamada privada")
            return False
        if peer_id not in self.peers.connections:
            self._error("El colega no está conectado")
            return False
        call = Call(cid=os.urandom(8).hex(), peer_id=peer_id, outgoing=True, key=os.urandom(32))
        call.sock = await self._open_socket(call)
        self.call = call
        vudp = await self._open_video(call)
        ok = await self.peers.send(peer_id, {"t": CALL_INVITE, "cid": call.cid, "udp": call.sock.port, "key": call.key,
                                             "vudp": vudp})
        if not ok:
            await self._teardown("error")
            self._error("No se pudo contactar al colega")
            return False
        call.ring_task = asyncio.ensure_future(self._ring_timeout(call))
        self._emit_call()
        return True

    async def accept(self) -> None:
        call = self.call
        if not call or call.outgoing or call.state != "ringing":
            return
        call.sock = await self._open_socket(call)
        vudp = await self._open_video(call)
        await self.peers.send(call.peer_id, {"t": CALL_ACCEPT, "cid": call.cid, "udp": call.sock.port, "vudp": vudp})
        self._activate(call)

    async def reject(self) -> None:
        call = self.call
        if call and not call.outgoing and call.state == "ringing":
            await self.peers.send(call.peer_id, {"t": CALL_REJECT, "cid": call.cid, "reason": "rejected"})
            await self._teardown("rejected_by_me")

    async def hangup(self) -> None:
        call = self.call
        if not call:
            return
        await self.peers.send(call.peer_id, {"t": CALL_END, "cid": call.cid})
        await self._teardown("hangup")

    async def set_muted(self, v: bool) -> None:
        self.muted = v
        await self._send_mute_state()

    async def set_deafened(self, v: bool) -> None:
        self.deafened = v
        if v:
            self._jitter.reset()
        await self._send_mute_state()

    def set_ptt(self, pressed: bool) -> None:
        self.ptt_pressed = pressed

    def set_mode(self, mode: str) -> None:
        if mode in ("vad", "ptt"):
            self.settings.mode = mode

    def set_vad_threshold(self, db: float) -> None:
        self.settings.vad_threshold_db = db
        self._gate.threshold_db = db

    def set_peer_volume(self, peer_id: str, vol: float) -> None:
        self.peer_volume[peer_id] = max(0.0, min(2.0, vol))

    def set_processing(self, *, noise: bool | None = None, echo: bool | None = None, agc: bool | None = None) -> None:
        s = self.settings
        if noise is not None:
            s.noise_suppression = noise
        if echo is not None:
            s.echo_cancellation = echo
        if agc is not None:
            s.auto_gain = agc
        self.processor.reconfigure(s.noise_suppression, s.echo_cancellation, s.auto_gain)

    def open_audio(self, on_capture, pull, what: str = "el audio"):
        """Abre micro/altavoz pasando por el procesado (ruido, eco, ganancia).
        Lo usan las llamadas, la voz de sala y la prueba de micro. No espera: los
        dispositivos se abren en segundo plano y, si fallan, se avisa con on_error."""
        proc = self.processor

        def cap(pcm: np.ndarray) -> None:
            on_capture(proc.capture(pcm))

        def play() -> np.ndarray:
            out = pull()
            proc.render(out)
            return out

        audio = self._audio_factory(cap if on_capture else None, play if pull else None,
                                    self.settings.input_device, self.settings.output_device)

        def ready() -> None:  # ya abiertos: alinear la cancelación de eco con su latencia
            lat = getattr(audio, "latency_ms", 0) or 0
            if isinstance(lat, (int, float)) and lat > 0:
                proc.set_delay(lat + 10)
        audio.on_ready = ready
        audio.on_error = lambda msg: self._error(f"No se pudo abrir {what}: {msg}")
        audio.start()
        ready()  # por si la fuente abre al momento (pruebas)
        return audio

    def start_mic_test(self) -> bool:
        """Abre solo el micro para ver el nivel (calibrar la activación por voz)."""
        if self._test_audio or self._audio:
            return True
        try:
            self._test_audio = self.open_audio(self._on_capture_test, None, "el micrófono")
            return True
        except Exception as e:
            self._test_audio = None
            self._error(f"No se pudo abrir el micrófono: {e}")
            return False

    def stop_mic_test(self) -> None:
        if self._test_audio:
            self._test_audio.stop()
            self._test_audio = None

    async def close(self) -> None:
        self.stop_mic_test()
        if self.call:
            await self.hangup()

    # ========================================================= señalización
    async def _rx_invite(self, peer_id: str, m: dict) -> None:
        cid, key, udp = m.get("cid"), m.get("key"), m.get("udp")
        if not isinstance(cid, str) or not isinstance(key, bytes) or len(key) != 32 or not isinstance(udp, int):
            return
        if self.call or self.is_busy():
            await self.peers.send(peer_id, {"t": CALL_REJECT, "cid": cid, "reason": "busy"})
            return
        vudp = m.get("vudp")
        self.call = Call(cid=cid, peer_id=peer_id, outgoing=False, key=key, remote_udp=udp,
                         remote_vudp=vudp if isinstance(vudp, int) and 0 < vudp < 65536 else 0)
        self.call.ring_task = asyncio.ensure_future(self._ring_timeout(self.call))
        self._emit_call()

    def _rx_accept(self, peer_id: str, m: dict) -> None:
        call = self.call
        if call and call.peer_id == peer_id and call.cid == m.get("cid") and call.outgoing and call.state == "ringing":
            udp = m.get("udp")
            if isinstance(udp, int):
                call.remote_udp = udp
                vudp = m.get("vudp")
                call.remote_vudp = vudp if isinstance(vudp, int) and 0 < vudp < 65536 else 0
                self._activate(call)

    async def _rx_reject(self, peer_id: str, m: dict) -> None:
        call = self.call
        if call and call.peer_id == peer_id and call.cid == m.get("cid"):
            reason = m.get("reason")
            await self._teardown("busy" if reason == "busy" else "rejected")

    async def _rx_end(self, peer_id: str, m: dict) -> None:
        call = self.call
        if call and call.peer_id == peer_id and call.cid == m.get("cid"):
            await self._teardown("ended_by_peer" if call.state == "active" else "cancelled")

    def _rx_mute(self, peer_id: str, m: dict) -> None:
        call = self.call
        if call and call.peer_id == peer_id and call.cid == m.get("cid"):
            call.peer_muted = bool(m.get("muted"))
            call.peer_deafened = bool(m.get("deafened"))
            self._emit_call()

    def _rx_video(self, peer_id: str, m: dict) -> None:
        call = self.call
        if call and call.peer_id == peer_id and call.cid == m.get("cid"):
            v = m.get("video")
            call.peer_video = v if v in ("camera", "screen") else None
            self._emit_call()

    async def set_video(self, kind: str | None) -> None:
        call = self.call
        if call:
            call.my_video = kind
            await self.peers.send(call.peer_id, {"t": CALL_VIDEO, "cid": call.cid, "video": kind})
            self._emit_call()

    async def _open_video(self, call: Call) -> int:
        if not self.video_open:
            return 0
        try:
            return await self.video_open(call)
        except Exception:
            log.exception("No se pudo abrir el video de la llamada")
            return 0

    def _peer_updated(self, p: PeerState) -> None:
        if self.call and self.call.peer_id == p.peer_id and not p.connected:
            asyncio.ensure_future(self._teardown("peer_lost"))

    def _peer_removed(self, peer_id: str) -> None:
        if self.call and self.call.peer_id == peer_id:
            asyncio.ensure_future(self._teardown("peer_lost"))

    async def _send_mute_state(self) -> None:
        if self.call and self.call.state == "active":
            await self.peers.send(self.call.peer_id, {
                "t": CALL_MUTE, "cid": self.call.cid, "muted": self.muted, "deafened": self.deafened,
            })
        self._emit_call()

    async def _ring_timeout(self, call: Call) -> None:
        await asyncio.sleep(RING_TIMEOUT)
        if self.call is call and call.state == "ringing":
            if call.outgoing:
                await self.peers.send(call.peer_id, {"t": CALL_END, "cid": call.cid})
            await self._teardown("no_answer" if call.outgoing else "missed")

    # ================================================================ media
    async def _open_socket(self, call: Call) -> MediaSocket:
        tag = bytes.fromhex(call.cid)[:4]
        return await MediaSocket.open(tag, call.key, call.outgoing, self._on_packet)

    def _activate(self, call: Call) -> None:
        if call.ring_task:
            call.ring_task.cancel()
        conn = self.peers.connections.get(call.peer_id)
        if not conn or not call.sock:
            asyncio.ensure_future(self._teardown("error"))
            return
        call.sock.remote = (conn.remote_host, call.remote_udp)
        call.state = "active"
        call.started_at = time.time()
        self.stop_mic_test()
        self._encoder, self._decoder = OpusEncoder(), OpusDecoder()
        self._jitter.reset()
        try:
            self._audio = self.open_audio(self._on_capture, self._pull_playback)
        except Exception as e:
            log.exception("Audio")
            self._audio = None
            self._error(f"No se pudo abrir el audio: {e}")
        self._speaking_task = asyncio.ensure_future(self._speaking_watch())
        log.info("Llamada activa con %s", call.peer_id[:8])
        self._emit_call()
        # Comunicar estado de mute inicial
        asyncio.ensure_future(self._send_mute_state())

    def process_capture(self, pcm: np.ndarray, *, respect_mute: bool = True) -> bool:
        """Nivel + puerta (VAD/PTT) + mute. Emite on_level y dice si hay que transmitir.
        Lo comparten las llamadas privadas y la voz de las salas."""
        self._check_silent_mic(pcm)
        level = rms_dbfs(pcm)
        open_ = self._gate.process(level) if self.settings.mode == "vad" else self.ptt_pressed
        tx = open_ and (not respect_mute or (not self.muted and not self.deafened))
        for cb in self.on_level:
            cb(level, tx)
        return tx

    def _check_silent_mic(self, pcm: np.ndarray) -> None:
        """Un micro real siempre tiene algo de ruido. Ceros exactos durante 2 s
        casi siempre significa que el sistema operativo bloquea el acceso."""
        if pcm.any():
            self._zero_frames = 0
            return
        self._zero_frames += 1
        if self._zero_frames == 100 and not self._warned_silent:
            self._warned_silent = True
            self._error("El micrófono solo entrega silencio. Revisa el permiso de micrófono "
                        "(macOS: Ajustes del Sistema › Privacidad y seguridad › Micrófono).")

    def _on_capture(self, pcm: np.ndarray) -> None:
        tx = self.process_capture(pcm)
        call = self.call
        if not tx or not call or call.state != "active" or not call.sock or not self._encoder:
            return
        for pkt in self._encoder.encode(pcm):
            call.sock.send(pkt)

    def _on_capture_test(self, pcm: np.ndarray) -> None:
        self.process_capture(pcm, respect_mute=False)

    def _on_packet(self, seq: int, payload: bytes) -> None:
        call = self.call
        if not call or call.state != "active" or not self._decoder:
            return
        call.last_rx = time.monotonic()
        if not call.speaking_remote:
            call.speaking_remote = True
            self._emit_speaking(call.peer_id, True)
        if self.deafened:
            return
        try:
            pcm = self._decoder.decode(payload)
        except Exception:
            return
        if pcm is not None:
            self._jitter.push(seq, pcm)

    def _pull_playback(self) -> np.ndarray:
        """Llamado desde el hilo de audio cada 20 ms."""
        call = self.call
        frames = []
        if call and not self.deafened:
            f = self._jitter.pop()
            if f is not None:
                frames.append(apply_gain(f, self.peer_volume.get(call.peer_id, 1.0)))
        return mix(frames, FRAME_SAMPLES)

    async def _speaking_watch(self) -> None:
        while True:
            await asyncio.sleep(0.1)
            call = self.call
            if call and call.speaking_remote and time.monotonic() - call.last_rx > SPEAKING_HOLD:
                call.speaking_remote = False
                self._emit_speaking(call.peer_id, False)

    async def _teardown(self, reason: str) -> None:
        call = self.call
        if not call:
            return
        self.call = None
        if call.ring_task:
            call.ring_task.cancel()
        if self._speaking_task:
            self._speaking_task.cancel()
            self._speaking_task = None
        if self._audio:
            self._audio.stop()
            self._audio = None
        if call.sock:
            call.sock.close()
        if self.video_close:
            try:
                await self.video_close()
            except Exception:
                log.exception("Cerrando video")
        self._encoder = self._decoder = None
        self._jitter.reset()
        self.ptt_pressed = False
        log.info("Llamada terminada (%s)", reason)
        self._emit_call()
        for cb in self.on_ended:
            cb(call.peer_id, reason)

    # ============================================================== eventos
    def _emit_call(self) -> None:
        for cb in self.on_call:
            cb(self.call)

    def _emit_speaking(self, peer_id: str, v: bool) -> None:
        for cb in self.on_remote_speaking:
            cb(peer_id, v)

    def _error(self, msg: str) -> None:
        for cb in self.on_error:
            cb(msg)

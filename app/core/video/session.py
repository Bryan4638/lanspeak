"""Sesión de video sobre UDP cifrado (una por llamada y una por sala).

Paquete: [tag:4][emisor:8][sesión:8][seq:4][cifrado]   (igual que la voz de sala)
Clave por emisor = H(clave_llamada_o_sala, id_emisor, "video").

Suscripción: un emisor solo envía a quien le manda SUB (cada ~1 s). Así no se
gasta ancho de banda en quien no está mirando, y la ausencia de SUB corta el
envío solo. El SUB también pide keyframes cuando se pierde algo.

Hilos:
  * captura: hilo de la fuente
  * escalado + codificación: hilo del emisor (se queda siempre con el frame más
    reciente; capturar y codificar a la vez da más fotogramas que en serie)
  * decodificación: un hilo por emisor remoto
  * red y cifrado: bucle asyncio

Pantalla compartida:
  * Quieta no se envía, pero antes se sigue codificando el mismo frame hasta que
    queda nítido: tras un cambio VP8 manda primero una versión borrosa.
  * El ritmo de captura se adapta: completo mientras hay movimiento; menos si la
    imagen no cambia, si nadie mira o si el equipo no da para más.
  * El bitrate se reparte entre quienes miran y baja si la red pierde paquetes.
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
import zlib
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import av
import numpy as np
from av.video.reformatter import VideoReformatter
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
PREVIEW_SCREEN_FPS = 5  # vista propia al compartir pantalla
PREVIEW_STILL = 1.0     # s entre vistas previas si la imagen no cambia
# --- emisor adaptativo
IDLE_FPS = 5            # nadie mirando: capturar solo para la vista previa propia
STATIC_FPS = 8          # imagen quieta (y captura costosa): lo justo para notar el cambio
STATIC_AFTER = 1.0      # s sin cambios antes de bajar el ritmo de captura
REFINE_SECONDS = 3.0    # como mucho, cuánto se sigue afinando una imagen quieta
REFINE_Q = 10           # afinada cuando el cuantizador baja de aquí (más ya no se nota)...
REFINE_DONE = 0.15      # ...o, si no se sabe, cuando un frame ocupa menos que esta parte del presupuesto
REFINE_SMALL = 3        # tantas veces seguidas
# CPU (en núcleos) que pueden gastar capturar + codificar: una cuarta parte del equipo. Si no
# alcanza para los fotogramas del perfil, se envían menos
DUTY = min(1.5, max(0.5, 0.25 * (os.cpu_count() or 2)))  # 2 hilos: 0,5 · 4: 1 · 6 o más: 1,5
RES_STEPS = (1.0, 0.75, 0.5)  # si ni bajando fotogramas alcanza, se reduce la resolución
RES_FLOOR = 0.4         # se reduce si no se llega a esta parte de los fotogramas pedidos...
RES_DOWN_AFTER = 3.0    # ...durante estos segundos...
RES_GAIN = 1.25         # ...y con menos resolución se ganaría al menos esto en fotogramas
RES_MIN_HEIGHT = 540    # nunca por debajo de esto: ya no se lee nada
RES_UP_AFTER = 20.0     # s seguidos en los que la resolución anterior daría...
RES_BACK = 0.8          # ...al menos esta parte de los fotogramas pedidos, antes de volver a subir
RES_GAP = 0.5           # s sin codificar que cortan la racha (pantalla quieta)
RATE_STEP = 0.15        # el codificador se rehace si el bitrate cambia más que esto
RATE_EVERY = 3.0        # s entre revisiones del bitrate
RATE_MIN = 0.3
RATE_DOWN, RATE_UP = 0.6, 1.3
RATE_UP_AFTER = 2       # revisiones buenas seguidas antes de subir
LOSS_HIGH, LOSS_LOW = 0.08, 0.02  # reenvíos / enviados: bajar por encima, recuperar por debajo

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


def frame_digest(frame: av.VideoFrame) -> tuple:
    """Huella de la imagen para saber si cambió: dos sumas rápidas por plano (un hash
    criptográfico costaba 3 ms por frame a 1080p). Solo los píxeles: si el ancho no es
    múltiplo de 32, cada fila lleva al final relleno con basura."""
    out = [frame.width, frame.height]
    for plane in frame.planes:
        data = memoryview(plane)
        row = plane.width * max(1, plane.line_size // max(1, plane.width))  # bytes útiles por fila
        if row != plane.line_size:
            rows = np.frombuffer(data, np.uint8).reshape(-1, plane.line_size)
            data = rows[:plane.height, :row].tobytes()
        out += [zlib.crc32(data), zlib.adler32(data)]
    return tuple(out)


def viewers_scale(n: int) -> float:
    """Cada espectador recibe su copia: con muchos, menos bitrate para cada uno."""
    return 1.0 if n <= 2 else 0.7 if n <= 4 else 0.5


class LossControl:
    """Bitrate según la red: baja en cuanto se piden muchos reenvíos (wifi saturada) y
    sube despacio cuando lleva un rato yendo bien. Cada cambio obliga a rehacer el
    codificador (un keyframe), así que se dan pocos pasos y grandes."""

    def __init__(self) -> None:
        self.scale = 1.0
        self._good = 0
        self._mark: tuple[float, int, int] | None = None  # (cuándo, enviados, reenviados)

    def review(self, now: float, sent: int, resent: int) -> float:
        """`sent` y `resent`: contadores acumulados de paquetes enviados y reenviados."""
        if self._mark is None:
            self._mark = (now, sent, resent)
            return self.scale
        t, s0, r0 = self._mark
        if now - t < RATE_EVERY:
            return self.scale
        self._mark = (now, sent, resent)
        sent, resent = sent - s0, resent - r0
        if sent < 50:
            return self.scale  # casi no se envió nada (pantalla quieta): no se sabe
        ratio = resent / sent
        if ratio > LOSS_HIGH:
            self.scale, self._good = max(RATE_MIN, self.scale * RATE_DOWN), 0
        elif ratio < LOSS_LOW:
            self._good += 1
            if self._good >= RATE_UP_AFTER and self.scale < 1.0:
                self.scale, self._good = min(1.0, self.scale * RATE_UP), 0
        else:
            self._good = 0
        return self.scale


class _Sender:
    """Escala, codifica y fragmenta. Con `start()` trabaja en su propio hilo y la
    fuente solo le deja el frame más reciente; sin él, procesa en la misma llamada."""

    def __init__(self, profile: Profile, mirror: bool, out: Callable[[list[bytes]], None],
                 preview: Callable[[np.ndarray, bool], None], wanted: Callable[[], bool],
                 source: VideoSource | None = None) -> None:
        self.profile = profile
        self.mirror = mirror
        self.out, self.preview, self.wanted = out, preview, wanted
        self.source = source
        self.key_req = threading.Event()
        self.enc: VideoEncoder | None = None
        self.fid = 0
        self.frames = 0
        self.skipped = 0
        self.refined = 0
        self.rate_scale = 1.0   # lo fija la sesión (espectadores, pérdidas)
        self.res_scale = 1.0    # lo baja el propio emisor si el equipo no da para más
        self.size = (0, 0)
        self._last_hash: tuple | None = None
        self._scaled: av.VideoFrame | None = None  # último frame ya convertido (para afinar sin convertir de nuevo)
        self._scaler = VideoReformatter()
        self._last_sent = 0.0
        self._last_change = 0.0
        self._last_preview = 0.0
        self._refine_until = 0.0  # hasta cuándo se sigue afinando la imagen quieta
        self._small = 0
        self._work = 0.0        # media del tiempo de escalar + codificar
        self._slow_since: float | None = None
        self._spare_since: float | None = None
        self._last_encoded = 0.0
        # La vista previa de tu pantalla es una miniatura de lo que ya estás viendo
        self.preview_fps = PREVIEW_SCREEN_FPS if profile.screen else min(PREVIEW_FPS, profile.fps)
        self.duty = DUTY
        self._cv = threading.Condition()
        self._slot: av.VideoFrame | None = None
        self._thread: threading.Thread | None = None
        self._stopping = False

    # ------------------------------------------------------------- hilo
    def start(self) -> None:
        self._stopping = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="lanspeak-venc")
        self._thread.start()

    def stop(self) -> None:
        with self._cv:
            self._stopping = True
            self._slot = None
            self._cv.notify()
        t, self._thread = self._thread, None
        if t and t is not threading.current_thread():
            t.join(timeout=2)

    def __call__(self, frame: av.VideoFrame) -> None:
        if self._thread is None:
            self._process(frame)
            return
        with self._cv:  # solo interesa el más reciente: si el anterior no se llegó a usar, se pierde
            self._slot = frame
            self._cv.notify()

    def _run(self) -> None:
        while True:
            with self._cv:
                while self._slot is None and not self._stopping:
                    self._cv.wait(0.5)
                if self._stopping:
                    return
                frame, self._slot = self._slot, None
            try:
                self._process(frame)
            except Exception:
                log.exception("Error codificando video")

    # ------------------------------------------------------------ frame
    def _convert(self, frame: av.VideoFrame, w: int, h: int, fmt: str) -> av.VideoFrame:
        # Un solo hilo: repartido entre varios, swscale gasta de 2 a 8 veces más CPU para
        # ganar un milisegundo, y este hilo ya es solo para esto.
        return self._scaler.reformat(frame, w, h, fmt, threads=1)

    def _process(self, frame: av.VideoFrame) -> None:
        t0, c0 = time.perf_counter(), time.process_time()
        now = time.monotonic()
        w, h = fit_size(frame.width, frame.height, self.profile, self.res_scale)
        # ¿Cambió la imagen? Se mira en el frame tal como llega, antes de convertir nada:
        # con la pantalla quieta, cada captura cuesta solo esta comprobación.
        digest = frame_digest(frame)
        changed = digest != self._last_hash
        self._last_hash = digest
        show = now - self._last_preview >= (0.9 / self.preview_fps if changed else PREVIEW_STILL)
        pw = min(PREVIEW_WIDTH, w)
        ph = max(2, int(h * pw / w) // 2 * 2)
        if not self.wanted():
            # Nadie mirando: solo la vista propia, directa desde la captura (sin el escalado grande)
            if show:
                self._last_preview = now
                self.preview(self._convert(frame, pw, ph, "rgba").to_ndarray(), self.mirror)
            self._scaled = None
            self._pace(now, watched=False)
            return
        force = self.key_req.is_set()
        if changed:
            self._last_change = now
            self._small = 0
            self._refine_until = now + REFINE_SECONDS if self.profile.screen else 0.0
        elif not force and self.enc and now >= self._refine_until and now - self._last_sent < KEEPALIVE:
            self.skipped += 1  # quieta y ya nítida: no enviar el mismo frame una y otra vez
            self._pace(now)
            return
        # Escalar una sola vez: lo usan el codificador y la vista propia. Si la imagen no
        # cambió (se está afinando), vale la conversión anterior.
        scaled = self._scaled
        if changed or scaled is None or (scaled.width, scaled.height) != (w, h):
            scaled = self._scaled = self._convert(frame, w, h, "yuv420p")
        if show:
            self._last_preview = now
            self.preview(self._convert(scaled, pw, ph, "rgba").to_ndarray(), self.mirror)
        bitrate = int(self.profile.bitrate * self.rate_scale * self.res_scale ** 1.5)
        if (not self.enc or (self.enc.width, self.enc.height) != (w, h)
                or abs(bitrate - self.enc.bitrate) > RATE_STEP * self.enc.bitrate):
            self.enc = VideoEncoder(w, h, self.profile, bitrate, tight=self.rate_scale < 0.75)
            self.size = (w, h)
            force = True
        self.key_req.clear()
        self._last_sent = now
        size = 0
        for data in self.enc.encode(scaled, keyframe=force):
            size += len(data)
            self.fid += 1
            self.frames += 1
            self.out(fragment(self.fid, data, is_keyframe(data)))
        if not changed and now < self._refine_until:
            # Misma imagen otra vez: VP8 la va afinando. Parar cuando ya no hay qué mejorar.
            self.refined += 1
            q = self.enc.last_q
            if q is not None:
                done = q <= REFINE_Q
            else:
                budget = self.enc.bitrate / 8 / max(1, self.profile.fps)
                self._small = self._small + 1 if size < REFINE_DONE * budget else 0
                done = self._small >= REFINE_SMALL
            if done:
                self._refine_until = 0.0
        # Coste del frame: CPU de todo el proceso mientras se codificaba (libvpx reparte el
        # trabajo en varios hilos), o el tiempo real si fue mayor
        work = max(time.perf_counter() - t0, time.process_time() - c0)
        self._work = work if not self._work else self._work * 0.85 + work * 0.15
        self._pace(now, encoded=True)

    # ------------------------------------------------------------ ritmo
    def _pace(self, now: float, watched: bool = True, encoded: bool = False) -> None:
        """Decide a cuántos fotogramas debe capturar la fuente (y si hay que cambiar de
        resolución) según quién mira, si la imagen se mueve y lo que tarda el equipo."""
        target = float(self.profile.fps)
        fps = target
        if not watched:
            fps = min(fps, IDLE_FPS)
            self._slow_since = self._spare_since = None
        else:
            if self._work > 0:
                grab = self.source.grab_cost if self.source is not None else 0.0
                can = self.duty / (self._work + grab)  # fotogramas por segundo que caben en el presupuesto de CPU
                fps = min(fps, max(1.0, can))
                if encoded:
                    # La resolución solo se toca con carga seguida: con la pantalla quieta (un
                    # frame por segundo) no hay nada que medir, y cambiarla emborrona la imagen.
                    if now - self._last_encoded > RES_GAP:
                        self._slow_since = self._spare_since = None
                    self._last_encoded = now
                    self._adapt_resolution(now, can, target, grab)
            costly = self.source is not None and not self.source.cheap_capture
            if costly and now >= self._refine_until and now - self._last_change > STATIC_AFTER:
                fps = min(fps, STATIC_FPS)
        if self.source is not None:
            self.source.fps = fps

    def _adapt_resolution(self, now: float, can: float, target: float, grab: float = 0.0) -> None:
        i = RES_STEPS.index(self.res_scale) if self.res_scale in RES_STEPS else 0
        slow = (can < RES_FLOOR * target and i + 1 < len(RES_STEPS)
                and self.profile.max_height * RES_STEPS[i + 1] >= RES_MIN_HEIGHT)
        if slow:  # ¿ayudaría? Si lo que pesa es capturar, con menos píxeles se gana poco
            ratio = (RES_STEPS[i + 1] / RES_STEPS[i]) ** 2
            slow = self.duty / (self._work * ratio + grab) >= RES_GAIN * can
        if slow:
            self._spare_since = None
            if self._slow_since is None:
                self._slow_since = now
            elif now - self._slow_since > RES_DOWN_AFTER:
                self._set_res(RES_STEPS[i + 1], now)
            return
        self._slow_since = None
        if i > 0:
            # ¿cabría el escalón anterior? Codificar cuesta según los píxeles; capturar, lo mismo.
            ratio = (RES_STEPS[i - 1] / RES_STEPS[i]) ** 2
            if self.duty / (self._work * ratio + grab) > RES_BACK * target:
                if self._spare_since is None:
                    self._spare_since = now
                elif now - self._spare_since > RES_UP_AFTER:
                    self._set_res(RES_STEPS[i - 1], now)
                return
        self._spare_since = None

    def _set_res(self, scale: float, now: float) -> None:
        log.info("Video: resolución al %d %% (codificar tarda %.0f ms por frame)", scale * 100, self._work * 1000)
        self._work *= (scale / self.res_scale) ** 2  # estimación hasta medir de nuevo
        self.res_scale = scale
        self._slow_since = self._spare_since = None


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
        self._loss = LossControl()
        # peer_id -> (ancho, alto, recortar) en píxeles reales de la vista que lo pinta: los
        # frames se entregan ya reducidos a ese tamaño, en el hilo del decodificador
        self.view_boxes: dict[str, tuple[int, int, bool]] = {}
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

        self._sender = _Sender(profile, source.mirror, out, preview, lambda: bool(self._subs), source)
        self._sender.fid = self._next_fid
        self._sender.rate_scale = viewers_scale(len(self._subs)) * self._loss.scale
        self._source = source
        self._sender.start()
        source.start(self._sender)

    def stop_source(self) -> None:
        if self._source:
            self._source.stop()
        if self._sender:
            self._sender.stop()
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
        fut = self._loop.run_in_executor(r.pool, _safe_decode, dec, data, convert, self.view_boxes.get(r.peer_id))
        fut.add_done_callback(lambda f, r=r, dec=dec: self._decoded(r, dec, f))

    def redraw(self, peer_id: str) -> None:
        """Cambió el tamaño de la vista de `peer_id` (`view_boxes`): volver a entregar su
        último frame al tamaño nuevo, sin esperar a que la pantalla cambie."""
        box = self.view_boxes.get(peer_id)
        for r in self._remotes.values():
            if r.peer_id == peer_id and r.active and self._loop:
                fut = self._loop.run_in_executor(r.pool, _safe_render, r.decoder, box)
                fut.add_done_callback(lambda f, r=r, dec=r.decoder: self._rendered(r, dec, f))

    def _rendered(self, r: _Remote, dec: VideoDecoder, fut: asyncio.Future) -> None:
        if fut.cancelled() or dec is not r.decoder or not r.active:
            return
        img = fut.result()
        if img is not None:
            self.on_frame(r.peer_id, img, False)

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

    def _review_rate(self, now: float) -> None:
        """Bitrate del emisor: se reparte entre quienes miran y sigue a la red."""
        n = max(1, len(self._subs))
        scale = self._loss.review(now, self.tx_packets * n, self.resent)
        if self._sender:
            self._sender.rate_scale = viewers_scale(len(self._subs)) * scale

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
            self._review_rate(now)
            changed = False
            for r in self._remotes.values():
                if r.active and now - r.last_frame > STREAM_TIMEOUT:
                    r.active = False
                    changed = True
            if changed:
                self.on_streams()


def _safe_decode(dec: VideoDecoder, data: bytes, convert: bool, box=None) -> tuple[bool, np.ndarray | None]:
    try:
        return True, dec.decode(data, convert, box)
    except Exception:
        return False, None


def _safe_render(dec: VideoDecoder, box) -> np.ndarray | None:
    try:
        return dec.render(box)
    except Exception:
        return None

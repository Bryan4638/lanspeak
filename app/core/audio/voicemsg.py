"""Mensajes de voz: grabar, codificar en Opus (.ogg), analizar y reproducir.

- Grabación a 48 kHz mono con el mismo procesado que las llamadas (supresión
  de ruido) y un límite de MAX_SECONDS.
- Codificación con PyAV (libopus ya va en sus wheels), unos 4 KB por segundo.
- Reproducción con sounddevice; la velocidad (1×, 1,5×, 2×) usa el filtro
  `atempo` de FFmpeg, que no cambia el tono de la voz.
"""

from __future__ import annotations

import locale
import logging
import threading
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import av
import numpy as np

from app.core.audio import FRAME_SAMPLES, SAMPLE_RATE

log = logging.getLogger(__name__)

MAX_SECONDS = 300     # 5 minutos
MIN_SECONDS = 0.5     # más corto que esto se descarta (pulsación sin querer)
BITRATE = 32_000
WAVE_BARS = 48
MAX_INFO_BYTES = 8 * 1024 * 1024   # 5 minutos de voz son ~1,2 MB: más que esto no es un mensaje de voz


# ------------------------------------------------------------------ grabar
class Recorder:
    """Graba del micrófono hasta stop(). `level` (0..1) sirve para el medidor."""

    def __init__(self, device: int | None = None, processor=None) -> None:
        self.device = device
        self.processor = processor   # AudioProcessor (supresión de ruido) o None
        self.level = 0.0
        self.started = 0.0
        self._frames: list[np.ndarray] = []
        self._buf = np.zeros(0, dtype=np.int16)
        self._stream = None
        self._lock = threading.Lock()
        self.on_limit: Callable[[], None] | None = None  # se llegó a MAX_SECONDS

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started if self.started else 0.0

    def start(self) -> None:
        import sounddevice as sd
        self._frames, self._buf, self.level = [], np.zeros(0, dtype=np.int16), 0.0
        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                      blocksize=FRAME_SAMPLES, device=self.device, callback=self._cb)
        self._stream.start()
        self.started = time.monotonic()

    def _cb(self, indata, frames, t, status) -> None:
        pcm = indata[:, 0].copy()
        with self._lock:
            self._buf = np.concatenate([self._buf, pcm])
            while len(self._buf) >= FRAME_SAMPLES:
                frame, self._buf = self._buf[:FRAME_SAMPLES], self._buf[FRAME_SAMPLES:]
                if self.processor is not None:
                    try:
                        frame = self.processor.capture(frame)
                    except Exception:
                        self.processor = None
                self._frames.append(frame)
        rms = float(np.sqrt(np.mean((pcm.astype(np.float32) / 32768) ** 2))) if len(pcm) else 0.0
        self.level = min(1.0, rms * 6)
        if self.elapsed >= MAX_SECONDS and self.on_limit:
            cb, self.on_limit = self.on_limit, None
            cb()

    def stop(self) -> np.ndarray:
        """Para y devuelve el audio grabado (int16 mono 48 kHz)."""
        if self._stream is not None:
            try:
                self._stream.stop(); self._stream.close()
            except Exception:
                pass
            self._stream = None
        self.started = 0.0
        with self._lock:
            pcm = np.concatenate(self._frames) if self._frames else np.zeros(0, dtype=np.int16)
            self._frames = []
        return pcm[: MAX_SECONDS * SAMPLE_RATE]


# --------------------------------------------------------------- codificar
def encode_ogg(pcm: np.ndarray, path: Path) -> float:
    """int16 mono 48 kHz → Opus en .ogg. Devuelve la duración en segundos."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(path), "w", format="ogg") as out:
        st = out.add_stream("libopus", rate=SAMPLE_RATE)
        st.codec_context.layout = "mono"
        st.codec_context.bit_rate = BITRATE
        st.codec_context.options = {"application": "voip"}
        pts = 0
        for i in range(0, len(pcm), FRAME_SAMPLES):
            chunk = pcm[i:i + FRAME_SAMPLES]
            if len(chunk) < FRAME_SAMPLES:
                chunk = np.pad(chunk, (0, FRAME_SAMPLES - len(chunk)))
            f = av.AudioFrame.from_ndarray(chunk.reshape(1, -1).astype(np.int16), format="s16", layout="mono")
            f.sample_rate, f.pts = SAMPLE_RATE, pts
            pts += FRAME_SAMPLES
            for pkt in st.encode(f):
                out.mux(pkt)
        for pkt in st.encode(None):
            out.mux(pkt)
    return len(pcm) / SAMPLE_RATE


def decode(path: str | Path, speed: float = 1.0) -> np.ndarray:
    """Archivo de audio → float32 mono 48 kHz (con `atempo` si speed != 1)."""
    chunks: list[np.ndarray] = []
    with av.open(str(path)) as c:
        stream = c.streams.audio[0]
        resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
        graph = None
        if abs(speed - 1.0) > 1e-3:
            graph = av.filter.Graph()
            src = graph.add_abuffer(template=stream)
            # FFmpeg lee "1.500" según el idioma de C: con coma decimal lo rechaza
            if locale.localeconv()["decimal_point"] != ".":
                locale.setlocale(locale.LC_NUMERIC, "C")
            tempo = graph.add("atempo", f"{speed:.3f}")
            sink = graph.add("abuffersink")
            src.link_to(tempo); tempo.link_to(sink)
            graph.configure()

        def take(frame) -> None:
            for r in resampler.resample(frame):
                chunks.append(r.to_ndarray().reshape(-1))

        for frame in c.decode(stream):
            if graph is None:
                take(frame)
                continue
            graph.push(frame)
            while True:
                try:
                    take(graph.pull())
                except (av.error.BlockingIOError, av.error.EOFError):
                    break
        if graph is not None:
            try:
                graph.push(None)
                while True:
                    take(graph.pull())
            except (av.error.BlockingIOError, av.error.EOFError, ValueError):
                pass
        for r in resampler.resample(None):
            chunks.append(r.to_ndarray().reshape(-1))
    return np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, dtype=np.float32)


def waveform(pcm: np.ndarray, bars: int = WAVE_BARS) -> list[float]:
    """Picos normalizados (0..1) para dibujar la onda."""
    if len(pcm) == 0:
        return [0.0] * bars
    x = np.abs(pcm.astype(np.float32))
    if x.max() > 1.5:
        x /= 32768
    parts = np.array_split(x, bars)
    peaks = np.array([float(np.sqrt(np.mean(p ** 2))) if len(p) else 0.0 for p in parts])
    top = peaks.max() or 1.0
    return [round(max(0.06, float(v / top)), 3) for v in peaks]


@lru_cache(maxsize=256)
def _info(path: str, mtime: float) -> tuple[float, tuple[float, ...]]:
    pcm = decode(path)
    return len(pcm) / SAMPLE_RATE, tuple(waveform(pcm))


def info(path: str | Path) -> dict:
    """{duration, wave} de un mensaje de voz (en caché mientras no cambie).

    Decodifica el archivo entero, así que tarda: no llamar desde el hilo de la interfaz
    salvo que ya esté en caché. Solo para mensajes de voz: un archivo mayor que
    MAX_INFO_BYTES (una película compartida en el chat, por ejemplo) no se lee."""
    p = Path(path)
    try:
        st = p.stat()
        if st.st_size > MAX_INFO_BYTES:
            return {"duration": 0.0, "wave": []}
        dur, wave = _info(str(p), st.st_mtime)
        return {"duration": dur, "wave": list(wave)}
    except Exception as e:
        log.info("No se pudo leer el audio %s: %s", p.name, e)
        return {"duration": 0.0, "wave": []}


# -------------------------------------------------------------- reproducir
class Player:
    """Un solo mensaje sonando a la vez. pos/duración en segundos de audio original."""

    def __init__(self) -> None:
        self.device: int | None = None
        self.volume = 1.0
        self.current = ""          # ruta del que suena (o pausado)
        self.playing = False
        self.speed = 1.0
        self.duration = 0.0
        self._pos = 0.0            # segundos (audio original)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.on_finished: Callable[[], None] | None = None

    @property
    def position(self) -> float:
        return self._pos

    def play(self, path: str, speed: float = 1.0, start: float | None = None) -> None:
        self.stop_thread()
        if path != self.current:
            self._pos = 0.0
        if start is not None:
            self._pos = max(0.0, start)
        self.current, self.speed = path, speed
        pcm = decode(path, speed)
        self.duration = info(path)["duration"] or len(pcm) / SAMPLE_RATE * speed
        if self._pos >= self.duration - 0.05:
            self._pos = 0.0
        self.playing = True
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(pcm, self._stop), name="lanspeak-voicemsg", daemon=True)
        self._thread.start()

    def _run(self, pcm: np.ndarray, stop: threading.Event) -> None:
        speed = self.speed
        i = int(self._pos / speed * SAMPLE_RATE)
        chunk = 1024
        try:
            import sounddevice as sd
            with sd.OutputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=self.device) as s:
                while i < len(pcm) and not stop.is_set():
                    s.write((pcm[i:i + chunk] * self.volume).reshape(-1, 1))
                    i += chunk
                    self._pos = min(self.duration, i / SAMPLE_RATE * speed)
        except Exception as e:
            log.info("No se pudo reproducir el mensaje de voz: %s", e)
        if not stop.is_set():  # terminó solo
            self.playing = False
            self._pos = 0.0
            if self.on_finished:
                self.on_finished()

    def pause(self) -> None:
        self.stop_thread()
        self.playing = False

    def stop_thread(self) -> None:
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
        self._thread = None

    def close(self) -> None:
        self.pause()

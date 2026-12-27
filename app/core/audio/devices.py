"""Entrada/salida de audio con sounddevice (PortAudio).

Los callbacks de PortAudio corren en un hilo de tiempo real: aquí solo se
copian datos. La captura se pasa al bucle asyncio y la reproducción saca
frames ya decodificados de un callable (el mezclador).

Abrir y cerrar el micro y los altavoces puede tardar segundos (unos cascos
Bluetooth que cambian de modo, un controlador lento, el permiso de micrófono),
así que se hace en un hilo aparte: la interfaz no se queda bloqueada al entrar
en una sala o contestar una llamada.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from app.core.audio import CHANNELS, FRAME_SAMPLES, SAMPLE_RATE

log = logging.getLogger(__name__)

try:
    import sounddevice as sd
except (ImportError, OSError) as e:  # Linux sin libportaudio2
    sd = None
    _IMPORT_ERROR = str(e)
else:
    _IMPORT_ERROR = ""


def available() -> tuple[bool, str]:
    return (sd is not None, _IMPORT_ERROR)


def list_devices() -> tuple[list[dict], list[dict]]:
    """(entradas, salidas) como [{index, name, default}]."""
    if sd is None:
        return [], []
    try:
        devs = sd.query_devices()
        din, dout = sd.default.device
    except Exception:
        log.exception("No se pudieron listar dispositivos")
        return [], []
    ins, outs = [], []
    for i, d in enumerate(devs):
        if d["max_input_channels"] > 0:
            ins.append({"index": i, "name": d["name"], "default": i == din})
        if d["max_output_channels"] > 0:
            outs.append({"index": i, "name": d["name"], "default": i == dout})
    return ins, outs


def _worker_init() -> None:
    if sys.platform == "win32":
        try:  # WASAPI y DirectSound necesitan COM iniciado en el hilo que abre el dispositivo
            ctypes.windll.ole32.CoInitializeEx(None, 0)
        except Exception:
            pass


# Un solo hilo para abrir y cerrar dispositivos: en orden (cerrar el de la sala anterior
# antes de abrir el de la nueva) y nunca dos llamadas a PortAudio a la vez.
_worker = ThreadPoolExecutor(1, thread_name_prefix="lanspeak-audio", initializer=_worker_init)


def _close_streams(streams: list) -> None:
    for s in streams:
        try:
            s.stop()
            s.close()
        except Exception:
            pass


class AudioIO:
    """Captura y reproducción a 48 kHz mono, bloques de 20 ms.

    `start()` vuelve enseguida: los dispositivos se abren en segundo plano y entonces
    se llama a `on_ready()`; si no se pueden abrir, a `on_error(mensaje)`. Las dos
    en el hilo del bucle. `stop()` tampoco espera."""

    def __init__(self, on_capture: Callable[[np.ndarray], None] | None,
                 pull_playback: Callable[[], np.ndarray] | None,
                 input_device: int | None = None, output_device: int | None = None) -> None:
        self._on_capture = on_capture
        self._pull = pull_playback
        self._in_dev = input_device
        self._out_dev = output_device
        self._loop = asyncio.get_running_loop()
        self._streams: list = []
        self._stopped = False
        self.on_ready: Callable[[], None] | None = None
        self.on_error: Callable[[str], None] | None = None

    def start(self) -> None:
        if sd is None:
            raise RuntimeError(f"Audio no disponible: {_IMPORT_ERROR}")
        self._stopped = False
        _worker.submit(self._open_in_worker)

    def _open(self) -> list:
        """Abre los dispositivos (bloquea lo que tarde el sistema)."""
        streams: list = []
        try:
            if self._on_capture:
                s = sd.InputStream(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16",
                                   blocksize=FRAME_SAMPLES, device=self._in_dev,
                                   latency="low", callback=self._in_cb)
                streams.append(s)
                s.start()
            if self._pull:
                s = sd.OutputStream(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16",
                                    blocksize=FRAME_SAMPLES, device=self._out_dev,
                                    latency="low", callback=self._out_cb)
                streams.append(s)
                s.start()
        except BaseException:
            _close_streams(streams)
            raise
        return streams

    def _open_in_worker(self) -> None:
        if self._stopped:
            return  # se canceló antes de llegar a abrir (entrar y salir enseguida)
        try:
            self._streams = self._open()
        except Exception as e:
            log.warning("No se pudo abrir el audio en segundo plano: %s", e)
            self._call_loop(self._retry_in_loop, str(e))
            return
        if self._stopped:  # paró mientras se abría: el cierre ya está en cola detrás
            return
        self._call_loop(self._ready)

    def _retry_in_loop(self, first_error: str) -> None:
        """Si desde el hilo aparte no se pudo (hay controladores que solo se dejan abrir
        desde el hilo principal), un intento aquí antes de darlo por perdido."""
        if self._stopped:
            return
        try:
            self._streams = self._open()
        except Exception as e:
            log.warning("Tampoco desde el hilo principal: %s", e)
            if self.on_error:
                self.on_error(str(e) or first_error)
            return
        self._ready()

    def _ready(self) -> None:
        if not self._stopped and self.on_ready:
            self.on_ready()

    def _call_loop(self, fn, *args) -> None:
        try:
            self._loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:
            pass  # el bucle ya cerró

    @property
    def latency_ms(self) -> float:
        """Latencia de entrada + salida (para alinear la cancelación de eco)."""
        total = 0.0
        for s in self._streams:
            try:
                total += float(s.latency) * 1000
            except Exception:
                pass
        return total

    def stop(self) -> None:
        self._stopped = True
        _worker.submit(self._close_in_worker)

    def _close_in_worker(self) -> None:
        streams, self._streams = self._streams, []
        _close_streams(streams)

    def _in_cb(self, indata, frames, time_info, status) -> None:
        pcm = indata[:, 0].copy()
        try:
            self._loop.call_soon_threadsafe(self._on_capture, pcm)
        except RuntimeError:
            pass  # el bucle ya cerró

    def _out_cb(self, outdata, frames, time_info, status) -> None:
        try:
            pcm = self._pull()
        except Exception:
            pcm = None
        if pcm is None or pcm.size != frames:
            outdata.fill(0)
        else:
            outdata[:, 0] = pcm

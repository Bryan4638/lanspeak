"""Entrada/salida de audio con sounddevice (PortAudio).

Los callbacks de PortAudio corren en un hilo de tiempo real: aquí solo se
copian datos. La captura se pasa al bucle asyncio y la reproducción saca
frames ya decodificados de un callable (el mezclador).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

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


class AudioIO:
    """Captura y reproducción a 48 kHz mono, bloques de 20 ms."""

    def __init__(self, on_capture: Callable[[np.ndarray], None] | None,
                 pull_playback: Callable[[], np.ndarray] | None,
                 input_device: int | None = None, output_device: int | None = None) -> None:
        self._on_capture = on_capture
        self._pull = pull_playback
        self._in_dev = input_device
        self._out_dev = output_device
        self._loop = asyncio.get_running_loop()
        self._streams: list = []

    def start(self) -> None:
        if sd is None:
            raise RuntimeError(f"Audio no disponible: {_IMPORT_ERROR}")
        if self._on_capture:
            s = sd.InputStream(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16",
                               blocksize=FRAME_SAMPLES, device=self._in_dev,
                               latency="low", callback=self._in_cb)
            s.start()
            self._streams.append(s)
        if self._pull:
            s = sd.OutputStream(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16",
                                blocksize=FRAME_SAMPLES, device=self._out_dev,
                                latency="low", callback=self._out_cb)
            s.start()
            self._streams.append(s)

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
        for s in self._streams:
            try:
                s.stop()
                s.close()
            except Exception:
                pass
        self._streams.clear()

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

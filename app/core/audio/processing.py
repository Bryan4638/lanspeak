"""Procesado de voz con el módulo de audio de WebRTC (vía livekit, en local).

  * supresión de ruido (ventiladores, teclado, ambiente)
  * cancelación de eco (AEC3): usar altavoces sin que los demás se oigan a sí mismos
  * filtro paso alto (zumbidos graves) y control automático de ganancia opcional

WebRTC procesa bloques de 10 ms: cada frame de 20 ms se parte en dos.
La captura y la referencia de altavoz (lo que suena) se procesan en hilos
distintos; un cerrojo protege el cambio de configuración.
"""

from __future__ import annotations

import logging
import threading

import numpy as np

from app.core.audio import FRAME_SAMPLES, SAMPLE_RATE

log = logging.getLogger(__name__)

try:
    from livekit import rtc as _rtc
    _ERR = ""
except Exception as e:  # pragma: no cover - depende de la plataforma
    _rtc = None
    _ERR = str(e)

HALF = FRAME_SAMPLES // 2  # 10 ms


def available() -> tuple[bool, str]:
    return (_rtc is not None, _ERR)


class AudioProcessor:
    def __init__(self, noise: bool = True, echo: bool = True, agc: bool = False) -> None:
        self.noise, self.echo, self.agc = noise, echo, agc
        self._lock = threading.Lock()
        self._apm = None
        self.delay_ms = 60
        self.reconfigure(noise, echo, agc)

    @property
    def enabled(self) -> bool:
        return self._apm is not None

    def reconfigure(self, noise: bool, echo: bool, agc: bool) -> None:
        self.noise, self.echo, self.agc = noise, echo, agc
        apm = None
        if _rtc is not None and (noise or echo or agc):
            try:
                apm = _rtc.AudioProcessingModule(echo_cancellation=echo, noise_suppression=noise,
                                                 high_pass_filter=True, auto_gain_control=agc)
                apm.set_stream_delay_ms(self.delay_ms)
            except Exception:
                log.exception("No se pudo crear el procesador de audio")
                apm = None
        with self._lock:
            self._apm = apm

    def set_delay(self, ms: float) -> None:
        """Retardo altavoz→micro estimado (AEC3 lo afina solo)."""
        self.delay_ms = int(max(0, min(500, ms)))
        with self._lock:
            if self._apm:
                self._apm.set_stream_delay_ms(self.delay_ms)

    def _run(self, pcm: np.ndarray, reverse: bool) -> np.ndarray:
        with self._lock:
            apm = self._apm
            if apm is None or pcm.size != FRAME_SAMPLES:
                return pcm
            out = np.empty(FRAME_SAMPLES, np.int16)
            for i in (0, HALF):
                f = _rtc.AudioFrame(pcm[i:i + HALF].tobytes(), SAMPLE_RATE, 1, HALF)
                if reverse:
                    apm.process_reverse_stream(f)
                else:
                    apm.process_stream(f)
                    out[i:i + HALF] = np.frombuffer(f.data, np.int16)
            return pcm if reverse else out

    def capture(self, pcm: np.ndarray) -> np.ndarray:
        """Micro → micro limpio."""
        try:
            return self._run(pcm, False)
        except Exception:
            log.exception("Procesado de captura")
            return pcm

    def render(self, pcm: np.ndarray) -> None:
        """Lo que va a sonar por los altavoces (referencia para quitar el eco)."""
        if not self.echo:
            return
        try:
            self._run(pcm, True)
        except Exception:
            log.exception("Procesado de referencia")

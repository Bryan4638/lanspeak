"""Sonidos de aviso sintetizados (sin archivos): el «toque».

Se reproducen en un hilo aparte con su propio stream, así suenan aunque haya
una llamada en curso y nunca bloquean la interfaz.
"""

from __future__ import annotations

import logging
import threading
from functools import lru_cache

import numpy as np

from app.core.audio import SAMPLE_RATE

log = logging.getLogger(__name__)


def _bell(freq: float, dur: float, sr: int = SAMPLE_RATE) -> np.ndarray:
    t = np.arange(int(dur * sr)) / sr
    # Campana: fundamental + parciales inarmónicos que decaen más rápido
    tone = (np.sin(2 * np.pi * freq * t)
            + 0.45 * np.sin(2 * np.pi * freq * 2.76 * t) * np.exp(-t * 9)
            + 0.25 * np.sin(2 * np.pi * freq * 5.40 * t) * np.exp(-t * 14))
    env = np.exp(-t * 5.5) * np.minimum(1.0, t / 0.004)  # ataque de 4 ms sin chasquido
    return tone * env


@lru_cache(maxsize=None)
def poke_sound() -> np.ndarray:
    """Dos golpes de campana ascendentes (≈0,9 s), float32 mono."""
    sr = SAMPLE_RATE
    out = np.zeros(int(0.95 * sr))
    for start, freq in ((0.0, 880.0), (0.16, 1318.5)):
        b = _bell(freq, 0.75)
        i = int(start * sr)
        out[i:i + b.size] += b[: out.size - i]
    out *= 0.32 / np.max(np.abs(out))
    return out.astype(np.float32)


def play(samples: np.ndarray, device: int | None = None) -> None:
    def run() -> None:
        try:
            import sounddevice as sd
            with sd.OutputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=device) as s:
                s.write(samples.reshape(-1, 1))
        except Exception as e:
            log.info("No se pudo reproducir el aviso: %s", e)

    threading.Thread(target=run, name="lanspeak-sound", daemon=True).start()

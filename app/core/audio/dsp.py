"""Procesado de señal ligero (numpy): nivel, ganancia, puerta de voz y mezcla."""

from __future__ import annotations

import numpy as np

SILENCE_DB = -90.0


def rms_dbfs(pcm: np.ndarray) -> float:
    """Nivel RMS en dBFS de un bloque int16 (0 dB = máximo)."""
    if pcm.size == 0:
        return SILENCE_DB
    x = pcm.astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(x * x)))
    return max(SILENCE_DB, 20.0 * np.log10(rms)) if rms > 0 else SILENCE_DB


def apply_gain(pcm: np.ndarray, gain: float) -> np.ndarray:
    if gain == 1.0:
        return pcm
    return np.clip(pcm.astype(np.float32) * gain, -32768, 32767).astype(np.int16)


def mix(frames: list[np.ndarray], size: int) -> np.ndarray:
    """Suma varias pistas int16 con saturación."""
    if not frames:
        return np.zeros(size, dtype=np.int16)
    if len(frames) == 1:
        return frames[0]
    acc = np.zeros(size, dtype=np.int32)
    for f in frames:
        acc[: f.size] += f
    return np.clip(acc, -32768, 32767).astype(np.int16)


class VoiceGate:
    """Activación por voz basada en nivel, con 'hangover'.

    Abre cuando el nivel supera el umbral y se mantiene abierta un rato tras
    dejar de hablar para no cortar finales de palabra.
    """

    def __init__(self, threshold_db: float = -45.0, hangover_frames: int = 15) -> None:
        self.threshold_db = threshold_db
        self.hangover_frames = hangover_frames  # 15 x 20 ms = 300 ms
        self._remaining = 0

    def process(self, level_db: float) -> bool:
        if level_db >= self.threshold_db:
            self._remaining = self.hangover_frames
            return True
        if self._remaining > 0:
            self._remaining -= 1
            return True
        return False

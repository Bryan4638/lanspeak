"""Sonidos de la app, sintetizados con numpy (sin archivos de audio).

Cada sonido es un array float32 mono a SAMPLE_RATE. `SoundPlayer` los reproduce
en hilos aparte con su propio stream, así suenan aunque haya una llamada o una
sala en curso, y nunca bloquean la interfaz. El tono de llamada se reproduce en
bucle hasta que se corta.
"""

from __future__ import annotations

import logging
import threading
from functools import lru_cache

import numpy as np

from app.core.audio import SAMPLE_RATE

log = logging.getLogger(__name__)
SR = SAMPLE_RATE


# ------------------------------------------------------------ síntesis
def _t(dur: float) -> np.ndarray:
    return np.arange(int(dur * SR)) / SR


def _env(n: int, attack: float = 0.004, decay: float = 6.0, release: float = 0.012) -> np.ndarray:
    """Ataque corto (sin chasquido) + caída exponencial + rampa final a cero."""
    t = np.arange(n) / SR
    e = np.minimum(1.0, t / attack) * np.exp(-t * decay)
    r = int(release * SR)
    if r and n > r:
        e[-r:] *= np.linspace(1, 0, r)
    return e


def _bell(freq: float, dur: float, decay: float = 5.5) -> np.ndarray:
    t = _t(dur)
    tone = (np.sin(2 * np.pi * freq * t)
            + 0.45 * np.sin(2 * np.pi * freq * 2.76 * t) * np.exp(-t * 9)
            + 0.25 * np.sin(2 * np.pi * freq * 5.40 * t) * np.exp(-t * 14))
    return tone * _env(t.size, decay=decay)


def _marimba(freq: float, dur: float = 0.35) -> np.ndarray:
    t = _t(dur)
    tone = np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(2 * np.pi * freq * 4 * t) * np.exp(-t * 30)
    return tone * _env(t.size, attack=0.002, decay=9)


def _soft(freq: float, dur: float, decay: float = 10.0, harm: float = 0.15) -> np.ndarray:
    t = _t(dur)
    tone = np.sin(2 * np.pi * freq * t) + harm * np.sin(2 * np.pi * freq * 2 * t)
    return tone * _env(t.size, attack=0.006, decay=decay)


def _glide(f0: float, f1: float, dur: float, decay: float = 7.0) -> np.ndarray:
    t = _t(dur)
    f = f0 * (f1 / f0) ** (t / dur)                     # barrido exponencial
    phase = 2 * np.pi * np.cumsum(f) / SR
    return (np.sin(phase) + 0.12 * np.sin(2 * phase)) * _env(t.size, attack=0.008, decay=decay)


def _seq(notes: list[tuple[float, np.ndarray]], total: float, peak: float) -> np.ndarray:
    out = np.zeros(int(total * SR))
    for start, x in notes:
        i = int(start * SR)
        n = min(x.size, out.size - i)
        out[i:i + n] += x[:n]
    out *= peak / (np.max(np.abs(out)) or 1)
    out[-int(0.01 * SR):] *= np.linspace(1, 0, int(0.01 * SR))
    return out.astype(np.float32)


# Notas (Hz)
C5, D5, E5, G5, A5, B5 = 523.25, 587.33, 659.25, 783.99, 880.0, 987.77
C6, E6, G6 = 1046.5, 1318.5, 1567.98


@lru_cache(maxsize=None)
def poke_sound() -> np.ndarray:
    """Toque: dos golpes de campana ascendentes."""
    return _seq([(0.0, _bell(A5, 0.75)), (0.16, _bell(E6, 0.75))], 0.95, 0.32)


@lru_cache(maxsize=None)
def ring_sound() -> np.ndarray:
    """Llamada entrante: frase de marimba (se repite en bucle con pausa)."""
    notes = [(0.00, E5), (0.13, G5), (0.26, C6), (0.39, G5), (0.60, E5), (0.73, G5), (0.86, C6), (0.99, E6)]
    phrase = [(s, _marimba(f)) for s, f in notes]
    return _seq(phrase, 2.6, 0.30)                      # ≈1,4 s de sonido + pausa


@lru_cache(maxsize=None)
def ringback_sound() -> np.ndarray:
    """Llamando (lo oye quien llama): tono suave tipo «tuuu… tuuu»."""
    t = _t(1.1)
    tone = 0.5 * (np.sin(2 * np.pi * 440 * t) + np.sin(2 * np.pi * 480 * t))
    env = np.minimum(1, t / 0.04) * np.minimum(1, (t[-1] - t) / 0.06)
    out = np.zeros(int(3.0 * SR))
    out[: t.size] = tone * env
    return (out * 0.10).astype(np.float32)


@lru_cache(maxsize=None)
def message_sound() -> np.ndarray:
    """Mensaje nuevo: «pop» corto de dos notas."""
    return _seq([(0.0, _soft(G5, 0.18, 18)), (0.07, _soft(C6, 0.22, 14))], 0.32, 0.22)


@lru_cache(maxsize=None)
def connected_sound() -> np.ndarray:
    """Llamada conectada / entro en una sala: tres notas ascendentes."""
    return _seq([(0.0, _soft(C5, 0.25, 9)), (0.08, _soft(E5, 0.25, 9)), (0.16, _soft(G5, 0.35, 7))], 0.55, 0.24)


@lru_cache(maxsize=None)
def hangup_sound() -> np.ndarray:
    """Fin de llamada / salgo de la sala: dos notas descendentes."""
    return _seq([(0.0, _soft(G5, 0.25, 9)), (0.12, _soft(C5, 0.4, 7))], 0.55, 0.22)


@lru_cache(maxsize=None)
def join_sound() -> np.ndarray:
    """Un colega entra en mi sala: subida breve."""
    return _seq([(0.0, _glide(E5, B5, 0.22, 8))], 0.26, 0.20)


@lru_cache(maxsize=None)
def leave_sound() -> np.ndarray:
    """Un colega sale de mi sala: bajada breve."""
    return _seq([(0.0, _glide(B5, E5, 0.22, 8))], 0.26, 0.17)


@lru_cache(maxsize=None)
def mute_sound() -> np.ndarray:
    """Me silencio: clic grave."""
    return _seq([(0.0, _soft(G5 / 2, 0.09, 40, 0.4)), (0.05, _soft(D5 / 2, 0.11, 35, 0.4))], 0.18, 0.18)


@lru_cache(maxsize=None)
def unmute_sound() -> np.ndarray:
    """Activo el micro: clic agudo."""
    return _seq([(0.0, _soft(D5, 0.09, 40, 0.4)), (0.05, _soft(A5, 0.11, 35, 0.4))], 0.18, 0.18)


@lru_cache(maxsize=None)
def error_sound() -> np.ndarray:
    return _seq([(0.0, _soft(E5 / 2, 0.16, 12, 0.5)), (0.13, _soft(C5 / 2, 0.24, 9, 0.5))], 0.42, 0.18)


SOUNDS = {
    "poke": poke_sound, "ring": ring_sound, "ringback": ringback_sound, "message": message_sound,
    "connected": connected_sound, "hangup": hangup_sound, "join": join_sound, "leave": leave_sound,
    "mute": mute_sound, "unmute": unmute_sound, "error": error_sound,
}


# ---------------------------------------------------------- reproducción
class _Handle:
    def __init__(self) -> None:
        self.stop_event = threading.Event()

    def stop(self) -> None:
        self.stop_event.set()


class SoundPlayer:
    """Reproduce sonidos en hilos aparte. `loop()` devuelve un handle con stop()."""

    CHUNK = 1024

    def __init__(self) -> None:
        self.volume = 0.8
        self.device: int | None = None

    def play(self, samples: np.ndarray) -> _Handle:
        return self._start(samples, loop=False)

    def loop(self, samples: np.ndarray) -> _Handle:
        return self._start(samples, loop=True)

    def _start(self, samples: np.ndarray, loop: bool) -> _Handle:
        h = _Handle()
        data = (samples * float(self.volume)).astype(np.float32).reshape(-1, 1)
        device = self.device

        def run() -> None:
            try:
                import sounddevice as sd
                with sd.OutputStream(samplerate=SR, channels=1, dtype="float32", device=device) as s:
                    while not h.stop_event.is_set():
                        for i in range(0, len(data), self.CHUNK):
                            if h.stop_event.is_set():
                                break
                            s.write(data[i:i + self.CHUNK])
                        if not loop:
                            break
            except Exception as e:
                log.info("No se pudo reproducir el sonido: %s", e)

        threading.Thread(target=run, name="lanspeak-sound", daemon=True).start()
        return h


def play(samples: np.ndarray, device: int | None = None) -> None:
    """Compatibilidad: reproducir una vez."""
    p = SoundPlayer()
    p.volume, p.device = 1.0, device
    p.play(samples)

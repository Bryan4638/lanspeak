"""Búfer de jitter: reordena paquetes de audio y absorbe variaciones de red.

Los paquetes UDP pueden llegar desordenados, tarde o no llegar. El búfer
acumula unos pocos frames antes de empezar a reproducir (prebuffer) y entrega
siempre un frame cada 20 ms: el que toca, o None si se perdió (el llamador
rellena con silencio u ocultación de pérdida).
"""

from __future__ import annotations

import threading

import numpy as np


class JitterBuffer:
    def __init__(self, prebuffer: int = 3, max_frames: int = 25) -> None:
        self.prebuffer = prebuffer  # 3 x 20 ms = 60 ms de margen
        self.max_frames = max_frames
        self._frames: dict[int, np.ndarray] = {}
        self._next: int | None = None
        self._playing = False
        self._lock = threading.Lock()
        self.lost = 0
        self.late = 0

    def push(self, seq: int, pcm: np.ndarray) -> None:
        with self._lock:
            if self._playing and self._next is not None and seq < self._next:
                self.late += 1
                return  # llegó tarde: ya se reprodujo (o se dio por perdido)
            self._frames[seq] = pcm
            if self._next is None or (not self._playing and seq < self._next):
                self._next = seq
            # Demasiado atrasados (p. ej. tras un corte): saltar al presente
            if len(self._frames) > self.max_frames:
                newest = max(self._frames)
                self._next = newest - self.prebuffer + 1
                for s in [s for s in self._frames if s < self._next]:
                    del self._frames[s]

    def pop(self) -> np.ndarray | None:
        with self._lock:
            if self._next is None:
                return None
            if not self._playing:
                if len(self._frames) < self.prebuffer:
                    return None
                self._playing = True
            if not self._frames:
                # Se vació: volver a acumular margen (el hablante calló o hubo corte)
                self._playing = False
                return None
            frame = self._frames.pop(self._next, None)
            if frame is None:
                self.lost += 1
            self._next += 1
            return frame

    def reset(self) -> None:
        with self._lock:
            self._frames.clear()
            self._next = None
            self._playing = False

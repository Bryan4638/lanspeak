"""Puntero del ratón sobre la pantalla compartida.

La captura de pantalla de Windows (GDI) no incluye el puntero, y sin él quien mira
no sabe qué se está señalando. Aquí se dibuja una flecha en su posición. En macOS
y Linux el puntero real lo añade la propia captura.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from functools import lru_cache

import numpy as np

log = logging.getLogger(__name__)

# Flecha clásica, en una rejilla de 12 × 19
_ARROW = ((0, 0), (0, 16), (4, 12.2), (7, 19), (9.4, 18), (6.4, 11.4), (11.6, 11.4))


def _inside(px: np.ndarray, py: np.ndarray, poly) -> np.ndarray:
    """Puntos dentro del polígono (regla par-impar)."""
    inside = np.zeros(px.shape, bool)
    n = len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        if y1 == y2:
            continue
        cross = ((y1 > py) != (y2 > py)) & (px < (x2 - x1) * (py - y1) / (y2 - y1) + x1)
        inside ^= cross
    return inside


@lru_cache(maxsize=8)
def arrow(scale: float) -> tuple[np.ndarray, np.ndarray]:
    """(relleno, borde): máscaras de la flecha a ese tamaño; la punta está en (pad, pad)."""
    pad = max(1, round(scale))
    w, h = int(12 * scale) + 2 * pad + 1, int(19 * scale) + 2 * pad + 1
    ys, xs = np.mgrid[0:h, 0:w]
    fill = _inside((xs - pad + 0.5) / scale, (ys - pad + 0.5) / scale, _ARROW)
    grown = fill.copy()
    for dy in range(-pad, pad + 1):  # engordar para el borde oscuro
        for dx in range(-pad, pad + 1):
            src = fill[max(0, -dy):h - max(0, dy), max(0, -dx):w - max(0, dx)]
            grown[max(0, dy):h - max(0, -dy), max(0, dx):w - max(0, -dx)] |= src
    return fill, grown & ~fill


def draw(frame: np.ndarray, x: int, y: int) -> None:
    """Dibuja la flecha con la punta en (x, y) sobre `frame` (alto, ancho, ≥3 canales)."""
    H, W = frame.shape[:2]
    scale = round(max(1.0, H / 900) * 4) / 4
    fill, edge = arrow(scale)
    pad = max(1, round(scale))
    x0, y0 = x - pad, y - pad
    h, w = fill.shape
    cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(W, x0 + w), min(H, y0 + h)
    if cx0 >= cx1 or cy0 >= cy1:
        return
    region = frame[cy0:cy1, cx0:cx1, :3]
    sl = (slice(cy0 - y0, cy1 - y0), slice(cx0 - x0, cx1 - x0))
    region[edge[sl]] = 0
    region[fill[sl]] = 255


# ------------------------------------------------------------------ Windows
class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("flags", ctypes.c_uint32),
                ("hCursor", ctypes.c_void_p), ("ptScreenPos", _POINT)]


_CURSOR_SHOWING = 1
_broken = False


def position() -> tuple[int, int] | None:
    """Posición del puntero en la pantalla (píxeles), o None si está oculto o no se
    puede saber. Solo hace falta en Windows."""
    global _broken
    if _broken or sys.platform != "win32":
        return None
    try:
        info = _CURSORINFO()
        info.cbSize = ctypes.sizeof(_CURSORINFO)
        if not ctypes.windll.user32.GetCursorInfo(ctypes.byref(info)):
            return None
        if not info.flags & _CURSOR_SHOWING:
            return None  # oculto (un vídeo a pantalla completa, un juego)
        return info.ptScreenPos.x, info.ptScreenPos.y
    except Exception as e:
        _broken = True
        log.warning("No se puede leer la posición del puntero: %s", e)
        return None

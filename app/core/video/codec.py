"""VP8 (libvpx) en modo tiempo real vía PyAV."""

from __future__ import annotations

from fractions import Fraction

import av
import numpy as np
from av.video.frame import PictureType

from app.core.video import Profile


def is_keyframe(data: bytes) -> bool:
    return bool(data) and (data[0] & 1) == 0  # bit P de la cabecera VP8


def fit_size(w: int, h: int, p: Profile) -> tuple[int, int]:
    """Escala manteniendo la proporción dentro del perfil (dimensiones pares)."""
    s = min(1.0, p.max_width / w, p.max_height / h)
    return max(2, int(w * s) // 2 * 2), max(2, int(h * s) // 2 * 2)


class VideoEncoder:
    def __init__(self, width: int, height: int, profile: Profile) -> None:
        self.width, self.height = width, height
        c = av.CodecContext.create("libvpx", "w")
        c.width, c.height, c.pix_fmt = width, height, "yuv420p"
        c.time_base = Fraction(1, 1000)
        c.framerate = Fraction(profile.fps)
        c.bit_rate = profile.bitrate
        c.gop_size = profile.fps * 5  # keyframe de respaldo cada 5 s
        c.thread_count = 2
        c.options = {"deadline": "realtime", "cpu-used": "8", "lag-in-frames": "0",
                     "error-resilient": "1", "auto-alt-ref": "0", "max-intra-rate": "300"}
        self._ctx = c
        self._pts = 0
        self._step = 1000 // max(1, profile.fps)

    def encode(self, frame: av.VideoFrame, keyframe: bool = False) -> list[bytes]:
        """`frame` ya en yuv420p y del tamaño del codificador."""
        frame.pts = self._pts
        self._pts += self._step
        frame.time_base = self._ctx.time_base
        frame.pict_type = PictureType.I if keyframe else PictureType.NONE
        return [bytes(p) for p in self._ctx.encode(frame)]


class VideoDecoder:
    def __init__(self) -> None:
        self._ctx = av.CodecContext.create("vp8", "r")

    def decode(self, data: bytes, convert: bool = True) -> np.ndarray | None:
        """Devuelve el último frame como RGBA (alto, ancho, 4) o None."""
        out = None
        for f in self._ctx.decode(av.Packet(data)):
            if convert:
                out = f.to_ndarray(format="rgba")
        return out

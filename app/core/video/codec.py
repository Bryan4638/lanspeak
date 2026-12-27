"""VP8 (libvpx) en modo tiempo real vía PyAV."""

from __future__ import annotations

import logging
import os
import struct
from fractions import Fraction

import av
import numpy as np
from av.video.frame import PictureType
from av.video.reformatter import VideoReformatter

from app.core.video import Profile

log = logging.getLogger(__name__)


def is_keyframe(data: bytes) -> bool:
    return bool(data) and (data[0] & 1) == 0  # bit P de la cabecera VP8


def fit_size(w: int, h: int, p: Profile, scale: float = 1.0) -> tuple[int, int]:
    """Escala manteniendo la proporción dentro del perfil (dimensiones pares).
    `scale` < 1 reduce además el resultado (equipos que no pueden con el perfil)."""
    s = min(1.0, p.max_width / w, p.max_height / h) * scale
    return max(2, int(w * s) // 2 * 2), max(2, int(h * s) // 2 * 2)


def fit_box(w: int, h: int, box: tuple[int, int, bool] | None) -> tuple[int, int]:
    """Tamaño al que conviene entregar un frame de w×h para pintarlo en una vista de
    box = (ancho, alto, recortar). Nunca amplía: eso lo hace mejor quien pinta."""
    if not box or box[0] <= 0 or box[1] <= 0:
        return w, h
    ratios = (box[0] / w, box[1] / h)
    s = min(1.0, max(ratios) if box[2] else min(ratios))
    return max(2, round(w * s) // 2 * 2), max(2, round(h * s) // 2 * 2)


_QP2LAMBDA = 118  # FFmpeg guarda el cuantizador multiplicado por esto


class VideoEncoder:
    def __init__(self, width: int, height: int, profile: Profile, bitrate: int | None = None,
                 tight: bool = False) -> None:
        self.width, self.height = width, height
        self.bitrate = bitrate or profile.bitrate
        self.last_q: float | None = None  # cuantizador del último frame (0 = perfecto … 63); None si no se sabe
        self._pts = 0
        self._step = 1000 // max(1, profile.fps)
        base = {"deadline": "realtime", "cpu-used": "8", "lag-in-frames": "0",
                "error-resilient": "1", "auto-alt-ref": "0", "max-intra-rate": "300"}
        # Pantalla: que el primer frame tras un cambio ya se lea. Un cuantizador máximo
        # más bajo da frames más grandes cuando todo cambia; en red local sobra sitio.
        # `tight`: hubo que bajar el bitrate (red con pérdidas, muchos mirando) y entonces
        # manda no pasarse, aunque el primer frame salga más flojo.
        screen = {"max-intra-rate": "600", "qmax": "48" if tight else "36", "screen-content-mode": "1"}
        try:
            self._ctx = self._open(profile, {**base, **screen} if profile.screen else base)
        except Exception as e:
            if not profile.screen:
                raise
            log.warning("libvpx no acepta los ajustes de pantalla (%s): se usan los básicos", e)
            self._ctx = self._open(profile, base)

    def _open(self, profile: Profile, options: dict[str, str]):
        c = av.CodecContext.create("libvpx", "w")
        c.width, c.height, c.pix_fmt = self.width, self.height, "yuv420p"
        c.time_base = Fraction(1, 1000)
        c.framerate = Fraction(profile.fps)
        c.bit_rate = self.bitrate
        c.gop_size = profile.fps * 5  # keyframe de respaldo cada 5 s
        # A partir de 1080p compensa repartir entre más núcleos, si los hay
        big = self.width * self.height > 1280 * 720
        c.thread_count = min(4, max(2, (os.cpu_count() or 2) // 2)) if big else 2
        c.options = options
        c.open()
        return c

    def encode(self, frame: av.VideoFrame, keyframe: bool = False) -> list[bytes]:
        """`frame` ya en yuv420p y del tamaño del codificador."""
        frame.pts = self._pts
        self._pts += self._step
        frame.time_base = self._ctx.time_base
        frame.pict_type = PictureType.I if keyframe else PictureType.NONE
        out = []
        for p in self._ctx.encode(frame):
            out.append(bytes(p))
            self.last_q = _quantizer(p)
        return out


def _quantizer(packet) -> float | None:
    try:
        raw = bytes(packet.get_sidedata("quality_stats"))
        return struct.unpack_from("<i", raw)[0] / _QP2LAMBDA if len(raw) >= 4 else None
    except Exception:
        return None


class VideoDecoder:
    def __init__(self) -> None:
        self._ctx = av.CodecContext.create("vp8", "r")
        self.last: av.VideoFrame | None = None  # último frame decodificado (para volver a entregarlo a otro tamaño)
        self._scaler = VideoReformatter()

    def decode(self, data: bytes, convert: bool = True, box: tuple[int, int, bool] | None = None) -> np.ndarray | None:
        """Devuelve el último frame como RGBA (alto, ancho, 4) o None.
        `box`: tamaño de la vista que lo va a pintar; se entrega ya reducido a ella."""
        for f in self._ctx.decode(av.Packet(data)):
            self.last = f
        return self.render(box) if convert else None

    def render(self, box: tuple[int, int, bool] | None = None) -> np.ndarray | None:
        f = self.last
        if f is None:
            return None
        w, h = fit_box(f.width, f.height, box)
        # Un solo hilo: repartido, swscale gasta el triple de CPU para ganar medio milisegundo
        return self._scaler.reformat(f, w, h, "rgba", threads=1).to_ndarray()

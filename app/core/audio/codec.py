"""Códec Opus (vía PyAV / FFmpeg, que trae libopus incluido en sus wheels).

Opus es el códec de TeamSpeak, Discord, WebRTC...: baja latencia, excelente
calidad de voz a ~32 kbps y tolerante a pérdidas.
"""

from __future__ import annotations

import av
import numpy as np

from app.core.audio import FRAME_SAMPLES, SAMPLE_RATE


class OpusEncoder:
    def __init__(self, bitrate: int = 32_000) -> None:
        ctx = av.CodecContext.create("libopus", "w")
        ctx.sample_rate = SAMPLE_RATE
        ctx.layout = "mono"
        ctx.format = "s16"
        ctx.bit_rate = bitrate
        ctx.options = {"application": "voip", "frame_duration": "20", "packet_loss": "5", "fec": "1"}
        ctx.open()
        self._ctx = ctx
        self._pts = 0

    def encode(self, pcm: np.ndarray) -> list[bytes]:
        """pcm: int16 mono de FRAME_SAMPLES muestras -> paquetes Opus."""
        frame = av.AudioFrame.from_ndarray(pcm.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = SAMPLE_RATE
        frame.pts = self._pts
        self._pts += pcm.size
        return [bytes(p) for p in self._ctx.encode(frame)]


class OpusDecoder:
    def __init__(self) -> None:
        ctx = av.CodecContext.create("libopus", "r")
        ctx.sample_rate = SAMPLE_RATE
        ctx.layout = "mono"
        ctx.open()
        self._ctx = ctx

    def decode(self, data: bytes) -> np.ndarray | None:
        out = []
        for frame in self._ctx.decode(av.Packet(data)):
            arr = frame.to_ndarray()
            if arr.dtype != np.int16:  # flt/fltp -> int16
                arr = np.clip(arr * 32767.0, -32768, 32767).astype(np.int16)
            out.append(arr.reshape(-1))
        if not out:
            return None
        pcm = np.concatenate(out)
        if pcm.size != FRAME_SAMPLES:  # normalizar a 20 ms exactos
            pcm = np.resize(pcm, FRAME_SAMPLES) if pcm.size else np.zeros(FRAME_SAMPLES, np.int16)
        return pcm

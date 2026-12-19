"""Fragmentación de frames de video en datagramas UDP y reensamblado.

Payload (antes de cifrar):
  FRAG: [0][frame_id:4][idx:2][count:2][flags:1] + datos   (flags bit0 = keyframe)
  SUB:  [1][want_key:1]   el receptor pide recibir el video (cada ~1 s) y,
                          si perdió algo, un keyframe para recuperarse.
"""

from __future__ import annotations

import struct
import time

MTU_PAYLOAD = 1100
KIND_FRAG, KIND_SUB = 0, 1
_FRAG = struct.Struct(">BIHHB")
MAX_FRAGMENTS = 2000  # ~2 MB por frame como mucho


def fragment(frame_id: int, data: bytes, key: bool) -> list[bytes]:
    chunks = [data[i:i + MTU_PAYLOAD] for i in range(0, len(data), MTU_PAYLOAD)] or [b""]
    n = len(chunks)
    return [_FRAG.pack(KIND_FRAG, frame_id & 0xFFFFFFFF, i, n, 1 if key else 0) + c for i, c in enumerate(chunks)]


def sub_packet(want_key: bool) -> bytes:
    return bytes([KIND_SUB, 1 if want_key else 0])


def parse(payload: bytes):
    """→ ("frag", frame_id, idx, count, key, data) | ("sub", want_key) | None"""
    if not payload:
        return None
    if payload[0] == KIND_FRAG and len(payload) >= _FRAG.size:
        _, fid, idx, cnt, flags = _FRAG.unpack_from(payload)
        if cnt == 0 or cnt > MAX_FRAGMENTS or idx >= cnt:
            return None
        return ("frag", fid, idx, cnt, bool(flags & 1), payload[_FRAG.size:])
    if payload[0] == KIND_SUB and len(payload) >= 2:
        return ("sub", bool(payload[1]))
    return None


class Reassembler:
    """Junta fragmentos. Si se pierde un frame, descarta hasta el siguiente
    keyframe (VP8 referencia frames anteriores) y marca `need_key`."""

    def __init__(self) -> None:
        self._pending: dict[int, tuple[int, bool, dict[int, bytes], float]] = {}
        self.last = -1
        self.broken = True  # hasta el primer keyframe
        self.need_key = True
        self.lost = 0

    def push(self, fid: int, idx: int, cnt: int, key: bool, data: bytes) -> tuple[bytes, bool] | None:
        if fid <= self.last:
            return None
        ent = self._pending.get(fid)
        if ent is None:
            if len(self._pending) > 64:  # basura acumulada
                self._pending.clear()
            ent = self._pending[fid] = (cnt, key, {}, time.monotonic())
        if ent[0] != cnt:
            return None
        ent[2][idx] = data
        if len(ent[2]) < cnt:
            return None
        del self._pending[fid]
        for old in [f for f in self._pending if f < fid]:  # frames anteriores: perdidos
            del self._pending[old]
        frame = b"".join(ent[2][i] for i in range(cnt))
        gap = fid != self.last + 1
        self.last = fid
        if key:
            self.broken = self.need_key = False
            return frame, True
        if self.broken or gap:
            if not self.broken:
                self.lost += 1
            self.broken = self.need_key = True
            return None
        return frame, False

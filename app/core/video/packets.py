"""Fragmentación de frames de video en datagramas UDP, reensamblado y reenvío.

Payload (antes de cifrar):
  FRAG: [0][frame_id:4][idx:2][count:2][flags:1] + datos   (flags bit0 = keyframe)
  SUB:  [1][want_key:1]   el receptor pide recibir el video (cada ~1 s) y,
                          si perdió algo, un keyframe para recuperarse.
  NACK: [2][frame_id:4][n:2][idx:2 × n]   el receptor pide reenviar fragmentos
                          perdidos (n = 0: el frame entero).

Por WiFi se pierden paquetes sueltos. Antes, perder uno solo obligaba a tirar
el frame y todo lo que venía detrás hasta el siguiente keyframe; ahora el
receptor pide lo que falta y espera un poco (búfer de reordenación) antes de
darse por vencido.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass, field

MTU_PAYLOAD = 1100
KIND_FRAG, KIND_SUB, KIND_NACK = 0, 1, 2
_FRAG = struct.Struct(">BIHHB")
_NACK = struct.Struct(">BIH")
MAX_FRAGMENTS = 2000  # ~2 MB por frame como mucho
MAX_NACK_IDX = 400


def fragment(frame_id: int, data: bytes, key: bool) -> list[bytes]:
    chunks = [data[i:i + MTU_PAYLOAD] for i in range(0, len(data), MTU_PAYLOAD)] or [b""]
    n = len(chunks)
    return [_FRAG.pack(KIND_FRAG, frame_id & 0xFFFFFFFF, i, n, 1 if key else 0) + c for i, c in enumerate(chunks)]


def frag_id(frag: bytes) -> int:
    return _FRAG.unpack_from(frag)[1]


def sub_packet(want_key: bool) -> bytes:
    return bytes([KIND_SUB, 1 if want_key else 0])


def nack_packet(fid: int, idxs: list[int]) -> bytes:
    idxs = idxs[:MAX_NACK_IDX]
    return _NACK.pack(KIND_NACK, fid & 0xFFFFFFFF, len(idxs)) + struct.pack(f">{len(idxs)}H", *idxs)


def parse(payload: bytes):
    """→ ("frag", fid, idx, count, key, data) | ("sub", want_key) | ("nack", fid, [idx]) | None"""
    if not payload:
        return None
    if payload[0] == KIND_FRAG and len(payload) >= _FRAG.size:
        _, fid, idx, cnt, flags = _FRAG.unpack_from(payload)
        if cnt == 0 or cnt > MAX_FRAGMENTS or idx >= cnt:
            return None
        return ("frag", fid, idx, cnt, bool(flags & 1), payload[_FRAG.size:])
    if payload[0] == KIND_SUB and len(payload) >= 2:
        return ("sub", bool(payload[1]))
    if payload[0] == KIND_NACK and len(payload) >= _NACK.size:
        _, fid, n = _NACK.unpack_from(payload)
        if n > MAX_NACK_IDX or len(payload) < _NACK.size + 2 * n:
            return None
        return ("nack", fid, list(struct.unpack_from(f">{n}H", payload, _NACK.size)))
    return None


@dataclass
class _Frame:
    cnt: int
    key: bool
    parts: dict[int, bytes] = field(default_factory=dict)
    t_last: float = 0.0
    nacks: int = 0
    t_nack: float = 0.0

    @property
    def complete(self) -> bool:
        return self.cnt > 0 and len(self.parts) == self.cnt  # cnt 0 = hueco aún sin datos


class Reassembler:
    """Junta fragmentos y entrega los frames EN ORDEN (VP8 depende del anterior).

    - Si falta algo, `tick()` devuelve qué pedir (NACK) y se espera hasta WAIT.
    - Si no llega a tiempo, se descarta hasta el siguiente keyframe (`need_key`).
    - Si llega completo un keyframe posterior, se salta a él directamente.
    """

    WAIT = 0.35          # cuánto esperar un frame perdido antes de rendirse
    NACK_DELAY = 0.012   # silencio en un frame incompleto antes de pedir lo que falta
    NACK_EVERY = 0.05    # entre peticiones del mismo frame
    MAX_NACKS = 5
    RESTART_GAP = 50     # un keyframe muy «atrás» = el emisor volvió a empezar a numerar
    MAX_PENDING = 256

    def __init__(self) -> None:
        self._pending: dict[int, _Frame] = {}
        self.last = -1
        self.max_seen = -1
        self.broken = True  # hasta el primer keyframe
        self.need_key = True
        self.lost = 0
        self.recovered = 0  # frames rescatados gracias a un reenvío
        self._stuck_since: float | None = None
        self._nacked: set[int] = set()

    def push(self, fid: int, idx: int, cnt: int, key: bool, data: bytes,
             now: float | None = None) -> list[tuple[bytes, bool]]:
        now = time.monotonic() if now is None else now
        if fid <= self.last:
            if not (key and self.last - fid > self.RESTART_GAP):
                return []
            # El emisor reinició la numeración: empezar de nuevo desde este keyframe
            self._pending.clear()
            self.last = self.max_seen = fid - 1
            self.broken = self.need_key = True
            self._stuck_since = None
        ent = self._pending.get(fid)
        if ent is None:
            if len(self._pending) >= self.MAX_PENDING:
                self._pending.clear()
                self.broken = self.need_key = True
            ent = self._pending[fid] = _Frame(cnt, key)
        if ent.cnt == 0:  # hueco detectado antes de que llegara nada de este frame
            ent.cnt, ent.key = cnt, key
        if ent.cnt != cnt:
            return []
        ent.parts[idx] = data
        ent.t_last = now
        self.max_seen = max(self.max_seen, fid)
        return self._drain(now)

    def _take(self, fid: int) -> tuple[bytes, bool]:
        e = self._pending.pop(fid)
        if fid in self._nacked:
            self._nacked.discard(fid)
            self.recovered += 1
        self.last = fid
        return b"".join(e.parts[i] for i in range(e.cnt)), e.key

    def _jump_to_key(self) -> bool:
        keys = [f for f, e in self._pending.items() if e.key and e.complete and f > self.last]
        if not keys:
            return False
        k = min(keys)
        if not self.broken and k != self.last + 1:
            self.lost += 1
        for f in [f for f in self._pending if f < k]:
            del self._pending[f]
        self.last = k - 1
        self.broken = self.need_key = False
        return True

    def _drain(self, now: float) -> list[tuple[bytes, bool]]:
        out: list[tuple[bytes, bool]] = []
        before = self.last
        while True:
            if self.broken and not self._jump_to_key():
                break
            nxt = self._pending.get(self.last + 1)
            if nxt and nxt.complete:
                out.append(self._take(self.last + 1))
                continue
            if self._jump_to_key():  # un keyframe completo más adelante: no hace falta esperar
                continue
            break
        if self.last != before or self.max_seen <= self.last:
            self._stuck_since = now if self.max_seen > self.last else None
        elif self._stuck_since is None:
            self._stuck_since = now
        return out

    def tick(self, now: float | None = None) -> list[tuple[int, list[int]]]:
        """Llamar a menudo: devuelve los NACK a enviar y aplica el tiempo máximo de espera."""
        now = time.monotonic() if now is None else now
        # Limpiar lo que ya no sirve (frames muy viejos esperando un keyframe)
        for f in [f for f, e in self._pending.items() if now - e.t_last > 2.0]:
            del self._pending[f]
        if self.broken:
            # Esperando keyframe: si hay uno a medias, pedir lo que le falta
            cands = [(f, e) for f, e in self._pending.items() if e.key and not e.complete]
        else:
            if self._stuck_since is not None and now - self._stuck_since > self.WAIT:
                self.lost += 1
                self.broken = self.need_key = True
                self._stuck_since = None
                return []
            if self.max_seen <= self.last:
                return []
            hi = min(self.max_seen, self.last + 16)
            cands = []
            for f in range(self.last + 1, hi + 1):
                e = self._pending.get(f)
                if e is None:
                    if f < self.max_seen:  # frame entero perdido (ya llegó uno posterior)
                        e = self._pending[f] = _Frame(0, False, t_last=now - 1)
                    else:
                        continue
                if not e.complete:
                    cands.append((f, e))
        nacks = []
        for f, e in cands:
            if e.nacks >= self.MAX_NACKS or now - e.t_last < self.NACK_DELAY or now - e.t_nack < self.NACK_EVERY:
                continue
            e.nacks += 1
            e.t_nack = now
            self._nacked.add(f)
            missing = [] if e.cnt == 0 else [i for i in range(e.cnt) if i not in e.parts]
            nacks.append((f, missing))
        return nacks


class SendCache:
    """Últimos frames enviados, para poder reenviar fragmentos perdidos."""

    def __init__(self, max_frames: int = 120, max_bytes: int = 6 * 1024 * 1024) -> None:
        self.max_frames, self.max_bytes = max_frames, max_bytes
        self._frames: dict[int, list[bytes]] = {}
        self._bytes = 0

    def add(self, frags: list[bytes]) -> None:
        if not frags:
            return
        fid = frag_id(frags[0])
        old = self._frames.pop(fid, None)
        if old:
            self._bytes -= sum(map(len, old))
        self._frames[fid] = frags
        self._bytes += sum(map(len, frags))
        while self._frames and (len(self._frames) > self.max_frames or self._bytes > self.max_bytes):
            first = next(iter(self._frames))
            self._bytes -= sum(map(len, self._frames.pop(first)))

    def get(self, fid: int, idxs: list[int]) -> list[bytes]:
        frags = self._frames.get(fid)
        if not frags:
            return []
        if not idxs:
            return list(frags)
        return [frags[i] for i in idxs if 0 <= i < len(frags)]

    def clear(self) -> None:
        self._frames.clear()
        self._bytes = 0

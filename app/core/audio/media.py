"""Transporte de audio por UDP cifrado.

Formato de paquete:  [tag:4][seq:4][cifrado]
  * tag: identifica la llamada (descarta paquetes ajenos sin descifrar).
  * seq: contador por emisor; forma el nonce y ordena en el búfer de jitter.
  * cifrado: XSalsa20-Poly1305 con clave por dirección derivada de la clave de
    llamada (que viajó por el canal TCP ya cifrado).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import struct
from collections.abc import Callable

from nacl.exceptions import CryptoError
from nacl.secret import SecretBox

log = logging.getLogger(__name__)

_HDR = struct.Struct(">4sI")


def _dir_key(call_key: bytes, label: bytes) -> SecretBox:
    return SecretBox(hashlib.blake2b(call_key, key=label, digest_size=32).digest())


def _nonce(seq: int) -> bytes:
    return struct.pack(">I", seq) + bytes(20)


class MediaSocket(asyncio.DatagramProtocol):
    """Socket UDP de una llamada. Un lado es 'caller' y el otro 'callee'."""

    def __init__(self, tag: bytes, call_key: bytes, is_caller: bool,
                 on_packet: Callable[[int, bytes], None]) -> None:
        self.tag = tag
        a, b = _dir_key(call_key, b"lanspeak-c2e"), _dir_key(call_key, b"lanspeak-e2c")
        self._tx, self._rx = (a, b) if is_caller else (b, a)
        self._on_packet = on_packet
        self._seq = 0
        self._transport: asyncio.DatagramTransport | None = None
        self.remote: tuple[str, int] | None = None
        self.rx_packets = 0
        self.tx_packets = 0

    @classmethod
    async def open(cls, *args, **kw) -> MediaSocket:
        loop = asyncio.get_running_loop()
        _, proto = await loop.create_datagram_endpoint(lambda: cls(*args, **kw), local_addr=("0.0.0.0", 0))
        return proto

    @property
    def port(self) -> int:
        assert self._transport
        return self._transport.get_extra_info("sockname")[1]

    def connection_made(self, transport) -> None:
        self._transport = transport

    def send(self, payload: bytes) -> None:
        if not self._transport or not self.remote:
            return
        self._seq += 1
        ct = self._tx.encrypt(payload, _nonce(self._seq)).ciphertext
        self._transport.sendto(_HDR.pack(self.tag, self._seq) + ct, self.remote)
        self.tx_packets += 1

    def datagram_received(self, data: bytes, addr) -> None:
        if len(data) < _HDR.size + SecretBox.MACBYTES:
            return
        tag, seq = _HDR.unpack_from(data)
        if tag != self.tag:
            return
        try:
            payload = self._rx.decrypt(data[_HDR.size:], _nonce(seq))
        except CryptoError:
            return
        self.rx_packets += 1
        self._on_packet(seq, payload)

    def error_received(self, exc) -> None:
        log.debug("UDP: %s", exc)

    def close(self) -> None:
        if self._transport:
            self._transport.close()
            self._transport = None

"""Cifrado de sesión entre dos peers.

Durante el handshake cada lado genera una clave X25519 efímera y la firma con
su identidad Ed25519 (evita ataques de intermediario). Con ambas claves se
deriva una clave compartida y cada frame posterior se cifra con
XSalsa20-Poly1305 (SecretBox). Las claves efímeras se descartan al cerrar la
conexión, así que una clave robada en el futuro no descifra tráfico pasado
(secreto perfecto hacia adelante).

Cada frame lleva un contador por dirección para rechazar repeticiones.
"""

from __future__ import annotations

import hashlib
import struct

from nacl.exceptions import CryptoError
from nacl.public import Box, PrivateKey, PublicKey
from nacl.secret import SecretBox

_SEQ = struct.Struct(">Q")


class SessionError(Exception):
    pass


class EphemeralKey:
    def __init__(self) -> None:
        self._priv = PrivateKey.generate()

    @property
    def public(self) -> bytes:
        return bytes(self._priv.public_key)

    def derive(self, their_public: bytes, *, initiator: bool) -> Session:
        if len(their_public) != 32:
            raise SessionError("clave efímera inválida")
        shared = Box(self._priv, PublicKey(their_public)).shared_key()
        # Claves distintas por dirección: así un frame no puede reflejarse al emisor.
        k_i2r = hashlib.blake2b(shared, key=b"lanspeak-i2r", digest_size=32).digest()
        k_r2i = hashlib.blake2b(shared, key=b"lanspeak-r2i", digest_size=32).digest()
        tx, rx = (k_i2r, k_r2i) if initiator else (k_r2i, k_i2r)
        return Session(tx, rx)


class Session:
    def __init__(self, tx_key: bytes, rx_key: bytes) -> None:
        self._tx = SecretBox(tx_key)
        self._rx = SecretBox(rx_key)
        self._tx_seq = 0
        self._rx_seq = 0

    def encrypt(self, plaintext: bytes) -> bytes:
        self._tx_seq += 1
        return bytes(self._tx.encrypt(_SEQ.pack(self._tx_seq) + plaintext))

    def decrypt(self, ciphertext: bytes) -> bytes:
        try:
            data = self._rx.decrypt(ciphertext)
        except CryptoError as e:
            raise SessionError("frame corrupto o manipulado") from e
        (seq,) = _SEQ.unpack_from(data)
        if seq != self._rx_seq + 1:
            raise SessionError(f"secuencia inesperada ({seq}, se esperaba {self._rx_seq + 1})")
        self._rx_seq = seq
        return data[_SEQ.size :]

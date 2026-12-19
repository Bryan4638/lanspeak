"""Identidad criptográfica del usuario.

No hay servidor ni cuentas: cada usuario es un par de claves Ed25519. La clave
pública (en hex) es su ID estable; el fingerprint corto se muestra en la UI
para que los colegas puedan verificarse entre sí.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from nacl.exceptions import BadSignatureError
from nacl.signing import SigningKey, VerifyKey


def fingerprint(public_key_hex: str) -> str:
    """Huella corta legible: 'AB12-CD34-EF56-7890'."""
    digest = hashlib.sha256(bytes.fromhex(public_key_hex)).hexdigest()[:16].upper()
    return "-".join(digest[i : i + 4] for i in range(0, 16, 4))


def verify(public_key_hex: str, message: bytes, signature: bytes) -> bool:
    try:
        VerifyKey(bytes.fromhex(public_key_hex)).verify(message, signature)
        return True
    except (BadSignatureError, ValueError):
        return False


@dataclass
class Identity:
    signing_key: SigningKey

    @property
    def public_key(self) -> str:
        return self.signing_key.verify_key.encode().hex()

    @property
    def peer_id(self) -> str:
        return self.public_key

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.public_key)

    def sign(self, message: bytes) -> bytes:
        return self.signing_key.sign(message).signature

    @classmethod
    def generate(cls) -> Identity:
        return cls(SigningKey.generate())

    @classmethod
    def load_or_create(cls, path: Path) -> Identity:
        if path.exists():
            return cls(SigningKey(path.read_bytes()))
        ident = cls.generate()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(ident.signing_key.encode())
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        tmp.replace(path)
        return ident

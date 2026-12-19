import re

from app.core.identity import Identity, fingerprint, verify


def test_sign_and_verify():
    ident = Identity.generate()
    sig = ident.sign(b"hola")
    assert verify(ident.public_key, b"hola", sig)
    assert not verify(ident.public_key, b"adios", sig)
    assert not verify(Identity.generate().public_key, b"hola", sig)


def test_verify_rejects_garbage_key():
    assert not verify("zz", b"x", b"\x00" * 64)


def test_persistence(tmp_path):
    path = tmp_path / "id.key"
    a = Identity.load_or_create(path)
    b = Identity.load_or_create(path)
    assert a.peer_id == b.peer_id


def test_fingerprint_format():
    fp = fingerprint(Identity.generate().public_key)
    assert re.fullmatch(r"[0-9A-F]{4}(-[0-9A-F]{4}){3}", fp)

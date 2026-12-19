import pytest

from app.core.session import EphemeralKey, SessionError


def pair():
    a, b = EphemeralKey(), EphemeralKey()
    return a.derive(b.public, initiator=True), b.derive(a.public, initiator=False)


def test_roundtrip_both_directions():
    sa, sb = pair()
    assert sb.decrypt(sa.encrypt(b"hola")) == b"hola"
    assert sa.decrypt(sb.encrypt(b"que tal")) == b"que tal"


def test_ciphertext_hides_plaintext():
    sa, _ = pair()
    assert b"secreto" not in sa.encrypt(b"secreto")


def test_tampering_detected():
    sa, sb = pair()
    ct = bytearray(sa.encrypt(b"hola"))
    ct[-1] ^= 1
    with pytest.raises(SessionError):
        sb.decrypt(bytes(ct))


def test_replay_and_reorder_rejected():
    sa, sb = pair()
    c1, c2 = sa.encrypt(b"1"), sa.encrypt(b"2")
    with pytest.raises(SessionError):
        sb.decrypt(c2)  # fuera de orden
    sa2, sb2 = pair()
    c = sa2.encrypt(b"x")
    sb2.decrypt(c)
    with pytest.raises(SessionError):
        sb2.decrypt(c)  # repetido


def test_reflection_rejected():
    sa, _ = pair()
    with pytest.raises(SessionError):
        sa.decrypt(sa.encrypt(b"eco"))  # claves distintas por dirección


def test_third_party_cannot_decrypt():
    sa, _ = pair()
    _, sx = pair()
    with pytest.raises(SessionError):
        sx.decrypt(sa.encrypt(b"hola"))

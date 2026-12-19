import msgpack

from app.core import protocol
from app.core.discovery import Discovery
from app.core.identity import Identity


def make(found, gone):
    return Discovery(Identity.generate(), "Yo", 5000, found.append, gone.append,
                     use_mdns=False, use_broadcast=False)


def packet(ident: Identity, body: dict, sign_with: Identity | None = None) -> bytes:
    raw = protocol.pack(dict(body, id=ident.peer_id))
    sig = (sign_with or ident).sign(raw)
    return msgpack.packb({"b": raw, "s": sig}, use_bin_type=True)


def test_signed_announce_accepted_and_bye_removes():
    found, gone = [], []
    d = make(found, gone)
    other = Identity.generate()
    d._handle_bcast(packet(other, {"t": "announce", "name": "Beto", "port": 1234, "status": "online"}), "10.0.0.5")
    assert len(found) == 1 and found[0].name == "Beto" and found[0].addresses == ["10.0.0.5"]
    d._handle_bcast(packet(other, {"t": "bye"}), "10.0.0.5")
    assert gone == [other.peer_id]


def test_forged_announce_rejected():
    found, gone = [], []
    d = make(found, gone)
    victim, attacker = Identity.generate(), Identity.generate()
    d._handle_bcast(packet(victim, {"t": "announce", "name": "X", "port": 1}, sign_with=attacker), "10.0.0.6")
    assert found == []


def test_own_announce_ignored_and_garbage_ignored():
    found, gone = [], []
    d = make(found, gone)
    d._handle_bcast(packet(d.identity, {"t": "announce", "name": "Yo", "port": 1}), "127.0.0.1")
    d._handle_bcast(b"basura", "1.2.3.4")
    assert found == []


async def test_mdns_update_after_register():
    """Regresión: cambiar estado/nombre rompía la actualización mDNS."""
    found, gone = [], []
    d = Discovery(Identity.generate(), "Yo", 5000, found.append, gone.append, use_broadcast=False)
    await d.start()
    try:
        assert d._azc is not None, "mDNS no arrancó"
        await d.update(status="away", name="Otro nombre")
        assert d._info.properties[b"status"] == b"away"
        assert d._info.properties[b"name"] == "Otro nombre".encode()
    finally:
        await d.stop()

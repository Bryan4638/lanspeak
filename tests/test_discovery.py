import asyncio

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


# ------------------------------------------------ anuncios directos y cambios de red
class FakeSock:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))

    def close(self):
        pass


def test_newcomer_gets_a_direct_reply_once():
    """Quien acaba de aparecer recibe nuestro anuncio directamente (no hay que
    esperar al siguiente turno ni depender de que el broadcast le llegue)."""
    found, gone = [], []
    d = make(found, gone)
    d._sock, d._running = FakeSock(), True
    other = Identity.generate()
    ann = packet(other, {"t": "announce", "name": "Beto", "port": 1234, "status": "online"})
    d._handle_bcast(ann, "10.0.0.5")
    assert [addr for _, addr in d._sock.sent] == [("10.0.0.5", d._bcast_port)]
    reply = protocol.unpack(msgpack.unpackb(d._sock.sent[0][0], raw=False)["b"])
    assert reply["t"] == "announce" and reply["id"] == d.identity.peer_id
    d._handle_bcast(ann, "10.0.0.5")            # ya conocido: no se contesta otra vez (sin eco)
    assert len(d._sock.sent) == 1


def test_known_hosts_get_direct_announces(monkeypatch):
    from app.core import netutil
    monkeypatch.setattr(netutil, "local_ipv4_addresses", lambda: ["192.168.1.10"])
    found, gone = [], []
    d = make(found, gone)
    d._sock, d._running = FakeSock(), True
    seen = Identity.generate()
    d._handle_bcast(packet(seen, {"t": "announce", "name": "Ya visto", "port": 1}), "192.168.1.20")
    d._sock.sent.clear()
    d.known_hosts = lambda: ["192.168.1.20",   # ya lo vemos
                             "192.168.1.30",   # conocido y ahora no visible -> sí
                             "192.168.1.10",   # yo mismo
                             "8.8.8.8",        # fuera de una red local
                             "", "basura"]
    d._send_known()
    assert [addr for _, addr in d._sock.sent] == [("192.168.1.30", d._bcast_port)]


async def test_network_change_restarts_mdns_and_notifies(monkeypatch):
    """Regresión: al arrancar sin red (o cambiar de red) mDNS se quedaba atado a las
    interfaces del arranque y ya no se encontraba a nadie hasta reiniciar."""
    from app.core import discovery as disc
    monkeypatch.setattr(disc, "NET_CHECK_INTERVAL", 0.05)
    addrs = ["127.0.0.1"]                       # arranca sin red
    monkeypatch.setattr(Discovery, "_local_addrs", staticmethod(lambda: list(addrs)))
    found, gone, changes = [], [], []
    d = Discovery(Identity.generate(), "Yo", 5000, found.append, gone.append, use_broadcast=False)
    d.on_network_change = lambda: changes.append(1)
    await d.start()
    try:
        first = d._azc
        assert first is not None
        stale = Identity.generate().peer_id     # alguien visto por mDNS antes del cambio
        d._upsert(stale, "Viejo", 1, "online", ["10.0.0.9"], mdns=True)
        await asyncio.sleep(0.2)
        assert d._azc is first and changes == []        # sin cambios no se toca nada
        addrs[:] = ["192.168.1.10"]             # se conecta la wifi
        for _ in range(200):
            if changes and d._azc is not None and d._azc is not first:
                break
            await asyncio.sleep(0.05)
        assert changes == [1]
        assert d._azc is not None and d._azc is not first
        assert gone == [stale]                  # lo visto por la red anterior se olvida
    finally:
        await d.stop()

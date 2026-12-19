"""Dos PeerManager reales hablando por TCP en localhost."""

import asyncio

import pytest

from app.core.discovery import DiscoveredPeer
from app.core.identity import Identity
from app.core.peers import PeerManager


async def wait_for(cond, timeout=5.0):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("timeout esperando condición")
        await asyncio.sleep(0.02)


@pytest.fixture
async def pair():
    a = PeerManager(Identity.generate(), "Ana", host="127.0.0.1")
    b = PeerManager(Identity.generate(), "Beto", host="127.0.0.1")
    await a.start()
    await b.start()
    yield a, b
    await a.stop()
    await b.stop()


def announce(target: PeerManager, other: PeerManager) -> None:
    target.peer_discovered(DiscoveredPeer(other.identity.peer_id, other.name, other.port,
                                          other.status, ["127.0.0.1"], mdns=True))


async def test_discovery_leads_to_authenticated_connection(pair):
    a, b = pair
    announce(a, b)
    announce(b, a)
    await wait_for(lambda: a.identity.peer_id in b.connections and b.identity.peer_id in a.connections)
    # Solo una conexión TCP (la abre el id menor)
    outgoing = [c.outgoing for c in (a.connections[b.identity.peer_id], b.connections[a.identity.peer_id])]
    assert sorted(outgoing) == [False, True]
    assert a.peers[b.identity.peer_id].name == "Beto"
    assert b.peers[a.identity.peer_id].connected


async def test_status_propagates(pair):
    a, b = pair
    announce(a, b)
    announce(b, a)
    await wait_for(lambda: a.identity.peer_id in b.connections and b.identity.peer_id in a.connections)
    await a.set_profile(name="Ana María", status="busy")
    await wait_for(lambda: b.peers[a.identity.peer_id].status == "busy")
    assert b.peers[a.identity.peer_id].name == "Ana María"


async def test_manual_connect(pair):
    a, b = pair
    a.connect_manual("127.0.0.1", b.port)
    await wait_for(lambda: b.identity.peer_id in a.connections)
    await wait_for(lambda: a.identity.peer_id in b.connections)


async def test_disconnect_detected(pair):
    a, b = pair
    removed = []
    b.on_remove(removed.append)
    a.connect_manual("127.0.0.1", b.port)
    await wait_for(lambda: a.identity.peer_id in b.connections)
    await a.stop()
    await wait_for(lambda: a.identity.peer_id not in b.connections)
    assert removed == [a.identity.peer_id]  # no descubierto y no manual en b => se quita


async def test_impostor_rejected(pair):
    """Un cliente que anuncia un id ajeno no supera el handshake."""
    a, b = pair
    impostor = PeerManager(b.identity.__class__.generate(), "Falso", host="127.0.0.1")
    await impostor.start()
    try:
        # a cree que en el puerto del impostor está b
        a.peer_discovered(DiscoveredPeer(b.identity.peer_id if a.identity.peer_id < b.identity.peer_id
                                         else "f" * 64, "Beto", impostor.port, "online", ["127.0.0.1"], mdns=True))
        await asyncio.sleep(0.5)
        assert not a.connections
    finally:
        await impostor.stop()

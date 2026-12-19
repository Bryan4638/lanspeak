"""Toques entre dos nodos reales: entrega, acuse, límite antinundación y sonido."""

import numpy as np
import pytest

from app.core import pokes as pokes_mod
from app.core.audio import SAMPLE_RATE
from app.core.audio.sounds import poke_sound
from app.core.identity import Identity
from app.core.peers import PeerManager
from app.core.pokes import PokeService
from tests.test_peers import wait_for


class P:
    def __init__(self, name):
        self.pm = PeerManager(Identity.generate(), name, host="127.0.0.1")
        self.pokes = PokeService(self.pm)
        self.got = []
        self.pokes.on_poke.append(lambda pid, name, text: self.got.append((pid, name, text)))

    @property
    def id(self):
        return self.pm.identity.peer_id


@pytest.fixture
async def pair():
    a, b = P("ana"), P("beto")
    await a.pm.start(); await b.pm.start()
    a.pm.connect_manual("127.0.0.1", b.pm.port)
    await wait_for(lambda: b.id in a.pm.connections and a.id in b.pm.connections)
    yield a, b
    await a.pm.stop(); await b.pm.stop()


async def test_poke_is_delivered_and_acked(pair):
    a, b = pair
    assert await a.pokes.send(b.id, "  ¿Tienes   un minuto?\n") == "ok"
    assert b.got == [(a.id, "ana", "¿Tienes un minuto?")]


async def test_empty_and_long_text(pair):
    a, b = pair
    assert await a.pokes.send(b.id, "") == "ok"
    assert b.got[-1][2] == ""
    b.pokes._last_rx.clear()
    assert await a.pokes.send(b.id, "x" * 500) == "ok"
    assert len(b.got[-1][2]) == pokes_mod.MAX_TEXT


async def test_flood_is_ignored(pair):
    a, b = pair
    assert await a.pokes.send(b.id, "uno") == "ok"
    assert await a.pokes.send(b.id, "dos") == "ignored"
    assert [t for *_, t in b.got] == ["uno"]
    # Beto sí puede contestar a Ana enseguida (el límite es por remitente)
    assert await b.pokes.send(a.id, "voy") == "ok"


async def test_offline_peer(pair):
    a, _ = pair
    assert await a.pokes.send("f" * 64, "hola") == "offline"


async def test_malformed_poke_ignored(pair):
    a, b = pair
    await a.pm.send(b.id, {"t": pokes_mod.POKE, "id": 5, "text": ["x"]})
    assert await a.pokes.send(b.id, "válido") == "ok"
    assert [t for *_, t in b.got] == ["válido"]


def test_poke_sound():
    s = poke_sound()
    assert s.dtype == np.float32 and 0.8 * SAMPLE_RATE < s.size < 1.2 * SAMPLE_RATE
    assert 0.25 < np.max(np.abs(s)) <= 0.33          # volumen moderado, sin saturar
    assert abs(s[0]) < 0.01 and np.max(np.abs(s[-480:])) < 0.02  # sin chasquidos al principio/final

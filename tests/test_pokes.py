"""Toques entre dos nodos reales: entrega, acuse, límite antinundación y sonido."""

import numpy as np
import pytest

from app.core import pokes as pokes_mod
from app.core.audio import SAMPLE_RATE
from app.core.audio.sounds import SOUNDS, poke_sound
from app.core.chat import ChatService
from app.core.identity import Identity
from app.core.peers import PeerManager
from app.core.pokes import PokeService
from app.storage.db import Database
from tests.test_peers import wait_for


class P:
    def __init__(self, name, tmp_path=None):
        self.pm = PeerManager(Identity.generate(), name, host="127.0.0.1")
        self.chat = ChatService(self.pm, Database(tmp_path / f"{name}.db")) if tmp_path else None
        self.pokes = PokeService(self.pm, self.chat)
        self.got = []
        self.pokes.on_poke.append(lambda pid, name, text: self.got.append((pid, name, text)))

    @property
    def id(self):
        return self.pm.identity.peer_id


@pytest.fixture
async def pair(tmp_path):
    a, b = P("ana", tmp_path), P("beto", tmp_path)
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


async def test_pokes_are_kept_in_chat_history(pair):
    a, b = pair
    assert await a.pokes.send(b.id, "¿Comemos?") == "ok"
    await wait_for(lambda: b.chat.history(a.id))
    sent, got = a.chat.history(b.id)[-1], b.chat.history(a.id)[-1]
    assert (sent.kind, sent.outgoing, sent.text) == ("poke", True, "¿Comemos?")
    assert (got.kind, got.outgoing, got.text, got.mid) == ("poke", False, "¿Comemos?", sent.mid)
    # Cuentan como no leídos y el «leído» vuelve al que lo envió
    assert b.chat.unread_counts() == {a.id: 1}
    await b.chat.mark_read(a.id)
    await wait_for(lambda: a.chat.history(b.id)[-1].status == "read")
    # Un toque ignorado (antispam) no deja rastro en ningún chat
    assert await a.pokes.send(b.id, "otra vez") == "ignored"
    assert len(a.chat.history(b.id)) == len(b.chat.history(a.id)) == 1
    # Los toques no se reenvían como mensajes pendientes al reconectar
    assert a.chat.db.pending_messages(b.id) == []


async def test_muted_peer_poke_goes_only_to_chat(pair):
    a, b = pair
    b.pokes.is_muted = lambda pid: pid == a.id
    assert await a.pokes.send(b.id, "psst") == "ok"
    await wait_for(lambda: b.chat.history(a.id))
    assert b.got == [] and b.chat.history(a.id)[-1].text == "psst"


def test_all_sounds_are_clean():
    for name, fn in SOUNDS.items():
        s = fn()
        assert s.dtype == np.float32 and s.ndim == 1 and s.size > 0.1 * SAMPLE_RATE, name
        assert np.max(np.abs(s)) <= 0.33, name             # sin saturar y por debajo de la voz
        assert abs(s[0]) < 0.02 and abs(s[-1]) < 0.01, name  # sin chasquido al empezar/terminar (bucle)

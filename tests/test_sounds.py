"""Cuándo suena cada cosa: tono de llamada, sala, silenciar colegas, ajustes."""

import time
from types import SimpleNamespace

import pytest

from app.core.voice import Call
from app.ui.bridges import sounds_bridge as sb
from app.ui.bridges.sounds_bridge import SoundsBridge


class MemDB:
    def __init__(self):
        self.d = {}

    def get(self, k, default=None):
        return self.d.get(k, default)

    def set(self, k, v):
        self.d[k] = v


class FakePlayer:
    def __init__(self):
        self.volume, self.device, self.log, self.loops = 0.8, None, [], []

    def play(self, samples):
        self.log.append(next(n for n, f in sb.S.SOUNDS.items() if f() is samples))

    def loop(self, samples):
        name = next(n for n, f in sb.S.SOUNDS.items() if f() is samples)
        h = SimpleNamespace(name=name, stopped=False)
        h.stop = lambda: setattr(h, "stopped", True)
        self.loops.append(h)
        return h


class FakeRooms:
    def __init__(self):
        self.my_room, self.on_changed, self.m = None, [], set()

    def members(self, rid):
        return sorted(self.m | {"me"})


@pytest.fixture
def env():
    db = MemDB()
    node = SimpleNamespace(
        db=db, identity=SimpleNamespace(peer_id="me"), pokes=SimpleNamespace(is_muted=None),
        voice=SimpleNamespace(on_call=[], deafened=False, call=None, settings=SimpleNamespace(output_device=None)),
        rooms=FakeRooms())
    s = SoundsBridge(node)
    s.player = FakePlayer()
    return s, node


def test_incoming_call_rings_until_answered(env):
    s, node = env
    call = Call(cid="c", peer_id="beto", outgoing=False, key=b"")
    node.voice.call = call
    s._call_changed(call)
    ring = s.player.loops[-1]
    assert ring.name == "ring" and not ring.stopped
    call.state = "active"
    s._call_changed(call)
    assert ring.stopped and s.player.log == ["connected"]
    s._call_changed(None)
    assert s.player.log == ["connected", "hangup"]


def test_outgoing_ringback_and_missed_call_is_silent_on_end(env):
    s, node = env
    call = Call(cid="c", peer_id="beto", outgoing=True, key=b"")
    s._call_changed(call)
    assert s.player.loops[-1].name == "ringback"
    s._call_changed(None)  # no contestó: sin sonido de colgar
    assert s.player.loops[-1].stopped and s.player.log == []


def test_muted_peer_does_not_ring(env):
    s, node = env
    s.setMuted("beto", True)
    assert node.pokes.is_muted("beto") and node.db.get("muted_peers") == '["beto"]'
    s._call_changed(Call(cid="c", peer_id="beto", outgoing=False, key=b""))
    assert s.player.loops == []
    s.message("beto")
    s.poke("beto")
    assert s.player.log == []
    s.message("carla")
    assert s.player.log == ["message"]
    # Silenciar mientras suena corta el tono
    s.setMuted("beto", False)
    call = Call(cid="d", peer_id="beto", outgoing=False, key=b"")
    node.voice.call = call
    s._call_changed(call)
    s.setMuted("beto", True)
    assert s.player.loops[-1].stopped


def test_mutes_persist(env):
    s, node = env
    s.setMuted("beto", True)
    again = SoundsBridge(node)
    assert again.is_muted("beto") and not again.is_muted("carla")


def test_room_join_leave_with_grace(env, monkeypatch):
    s, node = env
    r = node.rooms
    r.my_room, r.m = "lobby", {"ana"}
    s._check_room()
    assert s.player.log == ["connected"]       # entro yo
    r.m = {"ana", "beto"}
    s._check_room()                           # presencia inicial llegando: sin ruido
    assert s.player.log == ["connected"]
    s._grace_until = time.monotonic() - 1
    r.m = {"ana", "beto", "carla"}
    s._check_room()
    r.m = {"ana", "carla"}
    s._check_room()
    assert s.player.log == ["connected", "join", "leave"]
    r.my_room = None
    s._check_room()
    assert s.player.log[-1] == "hangup"


def test_settings_and_deafen(env):
    s, node = env
    s.setCategory("messages", False)
    s.message("beto")
    assert s.player.log == []
    s.setCategory("messages", True)
    node.voice.deafened = True
    s.message("beto")
    s._call_changed(Call(cid="c", peer_id="beto", outgoing=False, key=b""))
    assert s.player.log == [] and s.player.loops[-1].name == "ring"  # ensordecido: solo el tono
    node.voice.deafened = False
    s.setEnabled(False)
    assert s.player.loops[-1].stopped
    s.message("beto")
    assert s.player.log == []
    s.setVolume(1.7)
    assert s.volume == 1.0 and node.db.get("sounds.volume") == "1.00"

"""Salas con tres nodos reales: sincronización, presencia, chat, voz y moderación."""

import asyncio

import pytest

from app.core.identity import Identity
from app.core.peers import PeerManager
from app.core.room_voice import RoomVoice
from app.core.rooms import LOBBY_ID, RoomError, RoomsService
from app.core.voice import CallManager
from app.storage.db import Database
from tests.test_audio import tone
from tests.test_peers import wait_for
from tests.test_voice import FakeAudio


class Node:
    def __init__(self, name, tmp_path):
        self.pm = PeerManager(Identity.generate(), name, host="127.0.0.1")
        self.db = Database(tmp_path / f"{name}.db")
        self.calls = CallManager(self.pm, audio_factory=FakeAudio)
        self.rooms = RoomsService(self.pm.identity, self.pm, self.db)
        self.voice = RoomVoice(self.rooms, self.calls)
        self.calls.is_busy = lambda: self.rooms.my_room is not None
        self.rooms.is_busy = lambda: self.calls.call is not None
        self.msgs, self.left, self.speaking = [], [], []
        self.rooms.on_message.append(lambda m: self.msgs.append(m))
        self.rooms.on_left.append(lambda r, why: self.left.append(why))
        self.voice.on_speaking.append(lambda p, v: self.speaking.append((p, v)))

    @property
    def id(self):
        return self.pm.identity.peer_id


async def link(a, b):
    a.pm.connect_manual("127.0.0.1", b.pm.port)
    await wait_for(lambda: b.id in a.pm.connections and a.id in b.pm.connections)


@pytest.fixture
async def trio(tmp_path):
    nodes = [Node(n, tmp_path) for n in ("ana", "beto", "carla")]
    for n in nodes:
        await n.pm.start()
    a, b, c = nodes
    await link(a, b)
    await link(a, c)
    await link(b, c)
    yield nodes
    for n in nodes:
        await n.rooms.leave()
        await n.pm.stop()


async def test_room_replicates_to_everyone(trio):
    a, b, c = trio
    rid = await a.rooms.create_room("Juegos", topic="Viernes")
    await wait_for(lambda: all(n.rooms.state.alive(rid) for n in trio))
    assert b.rooms.state.alive(rid).owner == a.id
    with pytest.raises(RoomError):
        await b.rooms.update_room(rid, name="Mía")  # sin permisos


async def test_late_joiner_gets_full_state(trio, tmp_path):
    a, b, c = trio
    rid = await a.rooms.create_room("Juegos")
    await a.rooms.set_admin(rid, b.id, True)
    d = Node("dani", tmp_path)
    await d.pm.start()
    try:
        await link(d, c)  # solo conoce a Carla
        await wait_for(lambda: d.rooms.state.alive(rid) and b.id in d.rooms.state.alive(rid).admins)
    finally:
        await d.pm.stop()


async def test_presence_chat_and_privacy(trio):
    a, b, c = trio
    rid = await a.rooms.create_room("Juegos")
    await wait_for(lambda: b.rooms.state.alive(rid))
    await a.rooms.join(rid)
    await b.rooms.join(rid)
    await wait_for(lambda: set(c.rooms.members(rid)) == {a.id, b.id})  # Carla ve quién está

    await a.rooms.send_message("¿Listos?")
    await wait_for(lambda: [m.text for m in b.msgs] == ["¿Listos?"])
    await asyncio.sleep(0.2)
    assert c.msgs == []  # Carla no está en la sala: no recibe nada
    assert b.msgs[0].sender_name == "ana"

    await b.rooms.leave()
    await wait_for(lambda: c.rooms.members(rid) == [a.id])


async def test_password_room(trio):
    a, b, c = trio
    rid = await a.rooms.create_room("Secreta", password="hunter2")
    await wait_for(lambda: b.rooms.state.alive(rid))
    assert not a.rooms.needs_password(rid)  # el creador la recuerda
    assert b.rooms.needs_password(rid)
    with pytest.raises(RoomError, match="incorrecta"):
        await b.rooms.join(rid, "mala")
    await b.rooms.join(rid, "hunter2")
    await a.rooms.join(rid)
    assert not b.rooms.needs_password(rid)  # recordada

    # Carla "se cuela" anunciando presencia sin contraseña: no puede leer el chat
    await c.pm.broadcast({"t": "presence", "room": rid, "udp": 0})
    c.rooms.my_room = rid
    c.rooms.my_key = b"\x00" * 32
    await a.rooms.send_message("solo para quien sepa la clave")
    await wait_for(lambda: b.msgs)
    await asyncio.sleep(0.2)
    assert c.msgs == []


async def test_kick_and_ban(trio):
    a, b, c = trio
    rid = await a.rooms.create_room("Juegos")
    await wait_for(lambda: c.rooms.state.alive(rid))
    await c.rooms.join(rid)
    await a.rooms.join(rid)
    await wait_for(lambda: c.id in a.rooms.members(rid))

    await a.rooms.kick(c.id)
    await wait_for(lambda: c.left == ["kicked"])
    assert c.rooms.my_room is None

    await c.rooms.join(rid)
    await a.rooms.set_banned(rid, c.id, True)
    await wait_for(lambda: "banned" in c.left or "kicked" in c.left[1:])
    with pytest.raises(RoomError, match="vetado"):
        await c.rooms.join(rid)

    # Beto no puede expulsar a nadie (no es admin)
    await b.rooms.join(rid)
    with pytest.raises(RoomError):
        await b.rooms.kick(a.id)


async def test_full_room(trio):
    a, b, c = trio
    rid = await a.rooms.create_room("Dúo", max_users=2)
    await wait_for(lambda: c.rooms.state.alive(rid))
    await a.rooms.join(rid)
    await b.rooms.join(rid)
    await wait_for(lambda: len(c.rooms.members(rid)) == 2)
    with pytest.raises(RoomError, match="llena"):
        await c.rooms.join(rid)


async def test_group_voice_mesh(trio):
    a, b, c = trio
    for n in trio:
        await n.rooms.join(LOBBY_ID)
    await wait_for(lambda: all(len(n.rooms.voice_endpoints()) == 2 for n in trio))

    for i in range(10):
        a.voice._audio.on_capture(tone(phase=i * 960))
    await wait_for(lambda: b.voice.rx_packets >= 10 and c.voice.rx_packets >= 10)
    assert a.voice.tx_packets == 10
    assert (a.id, True) in b.speaking and (a.id, True) in c.speaking
    heard = [b.voice._pull() for _ in range(10)]
    assert any(abs(f).max() > 1000 for f in heard)

    # Mezcla: Beto y Carla hablan a la vez, Ana oye a ambos
    for i in range(10):
        b.voice._audio.on_capture(tone(freq=300, phase=i * 960))
        c.voice._audio.on_capture(tone(freq=600, phase=i * 960))
    await wait_for(lambda: len(a.voice.speaking()) == 2)


async def test_room_and_private_call_are_exclusive(trio):
    a, b, c = trio
    await a.rooms.join(LOBBY_ID)
    errors = []
    a.calls.on_error.append(errors.append)
    assert not await a.calls.start_call(b.id)
    assert errors
    # Beto llama a Ana, que está en una sala: le da "ocupado"
    ended = []
    b.calls.on_ended.append(lambda p, r: ended.append(r))
    await b.calls.start_call(a.id)
    await wait_for(lambda: ended == ["busy"])


async def test_deleting_room_kicks_members(trio):
    a, b, c = trio
    rid = await a.rooms.create_room("Temporal")
    await wait_for(lambda: b.rooms.state.alive(rid))
    await b.rooms.join(rid)
    await a.rooms.delete_room(rid)
    await wait_for(lambda: b.left == ["deleted"])

"""Chat de extremo a extremo con dos nodos reales en localhost."""

import asyncio

import pytest

from app.core.chat import ChatService
from app.core.identity import Identity
from app.core.peers import PeerManager
from app.storage.db import Database
from tests.test_peers import wait_for


class Side:
    def __init__(self, name, tmp_path):
        self.pm = PeerManager(Identity.generate(), name, host="127.0.0.1")
        self.db = Database(tmp_path / f"{name}.db")
        self.chat = ChatService(self.pm, self.db)
        self.received, self.statuses, self.typing = [], [], []
        self.chat.on_message.append(lambda m: self.received.append(m) if not m.outgoing else None)
        self.chat.on_status.append(lambda p, mid, st: self.statuses.append((mid, st)))
        self.chat.on_typing.append(self.typing.append)

    @property
    def id(self):
        return self.pm.identity.peer_id


@pytest.fixture
async def ab(tmp_path):
    a, b = Side("ana", tmp_path), Side("beto", tmp_path)
    await a.pm.start()
    await b.pm.start()
    yield a, b
    await a.pm.stop()
    await b.pm.stop()


async def connect(a, b):
    a.pm.connect_manual("127.0.0.1", b.pm.port)
    await wait_for(lambda: b.id in a.pm.connections and a.id in b.pm.connections)


async def test_send_deliver_read(ab):
    a, b = ab
    await connect(a, b)
    msg = await a.chat.send_text(b.id, "  hola Beto  ")
    await wait_for(lambda: b.received)
    assert b.received[0].text == "hola Beto"
    await wait_for(lambda: (msg.mid, "delivered") in a.statuses)
    assert b.chat.unread_counts() == {a.id: 1}

    assert await b.chat.mark_read(a.id) == 1
    await wait_for(lambda: (msg.mid, "read") in a.statuses)
    assert b.chat.unread_counts() == {}
    assert [m.status for m in a.chat.history(b.id)] == ["read"]


async def test_offline_message_sent_on_reconnect(ab):
    a, b = ab
    msg = await a.chat.send_text(b.id, "¿estás?")
    assert msg.status == "pending"
    await connect(a, b)
    await wait_for(lambda: b.received)
    assert b.received[0].mid == msg.mid
    await wait_for(lambda: a.chat.history(b.id)[0].status == "delivered")


async def test_duplicates_ignored(ab):
    a, b = ab
    await connect(a, b)
    payload = {"t": "chat", "mid": "abc123", "ts": 0.0, "text": "uno"}
    await a.pm.send(b.id, payload)
    await a.pm.send(b.id, payload)
    await asyncio.sleep(0.3)
    assert len(b.received) == 1
    assert len(b.chat.history(a.id)) == 1


async def test_typing_throttled(ab):
    a, b = ab
    await connect(a, b)
    for _ in range(5):
        await a.chat.notify_typing(b.id)
    await wait_for(lambda: b.typing)
    await asyncio.sleep(0.2)
    assert b.typing == [a.id]


async def test_peer_cannot_forge_status_of_others(ab):
    """Un peer no puede marcar como leído un mensaje enviado a otra persona."""
    a, b = ab
    await connect(a, b)
    a.db.add_message("m-otro", "otro-peer", True, "x", 0.0, "sent")
    await b.pm.send(a.id, {"t": "chat_read", "mids": ["m-otro"]})
    await asyncio.sleep(0.3)
    assert a.chat.history("otro-peer")[0].status == "sent"

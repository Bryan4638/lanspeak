"""Confirmaciones por persona: entregado / visto / descargado, con hora (salas y privados)."""

import asyncio
import time

from app.core.rooms import ROOM_ACK
from app.ui.bridges.messages_model import receipt_state, when_label
from tests.test_chat import ab, connect  # noqa: F401  (fixture)
from tests.test_rooms import trio  # noqa: F401  (fixture)
from tests.test_peers import wait_for


async def test_room_delivered_and_read_per_member(trio):  # noqa: F811
    a, b, c = trio
    rid = await a.rooms.create_room("Juegos")
    await wait_for(lambda: b.rooms.state.alive(rid) and c.rooms.state.alive(rid))
    for n in (a, b, c):
        await n.rooms.join(rid)
    await wait_for(lambda: set(a.rooms.members(rid)) == {a.id, b.id, c.id})
    changed = []
    a.rooms.on_receipt.append(changed.append)

    m = await a.rooms.send_message("¿Partida?")
    assert a.db.receipt_counts(m.mid) == (2, 0, 0)      # destinatarios anotados al enviar
    await wait_for(lambda: a.db.receipt_counts(m.mid) == (2, 2, 0))
    assert receipt_state(a.db.receipt_counts(m.mid)) == "delivered"

    assert b.rooms.mark_read() == 1
    await wait_for(lambda: a.db.receipt_counts(m.mid) == (2, 2, 1))
    assert b.rooms.mark_read() == 0                       # no se repite
    c.rooms.mark_read()
    await wait_for(lambda: receipt_state(a.db.receipt_counts(m.mid)) == "read")
    rows = {r["peer_id"]: r for r in a.db.receipts(m.mid)}
    assert rows[b.id]["read"] >= rows[b.id]["delivered"] > time.time() - 30
    assert m.mid in changed


async def test_room_read_receipts_can_be_disabled(trio):  # noqa: F811
    a, b, c = trio
    rid = await a.rooms.create_room("Privada")
    await wait_for(lambda: b.rooms.state.alive(rid))
    await a.rooms.join(rid)
    await b.rooms.join(rid)
    await wait_for(lambda: set(a.rooms.members(rid)) == {a.id, b.id})
    b.rooms.send_read_receipts = False
    m = await a.rooms.send_message("hola")
    await wait_for(lambda: a.db.receipt_counts(m.mid) == (1, 1, 0))  # entregado sí
    b.rooms.mark_read()
    await asyncio.sleep(0.8)
    assert a.db.receipt_counts(m.mid) == (1, 1, 0)                   # visto no


async def test_room_ack_cannot_be_forged(trio):  # noqa: F811
    a, b, c = trio
    rid = await a.rooms.create_room("Sala")
    await wait_for(lambda: b.rooms.state.alive(rid))
    await a.rooms.join(rid)
    await b.rooms.join(rid)
    await wait_for(lambda: set(b.rooms.members(rid)) == {a.id, b.id})
    m = await b.rooms.send_message("mensaje de Beto")
    await wait_for(lambda: any(x.mid == m.mid for x in a.msgs))
    # Carla intenta marcar como visto un mensaje que no es de Ana ante Ana: se ignora
    a.rooms._rx_ack(c.id, {"t": ROOM_ACK, "room": rid, "state": "read", "mids": [m.mid]})
    assert a.db.receipts(m.mid) == []
    a.rooms._rx_ack(c.id, {"t": ROOM_ACK, "room": rid, "state": "visto", "mids": "x"})  # basura


async def test_private_receipts_have_times(ab):  # noqa: F811
    a, b = ab
    await connect(a, b)
    m = await a.chat.send_text(b.id, "hola")
    await wait_for(lambda: (a.db.receipts(m.mid) or [{}])[0].get("delivered"))
    await b.chat.mark_read(a.id)
    await wait_for(lambda: a.db.receipts(m.mid)[0]["read"])
    # privacidad: sin confirmación de lectura
    b.chat.send_read_receipts = False
    m2 = await a.chat.send_text(b.id, "¿estás?")
    await wait_for(lambda: (a.db.receipts(m2.mid) or [{}])[0].get("delivered"))
    await b.chat.mark_read(a.id)
    await asyncio.sleep(0.4)
    assert a.db.receipts(m2.mid)[0]["read"] is None


def test_labels():
    now = time.mktime((2026, 12, 20, 12, 0, 0, 0, 0, -1))
    assert when_label(now - 60, now) == "11:59"
    assert when_label(now - 86400, now).startswith("ayer ")
    assert when_label(now - 86400 * 10, now).startswith("10 dic")
    assert when_label(None) == ""
    assert receipt_state((0, 0, 0)) == "sent" and receipt_state((3, 2, 2)) == "sent"
    assert receipt_state((3, 3, 1)) == "delivered" and receipt_state((3, 3, 3)) == "read"

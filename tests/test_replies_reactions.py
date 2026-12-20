"""Responder y reaccionar a mensajes, en privado y en salas."""

import asyncio

from app.core.chat import ChatMessage, make_reply, parse_reply, valid_emoji
from app.storage.db import Database
from tests.test_chat import ab, connect  # noqa: F401  (fixture)
from tests.test_peers import wait_for
from tests.test_rooms import trio  # noqa: F401  (fixture)


async def test_private_reply(ab):  # noqa: F811
    a, b = ab
    await connect(a, b)
    q = await a.chat.send_text(b.id, "¿Vienes a comer hoy a las dos?")
    await wait_for(lambda: len(b.received) == 1)
    r = await b.chat.send_text(a.id, "Sí, allí estaré", reply_to=q.mid)
    assert r.reply == {"mid": q.mid, "by": a.id, "text": "¿Vienes a comer hoy a las dos?", "file": False}
    await wait_for(lambda: len(a.received) == 1)
    got = a.received[0]
    assert got.reply["mid"] == q.mid and got.reply["by"] == a.id  # cita de un mensaje mío
    # Persiste en la base de datos
    assert [m.reply for m in a.chat.history(b.id)][-1] == got.reply
    # Responder a un mensaje de otra conversación no cita nada
    other = await a.chat.send_text("otro-peer", "x")
    r2 = await a.chat.send_text(b.id, "hola", reply_to=other.mid)
    assert r2.reply is None


async def test_private_reactions_toggle(ab):  # noqa: F811
    a, b = ab
    await connect(a, b)
    seen = []
    a.chat.on_reaction.append(lambda p, mid: seen.append(mid))
    q = await a.chat.send_text(b.id, "Ya está el informe")
    await wait_for(lambda: len(b.received) == 1)
    assert await b.chat.react(a.id, q.mid, "👍") is True
    await wait_for(lambda: a.db.reactions(q.mid) == [("👍", b.id)])
    assert seen == [q.mid]
    await a.chat.react(b.id, q.mid, "👍")
    await wait_for(lambda: len(b.db.reactions(q.mid)) == 2)
    assert await b.chat.react(a.id, q.mid, "👍") is False  # pulsar otra vez la quita
    await wait_for(lambda: a.db.reactions(q.mid) == [("👍", a.id)])
    assert not await b.chat.react(a.id, q.mid, "hola")      # no es un emoji
    assert not await b.chat.react(a.id, "no-existe", "👍")


async def test_peer_cannot_react_to_foreign_messages(ab):  # noqa: F811
    a, b = ab
    await connect(a, b)
    a.db.add_message("ajeno", "carla", True, "privado con Carla", 0.0, "sent")
    await b.pm.send(a.id, {"t": "react", "mid": "ajeno", "emoji": "😂", "on": True})
    await asyncio.sleep(0.3)
    assert a.db.reactions("ajeno") == []


async def test_room_reply_and_reactions(trio):  # noqa: F811
    a, b, c = trio
    rid = await a.rooms.create_room("Equipo")
    await wait_for(lambda: b.rooms.state.alive(rid) and c.rooms.state.alive(rid))
    for n in (a, b):
        await n.rooms.join(rid)
    await wait_for(lambda: set(a.rooms.members(rid)) == {a.id, b.id} and set(b.rooms.members(rid)) == {a.id, b.id})
    q = await a.rooms.send_message("¿Desplegamos el viernes?")
    await wait_for(lambda: len(b.msgs) == 1)
    r = await b.rooms.send_message("Mejor el lunes", reply_to=q.mid)
    assert r.reply["by"] == a.id
    await wait_for(lambda: len(a.msgs) == 2)
    assert a.msgs[-1].reply == r.reply
    assert a.rooms.history(rid)[-1].reply == r.reply

    react_a = []
    a.rooms.on_reaction.append(react_a.append)
    assert await b.rooms.react(q.mid, "🎉")
    await wait_for(lambda: a.db.reactions(q.mid) == [("🎉", b.id)])
    assert react_a == [q.mid]
    await asyncio.sleep(0.2)
    assert c.db.reactions(q.mid) == []  # Carla no está en la sala


def test_helpers(tmp_path):
    r = make_reply("m1", "p1", "  línea\n  con   espacios  " + "x" * 300, None)
    assert r["text"].startswith("línea con espacios ") and len(r["text"]) == 140 and r["text"].endswith("…")
    assert parse_reply({"mid": "m", "by": "p", "text": "t"}) == {"mid": "m", "by": "p", "text": "t", "file": False}
    assert parse_reply({"mid": 5, "by": "p", "text": "t"}) is None
    assert parse_reply("no es json") is None
    assert valid_emoji("👍") and valid_emoji("❤️") and valid_emoji("🇪🇸")
    assert not valid_emoji("ok") and not valid_emoji("") and not valid_emoji("👍 👍") and not valid_emoji(5)
    db = Database(tmp_path / "x.db")  # migración sobre una base nueva: columnas presentes
    db.add_message("m", "p", False, "hola", 1.0, "received", reply=r)
    assert ChatMessage.from_row(db.message("m")).reply == parse_reply(r)


def test_group_reactions_and_reply_view():
    from app.ui.bridges.messages_model import group_reactions, reply_view
    names = {"b": "Beto", "c": "Carla"}.get
    chips = group_reactions([("👍", "b"), ("😂", "me"), ("👍", "me"), ("👍", "c")], "me", names)
    assert chips == [{"emoji": "👍", "count": 3, "mine": True, "names": "Beto, Tú, Carla"},
                     {"emoji": "😂", "count": 1, "mine": True, "names": "Tú"}]
    assert reply_view({"mid": "m", "by": "me", "text": "hola"}, "me", names)["author"] == "Tú"
    assert reply_view({"mid": "m", "by": "b", "text": "x", "file": True}, "me", names) == \
        {"mid": "m", "author": "Beto", "text": "x", "file": True}
    assert reply_view(None, "me", names) == {}

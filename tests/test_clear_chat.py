"""Vaciar un chat (privado o de sala) borra solo mi copia: los demás conservan la suya."""

import asyncio
from pathlib import Path

from app.core.files import CHUNK
from app.storage.db import Database
from tests.test_chat import ab as chat_ab, connect  # noqa: F401  (fixture)
from tests.test_files import ab as files_ab, make_file, sha  # noqa: F401  (fixture)
from tests.test_peers import wait_for
from tests.test_rooms import LOBBY_ID, trio  # noqa: F401  (fixture)


def count(db: Database, table: str) -> int:
    return db.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# ------------------------------------------------------------------ privado
async def test_clear_private_chat_is_local(chat_ab, tmp_path):
    a, b = chat_ab
    await connect(a, b)
    first = await a.chat.send_text(b.id, "hola")
    await a.chat.send_text(b.id, "¿comemos?")
    await wait_for(lambda: len(b.received) == 2)
    await b.chat.send_text(a.id, "vale")
    await wait_for(lambda: len(a.received) == 1)
    assert await b.chat.react(a.id, first.mid, "👍")
    await wait_for(lambda: a.db.reactions(first.mid))
    a.db.set_receipt(first.mid, b.id, "read", 1.0)
    assert a.chat.unread_counts() == {b.id: 1}

    cleared = []
    a.chat.on_cleared.append(cleared.append)
    n, fids = a.chat.clear(b.id)
    assert (n, fids) == (3, [])
    assert cleared == [b.id]
    assert a.chat.history(b.id) == []
    assert a.chat.unread_counts() == {}
    assert count(a.db, "reactions") == 0 and count(a.db, "receipts") == 0
    assert a.db.chat_peers() == []
    # Beto no se entera: conserva los tres mensajes
    await asyncio.sleep(0.2)
    assert [m.text for m in b.chat.history(a.id)] == ["hola", "¿comemos?", "vale"]

    # la conversación sigue funcionando
    await b.chat.send_text(a.id, "¿sigues ahí?")
    await wait_for(lambda: [m.text for m in a.chat.history(b.id)] == ["¿sigues ahí?"])
    assert a.chat.clear(b.id)[0] == 1
    assert a.chat.clear(b.id) == (0, [])   # vaciar un chat vacío no hace nada

    # y sigue vacío al reabrir la base de datos
    again = Database(tmp_path / "ana.db")
    assert again.messages(b.id) == []
    again.close()


async def test_clear_only_touches_that_chat(chat_ab):
    a, b = chat_ab
    a.db.add_message("m1", "otro-colega", False, "de otro", 1.0, "received")
    a.db.set_reaction("m1", "otro-colega", "🎉", True)
    a.db.add_room_message("r1", "sala", "otro-colega", "Otro", "en la sala", 1.0)
    await connect(a, b)
    await a.chat.send_text(b.id, "hola")
    assert a.chat.clear(b.id)[0] == 1
    assert [r[3] for r in a.db.messages("otro-colega")] == ["de otro"]
    assert a.db.reactions("m1") == [("🎉", "otro-colega")]
    assert len(a.db.room_messages("sala")) == 1


async def test_unsent_messages_are_not_sent_after_clearing(chat_ab):
    a, b = chat_ab
    await a.chat.send_text(b.id, "esto no debe llegar")   # Beto aún no está conectado
    a.chat.clear(b.id)
    await connect(a, b)
    await a.chat.send_text(b.id, "esto sí")
    await wait_for(lambda: b.received)
    await asyncio.sleep(0.2)
    assert [m.text for m in b.received] == ["esto sí"]


# -------------------------------------------------------------------- salas
async def test_clear_room_chat_is_local(trio):
    a, b, c = trio
    for n in trio:
        await n.rooms.join(LOBBY_ID)
    await wait_for(lambda: all(len(n.rooms.members(LOBBY_ID)) == 3 for n in trio))
    q = await a.rooms.send_message("¿Listos?")
    await b.rooms.send_message("Sí")
    await wait_for(lambda: all(len(n.rooms.history(LOBBY_ID)) == 2 for n in trio))
    assert await b.rooms.react(q.mid, "👍")
    await wait_for(lambda: a.db.reactions(q.mid))
    await wait_for(lambda: a.db.receipt_counts(q.mid)[1] == 2)   # entregado a los dos

    cleared = []
    a.rooms.on_cleared.append(cleared.append)
    n, fids = a.rooms.clear_chat(LOBBY_ID)
    assert (n, fids) == (2, []) and cleared == [LOBBY_ID]
    assert a.rooms.history(LOBBY_ID) == []
    assert count(a.db, "reactions") == 0 and count(a.db, "receipts") == 0
    assert len(b.rooms.history(LOBBY_ID)) == len(c.rooms.history(LOBBY_ID)) == 2

    # una confirmación tardía de un mensaje ya borrado no rompe nada ni lo resucita
    b.rooms.mark_read()
    await asyncio.sleep(0.6)
    assert a.rooms.history(LOBBY_ID) == [] and count(a.db, "receipts") == 0

    # el chat de la sala sigue funcionando
    await c.rooms.send_message("¿Y ahora?")
    await wait_for(lambda: [m.text for m in a.rooms.history(LOBBY_ID)] == ["¿Y ahora?"])
    assert a.rooms.clear_chat("otra-sala") == (0, [])
    assert len(a.rooms.history(LOBBY_ID)) == 1


# ----------------------------------------------------------------- archivos
async def test_forget_keeps_downloaded_file_on_disk(files_ab, tmp_path):
    a, b = files_ab
    src = make_file(tmp_path, "informe.pdf", 3 * CHUNK + 7)
    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers)
    b.files.accept(t.fid)
    rt = b.files.get(t.fid)
    await wait_for(lambda: rt.status == "completed" and t.status == "completed", timeout=10)

    assert await b.files.forget([t.fid, "no-existe"]) == 1
    assert b.files.get(t.fid) is None and b.db.files() == []
    assert sha(rt.path) == sha(src)            # lo descargado sigue en la carpeta de descargas
    assert await a.files.forget([t.fid]) == 1  # envío terminado: también se olvida
    assert src.exists() and a.db.files() == []


async def test_forget_stops_download_and_removes_part(files_ab, tmp_path, monkeypatch):
    from app.core import files as fmod
    a, b = files_ab
    src = make_file(tmp_path, "grande.iso", 12 * CHUNK + 5)
    real = fmod.protocol.read_raw

    async def slow(reader):
        await asyncio.sleep(0.03)
        return await real(reader)
    monkeypatch.setattr(fmod.protocol, "read_raw", slow)
    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers)
    b.files.accept(t.fid)
    rt = b.files.get(t.fid)
    await wait_for(lambda: rt.done >= 2 * CHUNK, timeout=10)
    part = Path(rt.path + ".part")
    assert part.exists()

    assert await b.files.forget([t.fid]) == 1
    assert not part.exists() and not Path(rt.path).exists()
    assert b.files.get(t.fid) is None and b.db.files() == []
    await asyncio.sleep(0.3)
    assert b.db.files() == []                  # la descarga parada no vuelve a guardarse
    assert t.status != "cancelled"             # al emisor no se le cancela nada


async def test_forget_keeps_offers_others_can_still_download(files_ab, tmp_path):
    """Vaciar mi chat no le quita el archivo a quien aún no lo ha descargado."""
    a, b = files_ab
    src = make_file(tmp_path, "fotos.zip", 2 * CHUNK)
    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers)

    assert await a.files.forget([t.fid]) == 0   # ofrecido y sin descargar: se sigue sirviendo
    b.files.accept(t.fid)
    rt = b.files.get(t.fid)
    await wait_for(lambda: rt.status == "completed", timeout=10)
    assert sha(rt.path) == sha(src)


async def test_forget_deletes_my_own_voice_recording(files_ab, tmp_path):
    a, b = files_ab
    voz = tmp_path / "voz"
    voz.mkdir()
    a.files.voice_dir = voz.resolve()
    rec = make_file(voz, "Mensaje de voz 1.ogg", 4000)
    fuera = make_file(tmp_path, "nota.ogg", 4000)          # un .ogg del usuario, fuera de la carpeta
    t1 = await a.files.send_file(b.id, str(rec), kind="voice")
    t2 = await a.files.send_file(b.id, str(fuera), kind="voice")
    await wait_for(lambda: all(b.files.get(t.fid) and b.files.get(t.fid).status == "completed" for t in (t1, t2)),
                   timeout=10)
    await wait_for(lambda: t1.status == t2.status == "completed")
    assert await a.files.forget([t1.fid, t2.fid]) == 2
    assert not rec.exists()        # mi grabación solo servía para ese mensaje
    assert fuera.exists()          # un archivo del usuario nunca se borra
    assert Path(b.files.get(t1.fid).path).exists()

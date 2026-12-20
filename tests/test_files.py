"""Transferencia de archivos entre nodos reales."""

import asyncio
import hashlib
import os
from pathlib import Path

import pytest

from app.core.files import CHUNK, FileService, safe_name, unique_path
from app.core.identity import Identity
from app.core.peers import PeerManager
from app.storage.db import Database
from tests.test_peers import wait_for


class Node:
    def __init__(self, name, tmp_path):
        self.pm = PeerManager(Identity.generate(), name, host="127.0.0.1")
        self.db = Database(tmp_path / f"{name}.db")
        self.dl = tmp_path / f"dl-{name}"
        self.files = FileService(self.pm, self.db, self.dl)
        self.chat_msgs = []
        self.files.add_chat_message = lambda *a: self.chat_msgs.append(a)
        self.room_msgs = []
        self.files.add_room_message = lambda *a: self.room_msgs.append(a)

    @property
    def id(self):
        return self.pm.identity.peer_id


async def link(a, b):
    a.pm.connect_manual("127.0.0.1", b.pm.port)
    await wait_for(lambda: b.id in a.pm.connections and a.id in b.pm.connections)


@pytest.fixture
async def ab(tmp_path):
    a, b = Node("ana", tmp_path), Node("beto", tmp_path)
    await a.pm.start()
    await b.pm.start()
    await link(a, b)
    yield a, b
    await a.files.close()
    await b.files.close()
    await a.pm.stop()
    await b.pm.stop()


def make_file(tmp_path, name, size):
    p = tmp_path / name
    p.write_bytes(os.urandom(size))
    return p


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


async def test_send_and_receive(ab, tmp_path):
    a, b = ab
    src = make_file(tmp_path, "informe.pdf", 3 * CHUNK + 1234)  # varios bloques
    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers)
    rt = b.files.get(t.fid)
    assert (rt.name, rt.size, rt.status) == ("informe.pdf", src.stat().st_size, "offered")
    assert b.chat_msgs == [(a.id, t.fid, "informe.pdf", False)]

    b.files.accept(t.fid)
    await wait_for(lambda: rt.status == "completed", timeout=10)
    assert sha(rt.path) == sha(src)
    assert Path(rt.path).parent == b.dl
    await wait_for(lambda: t.status == "completed")  # el emisor recibe confirmación


async def test_empty_file(ab, tmp_path):
    a, b = ab
    src = make_file(tmp_path, "vacio.txt", 0)
    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers)
    b.files.accept(t.fid)
    await wait_for(lambda: b.files.get(t.fid).status == "completed")
    assert Path(b.files.get(t.fid).path).read_bytes() == b""


async def test_small_images_auto_accepted(ab, tmp_path):
    a, b = ab
    src = make_file(tmp_path, "foto.png", 5000)
    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers and b.files.get(t.fid).status == "completed")


async def test_resume_from_partial(ab, tmp_path, monkeypatch):
    a, b = ab
    src = make_file(tmp_path, "video.mp4", 5 * CHUNK + 77)
    offsets = []
    orig = a.files._serve

    async def spy(first, r, w):
        offsets.append(first.get("offset"))
        await orig(first, r, w)
    a.pm._raw_handlers["file_get"] = spy

    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers)
    rt = b.files.get(t.fid)
    # Simular una descarga previa cortada a mitad de bloque
    b.dl.mkdir(parents=True, exist_ok=True)
    rt.path = str(b.dl / rt.name)
    Path(rt.path + ".part").write_bytes(src.read_bytes()[: 2 * CHUNK + 500])
    rt.status = "interrupted"
    b.files.resume(t.fid)
    await wait_for(lambda: rt.status == "completed", timeout=10)
    assert offsets == [2 * CHUNK]  # retomó desde el último bloque completo
    assert sha(rt.path) == sha(src)


async def test_corrupt_partial_detected(ab, tmp_path):
    a, b = ab
    src = make_file(tmp_path, "datos.bin", 3 * CHUNK)
    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers)
    rt = b.files.get(t.fid)
    b.dl.mkdir(parents=True, exist_ok=True)
    rt.path = str(b.dl / rt.name)
    Path(rt.path + ".part").write_bytes(os.urandom(CHUNK))  # bloque basura
    rt.status = "interrupted"
    b.files.resume(t.fid)
    await wait_for(lambda: rt.status == "failed", timeout=10)
    assert "SHA-256" in rt.error
    assert not Path(rt.path + ".part").exists()
    b.files.resume(t.fid)  # reintentar desde cero funciona
    await wait_for(lambda: rt.status == "completed", timeout=10)
    assert sha(rt.path) == sha(src)


async def test_decline_and_cancel(ab, tmp_path):
    a, b = ab
    t1 = await a.files.send_file(b.id, str(make_file(tmp_path, "a.zip", 100)))
    await wait_for(lambda: t1.fid in b.files.transfers)
    await b.files.decline(t1.fid)
    await wait_for(lambda: t1.status == "declined")

    t2 = await a.files.send_file(b.id, str(make_file(tmp_path, "b.zip", 100)))
    await wait_for(lambda: t2.fid in b.files.transfers)
    await a.files.cancel(t2.fid)
    await wait_for(lambda: b.files.get(t2.fid).status == "cancelled")
    b.files.accept(t2.fid)  # ya no se puede
    await asyncio.sleep(0.2)
    assert b.files.get(t2.fid).status == "cancelled"


async def test_source_changed_is_refused(ab, tmp_path):
    a, b = ab
    src = make_file(tmp_path, "cambia.txt", 1000)
    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers)
    src.write_bytes(b"otro contenido")
    b.files.accept(t.fid)
    await wait_for(lambda: b.files.get(t.fid).status in ("interrupted", "failed"))
    assert "disponible" in (b.files.get(t.fid).error or "")


async def test_stolen_token_rejected(ab, tmp_path):
    """Otro peer no puede descargar con el token de Beto."""
    a, b = ab
    t = await a.files.send_file(b.id, str(make_file(tmp_path, "secreto.txt", 1000)))
    await wait_for(lambda: t.fid in b.files.transfers)
    from app.core import protocol
    r, w = await asyncio.open_connection("127.0.0.1", a.pm.port)
    await protocol.write_frame(w, {"t": "file_get", "fid": t.fid, "from": "f" * 64,
                                   "token": b.files.get(t.fid).token, "offset": 0})
    resp = await protocol.read_frame(r)
    w.close()
    assert resp["t"] == "file_err"


async def test_room_share(tmp_path):
    a, b, c = Node("ana", tmp_path), Node("beto", tmp_path), Node("carla", tmp_path)
    for n in (a, b, c):
        await n.pm.start()
    try:
        await link(a, b)
        await link(a, c)
        a.files.room_members = lambda: ("sala1", [a.id, b.id, c.id])
        src = make_file(tmp_path, "mapa.png", 2 * CHUNK)  # imagen pequeña: auto-aceptada
        t = await a.files.share_in_room(str(src))
        assert t.status == "shared"
        await wait_for(lambda: all(t.fid in n.files.transfers and n.files.get(t.fid).status == "completed"
                                   for n in (b, c)), timeout=10)
        assert sha(b.files.get(t.fid).path) == sha(src) == sha(c.files.get(t.fid).path)
        await wait_for(lambda: t.downloads == 2)
        assert b.room_msgs[0][0] == "sala1"
    finally:
        for n in (a, b, c):
            await n.files.close()
            await n.pm.stop()


async def test_restart_marks_interrupted(tmp_path):
    db = Database(tmp_path / "x.db")
    db.save_file({"fid": "f1", "peer_id": "p", "room_id": None, "outgoing": 0, "name": "n", "size": 10,
                  "path": "/tmp/n", "status": "transferring", "done": 5, "token": b"t", "key": b"k" * 32,
                  "port": 1, "sha256": None, "ts": 0.0, "error": None})
    pm = PeerManager(Identity.generate(), "x")
    svc = FileService(pm, db, tmp_path)
    assert svc.get("f1").status == "interrupted"


def test_safe_names(tmp_path):
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("C:\\\\Windows\\\\evil.exe") == "evil.exe"
    assert safe_name("..") == "archivo"
    assert safe_name('a<b>:c?.txt') == "a_b__c_.txt"
    (tmp_path / "x.txt").write_text("1")
    assert unique_path(tmp_path, "x.txt").name == "x (1).txt"


def test_chunk_cipher_binds_index_and_detects_tampering():
    import pytest
    from nacl.exceptions import CryptoError
    from app.core.files import open_chunk, seal_chunk
    key = os.urandom(32)
    frame = seal_chunk(key, 7, b"datos")
    assert open_chunk(key, 7, frame) == b"datos"
    with pytest.raises(CryptoError):
        open_chunk(key, 8, frame)  # bloque reordenado / reemplazado
    bad = bytearray(frame)
    bad[-1] ^= 1
    with pytest.raises(CryptoError):
        open_chunk(key, 7, bytes(bad))


async def test_pause_keeps_part_and_resumes(ab, tmp_path, monkeypatch):
    """Pausar conserva lo descargado; Reanudar sigue desde ahí y no avisa al emisor."""
    from app.core import files as fmod
    a, b = ab
    src = make_file(tmp_path, "grande.iso", 12 * CHUNK + 5)
    real = fmod.protocol.read_raw

    async def slow(reader):  # descarga lenta para poder pausarla a mitad
        await asyncio.sleep(0.03)
        return await real(reader)
    monkeypatch.setattr(fmod.protocol, "read_raw", slow)

    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers)
    rt = b.files.get(t.fid)
    b.files.accept(t.fid)
    await wait_for(lambda: rt.done >= 2 * CHUNK, timeout=10)
    await b.files.pause(t.fid)
    assert rt.status == "paused" and 0 < rt.done < rt.size
    assert Path(rt.path + ".part").stat().st_size == rt.done
    await asyncio.sleep(0.3)
    assert t.status != "cancelled"  # el emisor no se entera de una cancelación

    monkeypatch.setattr(fmod.protocol, "read_raw", real)
    b.files.resume(t.fid)
    await wait_for(lambda: rt.status == "completed", timeout=10)
    assert sha(rt.path) == sha(src)


async def test_discard_paused_removes_part(ab, tmp_path):
    a, b = ab
    src = make_file(tmp_path, "x.bin", 3 * CHUNK)
    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers)
    rt = b.files.get(t.fid)
    b.dl.mkdir(parents=True, exist_ok=True)
    rt.path = str(b.dl / rt.name)
    Path(rt.path + ".part").write_bytes(src.read_bytes()[:CHUNK])
    rt.status = "paused"
    await b.files.cancel(t.fid)
    assert rt.status == "cancelled" and not Path(rt.path + ".part").exists()
    await wait_for(lambda: t.status == "cancelled")


def test_abandoned_pause_is_cleaned(tmp_path):
    part = tmp_path / "n.part"
    part.write_bytes(b"x" * 10)
    old = __import__("time").time() - 8 * 24 * 3600
    os.utime(part, (old, old))
    db = Database(tmp_path / "x.db")
    base = {"peer_id": "p", "room_id": None, "outgoing": 0, "name": "n", "size": 100, "done": 10, "token": b"t",
            "key": b"k" * 32, "port": 1, "sha256": None, "ts": 0.0, "error": None, "status": "paused"}
    db.save_file({**base, "fid": "viejo", "path": str(tmp_path / "n")})
    fresh = tmp_path / "m.part"
    fresh.write_bytes(b"y")
    db.save_file({**base, "fid": "nuevo", "path": str(tmp_path / "m")})
    svc = FileService(PeerManager(Identity.generate(), "x"), db, tmp_path)
    assert svc.get("viejo").status == "cancelled" and not part.exists()
    assert svc.get("nuevo").status == "paused" and fresh.exists()


async def test_room_downloads_count_distinct_people(ab, tmp_path):
    from app.core.files import FILE_DONE
    a, b = ab
    a.files.room_members = lambda: ("sala", [a.id, b.id])
    src = make_file(tmp_path, "mapa.zip", 1000)
    t = await a.files.share_in_room(str(src))
    for _ in range(3):  # avisos repetidos de la misma persona cuentan una vez
        a.files._rx_done(b.id, {"t": FILE_DONE, "fid": t.fid})
    assert t.downloads == 1
    assert a.db.receipts(t.fid)[0]["downloaded"]

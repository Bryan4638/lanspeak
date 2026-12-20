"""Avatares: validación, anuncio al conectar, cambios y fotos por hash con caché."""

import json

import pytest

from app.core import avatars as av
from app.core.identity import Identity
from app.core.peers import PeerManager
from app.storage.db import Database
from tests.test_peers import wait_for


class N:
    def __init__(self, name, tmp_path):
        self.pm = PeerManager(Identity.generate(), name, host="127.0.0.1")
        self.db = Database(tmp_path / f"{name}.db")
        self.av = av.AvatarService(self.pm, self.db, tmp_path / f"cache-{name}")
        self.changes = []
        self.av.on_changed.append(self.changes.append)

    @property
    def id(self):
        return self.pm.identity.peer_id


@pytest.fixture
async def pair(tmp_path):
    a, b = N("ana", tmp_path), N("beto", tmp_path)
    await a.av.set_mine({"type": "emoji", "emoji": "🦊", "color": "#F97316"})
    await a.pm.start()
    await b.pm.start()
    a.pm.connect_manual("127.0.0.1", b.pm.port)
    await wait_for(lambda: b.id in a.pm.connections and a.id in b.pm.connections)
    yield a, b
    await a.pm.stop()
    await b.pm.stop()


def test_clean_spec():
    assert av.clean_spec({"type": "emoji", "emoji": "🐱", "color": "#10b981"})["emoji"] == "🐱"
    assert av.clean_spec({"type": "emoji", "emoji": "abc"}) is None          # no es un emoji
    assert av.clean_spec({"type": "icon", "icon": "../../x"}) is None        # solo la galería
    assert av.clean_spec({"type": "photo", "hash": "zz"}) is None
    assert av.clean_spec({"type": "initials", "color": "red; x"})["color"] == ""
    assert av.clean_spec({"type": "hack"}) is None
    assert av.clean_spec("no json") is None
    assert av.clean_spec(json.dumps({"type": "icon", "icon": "cat"}))["icon"] == "cat"


async def test_announced_on_connect_and_on_change(pair):
    a, b = pair
    await wait_for(lambda: b.av.spec(a.id)["emoji"] == "🦊")
    assert a.id in b.changes
    await b.av.set_mine({"type": "icon", "icon": "rocket", "color": ""})
    await wait_for(lambda: a.av.spec(b.id)["icon"] == "rocket")
    # se recuerda tras reiniciar (aunque el colega esté desconectado)
    again = av.AvatarService(PeerManager(a.pm.identity, "ana"), a.db, a.av.cache)
    assert again.spec(b.id)["icon"] == "rocket" and again.mine["emoji"] == "🦊"


async def test_photo_fetched_once_and_verified(pair, tmp_path):
    a, b = pair
    photo = b"\xff\xd8fake-jpeg" + bytes(2000)
    assert await a.av.set_mine({"type": "photo"}, photo)
    h = av.photo_hash(photo)
    await wait_for(lambda: b.av.has_photo(h))
    assert b.av.photo_path(h).read_bytes() == photo and b.av.spec(a.id)["hash"] == h
    # foto falsa con el hash anunciado: se rechaza
    bad = {"t": av.AVATAR_DATA, "hash": h, "data": b"otra cosa"}
    b.av.photo_path(h).unlink()
    b.av._rx_data(a.id, bad)
    assert not b.av.has_photo(h)
    # demasiado grande
    assert not await a.av.set_mine({"type": "photo"}, bytes(av.MAX_PHOTO + 1))


async def test_image_check_rejects_non_images(pair):
    a, b = pair
    b.av.image_ok = lambda data: False
    photo = b"no soy una imagen"
    await a.av.set_mine({"type": "photo"}, photo)
    await wait_for(lambda: b.av.spec(a.id)["type"] == "photo")
    import asyncio
    await asyncio.sleep(0.3)
    assert not b.av.has_photo(av.photo_hash(photo))


def test_make_photo_crops_and_compresses(tmp_path):
    from PySide6.QtGui import QColor, QImage
    from app.ui.bridges.avatars_bridge import image_ok, make_photo
    img = QImage(1600, 900, QImage.Format_RGB32)
    for x in range(0, 1600, 40):  # algo de detalle para que el JPEG no sea trivial
        for y in range(0, 900, 40):
            img.setPixelColor(x, y, QColor((x * 7) % 255, (y * 3) % 255, 120))
    src = tmp_path / "big.png"
    img.save(str(src))
    data = make_photo(str(src))
    assert data and len(data) <= av.MAX_PHOTO and image_ok(data)
    out = QImage.fromData(data)
    assert (out.width(), out.height()) == (256, 256)
    assert make_photo(str(tmp_path / "no-existe.png")) is None
    assert not image_ok(b"basura")

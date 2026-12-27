"""Iconos de sala: emoji, icono o foto. Viajan con los datos de la sala; la foto, por su hash."""

import asyncio
import json

import pytest

from app.config import Settings
from app.core import avatars as av
from app.core.node import Node
from app.core.rooms import LOBBY_ICON, LOBBY_ID, RoomError, RoomState
from tests.test_peers import wait_for

EMOJI = {"type": "emoji", "color": "#10B981", "emoji": "🎮", "icon": "", "hash": ""}
ICON = {"type": "icon", "color": "#3B82F6", "emoji": "", "icon": "headphones", "hash": ""}


def make(name, tmp_path) -> Node:
    d = tmp_path / name
    d.mkdir()
    return Node(Settings(profile=name, data_dir=d, tcp_port=0, nickname=name, debug=False))


async def link(a: Node, b: Node) -> None:
    a.peers.connect_manual("127.0.0.1", b.peers.port)
    await wait_for(lambda: b.identity.peer_id in a.peers.connections and a.identity.peer_id in b.peers.connections)


@pytest.fixture
async def trio(tmp_path, monkeypatch):
    monkeypatch.setattr(av, "ASK_WAIT", 0.4)
    monkeypatch.setattr(av, "ASK_AGAIN", 0.3)
    nodes = [make(n, tmp_path) for n in ("ana", "beto", "carla")]
    for n in nodes:
        await n.peers.start()
    yield nodes
    for n in nodes:
        await n.peers.stop()
        n.db.close()


def icon_of(node: Node, rid: str):
    r = node.rooms.state.alive(rid)
    return r.icon if r else "no existe"


def test_clean_room_icon():
    assert av.clean_room_icon(EMOJI) == EMOJI
    assert av.clean_room_icon(json.dumps(ICON)) == ICON                 # iconos propios de las salas
    assert av.clean_room_icon({"type": "icon", "icon": "cat"})["icon"] == "cat"   # y los de los avatares
    assert av.clean_spec(ICON) is None                                   # pero no al revés: no es un avatar
    assert av.clean_room_icon({"type": "initials"}) is None              # una sala no tiene inicial
    assert av.clean_room_icon({"type": "icon", "icon": "../etc"}) is None
    assert av.clean_room_icon({"type": "emoji", "emoji": "abc"}) is None
    assert av.clean_room_icon({"type": "photo", "hash": "zz"}) is None
    assert av.clean_room_icon(None) is None and av.clean_room_icon("no es json") is None


def test_lobby_has_a_default_icon():
    st = RoomState()
    assert st.rooms[LOBBY_ID].icon == LOBBY_ICON
    assert av.clean_room_icon(LOBBY_ICON) == LOBBY_ICON     # es un icono válido y dibujable


async def test_icon_replicates_and_only_admins_change_it(trio):
    a, b, c = trio
    await link(a, b)
    await link(b, c)
    await link(a, c)
    rid = await a.rooms.create_room("Juegos", icon=EMOJI)
    plain = await a.rooms.create_room("Sin icono")
    await wait_for(lambda: all(icon_of(n, rid) == EMOJI for n in trio))
    await wait_for(lambda: all(icon_of(n, plain) is None for n in trio))   # sin icono propio

    await a.rooms.update_room(rid, icon=ICON)
    await wait_for(lambda: all(icon_of(n, rid) == ICON for n in trio))
    await a.rooms.update_room(rid, name="Partidas")             # sin indicar icono: se queda como está
    await wait_for(lambda: all(n.rooms.state.alive(rid).name == "Partidas" for n in trio))
    assert all(icon_of(n, rid) == ICON for n in trio)

    with pytest.raises(RoomError):                               # Beto no es admin
        await b.rooms.update_room(rid, icon=EMOJI)
    with pytest.raises(RoomError):                               # la sala general no se edita
        await a.rooms.update_room(LOBBY_ID, icon=EMOJI)
    # ni saltándose la comprobación local: los demás descartan la operación
    await b.rooms._commit("room.update", {"room": rid, "icon": EMOJI})
    await b.rooms._commit("room.update", {"room": LOBBY_ID, "icon": EMOJI})
    await asyncio.sleep(0.4)
    assert all(icon_of(n, rid) == ICON for n in trio)
    assert all(icon_of(n, LOBBY_ID) == LOBBY_ICON for n in trio)

    # un icono que no vale deja la sala con el de por defecto, sin romper nada
    await a.rooms._commit("room.update", {"room": rid, "icon": {"type": "icon", "icon": "../../x"}})
    await wait_for(lambda: all(icon_of(n, rid) is None for n in trio))
    await a.rooms.update_room(rid, icon=EMOJI)
    await a.rooms.update_room(rid, icon=None)                    # quitarlo
    await wait_for(lambda: all(icon_of(n, rid) is None for n in trio))


async def test_room_photo_reaches_everyone(trio, tmp_path):
    """La foto va por su hash: se pide a quien la puso o a cualquier colega que la tenga."""
    a, b, c = trio
    await link(a, b)
    photo = b"\xff\xd8foto-de-sala" + bytes(3000)
    h = a.avatars.store_photo(photo)
    rid = await a.rooms.create_room("Fotos", icon={"type": "photo", "hash": h})
    await wait_for(lambda: icon_of(b, rid) not in (None, "no existe"))
    assert icon_of(b, rid)["hash"] == h
    await wait_for(lambda: b.avatars.has_photo(h))
    assert b.avatars.photo_path(h).read_bytes() == photo

    # Carla solo conoce a Beto (Ana, que puso la foto, ya no está): se la da Beto
    await a.peers.stop()
    await link(c, b)
    await wait_for(lambda: icon_of(c, rid) not in (None, "no existe"))
    await wait_for(lambda: c.avatars.has_photo(h), timeout=10)
    assert c.avatars.photo_path(h).read_bytes() == photo
    await asyncio.sleep(0.5)
    assert not c.avatars._wanted            # ya no la sigue pidiendo


async def test_photo_exchange_is_restricted(trio):
    a, b, c = trio
    await link(a, b)
    secret = b"\xff\xd8una foto que no es de ninguna sala" + bytes(500)
    hs = a.avatars.store_photo(secret)
    # Beto pide una foto que Ana tiene en disco pero que no es su avatar ni el icono de una sala
    b.avatars.shared_hashes = lambda: {hs}
    b.avatars.want(hs, (a.identity.peer_id,))
    await asyncio.sleep(0.8)
    assert not b.avatars.has_photo(hs)

    # Nadie puede colarme una foto que no he pedido
    photo = b"\xff\xd8no la pedi" + bytes(100)
    h = av.photo_hash(photo)
    b.avatars._rx_data(a.identity.peer_id, {"t": av.AVATAR_DATA, "hash": h, "data": photo})
    assert not b.avatars.has_photo(h)
    # ni una pedida con otro contenido
    b.avatars._wanted[h] = set()
    b.avatars._rx_data(a.identity.peer_id, {"t": av.AVATAR_DATA, "hash": h, "data": b"otra cosa"})
    assert not b.avatars.has_photo(h)
    b.avatars._rx_data(a.identity.peer_id, {"t": av.AVATAR_DATA, "hash": h, "data": photo})
    assert b.avatars.has_photo(h)
    assert a.avatars.store_photo(bytes(av.MAX_PHOTO + 1)) is None


async def test_icon_survives_restart(tmp_path):
    a = make("ana", tmp_path)
    await a.peers.start()
    rid = await a.rooms.create_room("Juegos", icon=EMOJI)
    await a.peers.stop()
    a.db.close()
    again = Node(Settings(profile="ana", data_dir=tmp_path / "ana", tcp_port=0, nickname="ana", debug=False))
    assert again.rooms.state.alive(rid).icon == EMOJI
    assert again.rooms.state.rooms[LOBBY_ID].icon == LOBBY_ICON
    again.db.close()

"""Video: códec, fragmentación, sesiones UDP y servicio con llamadas y salas."""

import asyncio
import os

import av
import numpy as np
import pytest

from app.core import video as V
from app.core.video.codec import VideoDecoder, VideoEncoder, fit_size, is_keyframe
from app.core.video.packets import MTU_PAYLOAD, Reassembler, fragment, parse
from app.core.video.service import VideoService
from app.core.video.sources import PatternSource
from tests.test_peers import wait_for
from tests.test_rooms import Node as RoomNode, link
from tests.test_voice import Side


def pattern_frame(i, w=640, h=360):
    img = np.zeros((h, w, 3), np.uint8)
    img[..., 0] = (np.arange(w) + i * 5) % 256
    img[h // 3:h // 2, (i * 7) % w:(i * 7) % w + 60] = 255
    return av.VideoFrame.from_ndarray(img, format="rgb24")


def test_codec_roundtrip_and_forced_keyframes():
    enc, dec = VideoEncoder(640, 360, V.CAMERA), VideoDecoder()
    keys, out = [], None
    for i in range(30):
        for data in enc.encode(pattern_frame(i).reformat(640, 360, "yuv420p"), keyframe=(i == 20)):
            if is_keyframe(data):
                keys.append(i)
            out = dec.decode(data)
    assert keys == [0, 20]
    assert out.shape == (360, 640, 4)


def test_fit_size_keeps_aspect():
    assert fit_size(1920, 1080, V.SCREEN) == (1280, 720)
    assert fit_size(2560, 1600, V.SCREEN) == (1152, 720)
    assert fit_size(320, 240, V.CAMERA) == (320, 240)  # nunca agranda


def test_fragment_and_reassemble_with_loss():
    r = Reassembler()
    big = os.urandom(MTU_PAYLOAD * 3 + 10)

    def feed(fid, data, key, skip=()):
        res = None
        for i, p in enumerate(fragment(fid, data, key)):
            if i in skip:
                continue
            m = parse(p)
            res = r.push(*m[1:]) or res
        return res

    assert feed(1, b"delta", False) is None and r.need_key  # sin keyframe no se decodifica
    assert feed(2, big, True) == (big, True) and not r.need_key
    assert feed(3, b"d3", False) == (b"d3", False)
    feed(4, big, False, skip={1})  # se pierde un fragmento del frame 4
    assert feed(5, b"d5", False) is None and r.need_key  # hueco → esperar keyframe
    assert feed(6, b"k", True) == (b"k", True)
    assert feed(7, b"d7", False) == (b"d7", False)


def fast_factory(kind, device):
    return PatternSource(30, kind, (320, 180))


# ----------------------------------------------------------------- llamadas
class VSide(Side):
    def __init__(self, name):
        super().__init__(name)
        self.rooms = _NoRooms()
        self.video = VideoService(self.pm, self.voice, self.rooms, source_factory=fast_factory)
        self.frames, self.verrors = {}, []
        self.video.on_frame.append(lambda pid, img, mirror: self.frames.__setitem__(pid, self.frames.get(pid, 0) + 1))
        self.video.on_error.append(self.verrors.append)


class _NoRooms:
    my_room = None
    presence = {}
    on_changed = []
    video_start = video_stop = None


@pytest.fixture
async def vab():
    a, b = VSide("ana"), VSide("beto")
    await a.pm.start()
    await b.pm.start()
    a.pm.connect_manual("127.0.0.1", b.pm.port)
    await wait_for(lambda: b.id in a.pm.connections and a.id in b.pm.connections)
    yield a, b
    for s in (a, b):
        await s.video.close()
        await s.voice.close()
        await s.pm.stop()


async def test_video_call(vab):
    a, b = vab
    assert await a.video.start("camera") is False  # sin llamada no hay a quién enviar
    assert "llamada" in a.verrors[-1]

    assert await a.voice.start_call(b.id)
    await wait_for(lambda: b.voice.call and b.voice.call.state == "ringing")
    await b.voice.accept()
    await wait_for(lambda: a.voice.call and a.voice.call.state == "active")

    assert await a.video.start("camera")
    await wait_for(lambda: b.voice.call.peer_video == "camera")
    await wait_for(lambda: b.frames.get(a.id, 0) > 10, timeout=8)
    assert a.frames.get("me", 0) > 0  # vista propia
    assert b.video.streams() == [a.id]
    assert a.id not in a.frames and b.id not in a.frames  # Beto no envía nada

    # Beto comparte pantalla a la vez: video en ambos sentidos
    assert await b.video.start("screen")
    await wait_for(lambda: a.frames.get(b.id, 0) > 5, timeout=8)

    await a.video.stop()
    await wait_for(lambda: b.voice.call.peer_video is None)
    await wait_for(lambda: b.video.streams() == [], timeout=5)

    await a.voice.hangup()
    await wait_for(lambda: b.voice.call is None and b.video.call_session is None)
    assert b.video.my_kind is None


async def test_no_subscribers_no_encoding(vab):
    """Si el otro no mira (no hay SUB), no se codifica ni se envía nada."""
    a, b = vab
    assert await a.voice.start_call(b.id)
    await wait_for(lambda: b.voice.call and b.voice.call.state == "ringing")
    await b.voice.accept()
    await wait_for(lambda: a.voice.call and a.voice.call.state == "active")
    b.video._refresh = lambda: None  # Beto ignora el aviso de video: nunca se suscribe
    await a.video.start("camera")
    await asyncio.sleep(0.8)
    assert a.video.call_session.tx_packets == 0
    assert a.frames.get("me", 0) > 0


# ------------------------------------------------------------------- salas
class VRoomNode(RoomNode):
    def __init__(self, name, tmp_path):
        super().__init__(name, tmp_path)
        self.video = VideoService(self.pm, self.calls, self.rooms, source_factory=fast_factory)
        self.frames, self.verrors = {}, []
        self.video.on_frame.append(lambda pid, img, m: self.frames.__setitem__(pid, self.frames.get(pid, 0) + 1))
        self.video.on_error.append(self.verrors.append)


@pytest.fixture
async def vtrio(tmp_path):
    nodes = [VRoomNode(n, tmp_path) for n in ("ana", "beto", "carla")]
    for n in nodes:
        await n.pm.start()
    a, b, c = nodes
    await link(a, b)
    await link(a, c)
    await link(b, c)
    yield nodes
    for n in nodes:
        await n.video.close()
        await n.rooms.leave()
        await n.pm.stop()


async def test_room_video_mesh_and_limit(vtrio, monkeypatch):
    a, b, c = vtrio
    rid = await a.rooms.create_room("Partida")
    await wait_for(lambda: all(n.rooms.state.alive(rid) for n in vtrio))
    for n in vtrio:
        await n.rooms.join(rid)
    await wait_for(lambda: all(len(n.rooms.members(rid)) == 3 for n in vtrio))

    assert await a.video.start("camera")
    await wait_for(lambda: b.frames.get(a.id, 0) > 5 and c.frames.get(a.id, 0) > 5, timeout=8)
    assert b.video.room_videos() == [(a.id, "camera")]

    monkeypatch.setattr(V, "MAX_ROOM_VIDEOS", 2)
    assert await b.video.start("screen")
    await wait_for(lambda: c.frames.get(b.id, 0) > 5 and a.frames.get(b.id, 0) > 5, timeout=8)
    assert await c.video.start("camera") is False  # sala llena (máx. 2 en este test)
    assert "videos activos" in c.verrors[-1]

    await a.video.stop()
    await wait_for(lambda: c.video.slots_free() == 1)
    assert await c.video.start("camera")
    await wait_for(lambda: b.frames.get(c.id, 0) > 5, timeout=8)

    await b.rooms.leave()  # salir apaga su video
    assert b.video.my_kind is None and b.rooms.my_video is None
    await wait_for(lambda: a.video.room_videos() == [(c.id, "camera")])


async def test_room_video_needs_room_key(vtrio):
    """Un miembro de otra sala no puede ver el video (otra clave y otro tag)."""
    a, b, c = vtrio
    r1 = await a.rooms.create_room("Uno")
    r2 = await a.rooms.create_room("Dos")
    await wait_for(lambda: all(n.rooms.state.alive(r2) for n in vtrio))
    await a.rooms.join(r1)
    await b.rooms.join(r1)
    await c.rooms.join(r2)
    await wait_for(lambda: len(a.rooms.members(r1)) == 2)
    await a.video.start("camera")
    await wait_for(lambda: b.frames.get(a.id, 0) > 3, timeout=8)
    await asyncio.sleep(0.5)
    assert a.id not in c.frames

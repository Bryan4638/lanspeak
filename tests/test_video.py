"""Video: códec, fragmentación, sesiones UDP y servicio con llamadas y salas."""

import asyncio
import os

import av
import numpy as np
import pytest

from app.core import video as V
from app.core.video.codec import VideoDecoder, VideoEncoder, fit_size, is_keyframe
from app.core.video.packets import MTU_PAYLOAD, Reassembler, SendCache, fragment, nack_packet, parse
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


class Feeder:
    """Mete fragmentos en un Reassembler con un reloj controlado."""

    def __init__(self):
        self.r, self.t, self.sent = Reassembler(), 100.0, {}

    def feed(self, fid, data, key, skip=()):
        self.sent[fid] = fragment(fid, data, key)
        out = []
        for i, p in enumerate(self.sent[fid]):
            if i not in skip:
                out += self.r.push(*parse(p)[1:], now=self.t)
        return out

    def resend(self, fid, idxs):
        frags = self.sent[fid] if not idxs else [self.sent[fid][i] for i in idxs]
        out = []
        for p in frags:
            out += self.r.push(*parse(p)[1:], now=self.t)
        return out

    def wait(self, dt):
        self.t += dt
        return self.r.tick(self.t)


def test_fragment_and_reassemble_in_order():
    f = Feeder()
    big = os.urandom(MTU_PAYLOAD * 3 + 10)
    assert f.feed(1, b"delta", False) == [] and f.r.need_key  # sin keyframe no se decodifica
    assert f.feed(2, big, True) == [(big, True)] and not f.r.need_key
    assert f.feed(3, b"d3", False) == [(b"d3", False)]


def test_lost_fragment_is_requested_and_recovered():
    f = Feeder()
    big = os.urandom(MTU_PAYLOAD * 3 + 10)
    f.feed(1, b"k", True)
    assert f.feed(2, big, False, skip={1}) == []           # falta el fragmento 1
    assert f.feed(3, b"d3", False) == []                    # el 3 espera al 2 (orden)
    nacks = f.wait(0.02)
    assert nacks == [(2, [1])]
    assert f.resend(2, [1]) == [(big, False), (b"d3", False)]  # llega y sale todo en orden
    assert not f.r.need_key and f.r.recovered == 1 and f.r.lost == 0


def test_whole_lost_frame_and_tail_loss():
    f = Feeder()
    big = os.urandom(MTU_PAYLOAD * 2 + 5)
    f.feed(1, b"k", True)
    f.sent[2] = fragment(2, b"d2", False)                   # el frame 2 no llega nunca
    f.feed(3, big, False, skip={2})                         # y al 3 le falta el último
    nacks = dict(f.wait(0.02))
    assert nacks == {2: [], 3: [2]}                         # 2: entero · 3: el último
    assert f.resend(2, []) == [(b"d2", False)]
    assert f.resend(3, [2]) == [(big, False)]


def test_gives_up_and_waits_for_keyframe():
    f = Feeder()
    f.feed(1, b"k", True)
    f.feed(2, os.urandom(MTU_PAYLOAD * 2), False, skip={0})
    for _ in range(Reassembler.MAX_NACKS + 2):
        f.wait(0.06)
    assert f.wait(Reassembler.WAIT) == [] and f.r.need_key and f.r.lost == 1
    assert f.feed(3, b"d3", False) == []                    # delta sin base: no
    assert f.feed(4, b"k4", True) == [(b"k4", True)]       # keyframe: recupera
    assert f.feed(5, b"d5", False) == [(b"d5", False)]


def test_complete_keyframe_skips_the_wait():
    f = Feeder()
    f.feed(1, b"k", True)
    f.feed(2, os.urandom(MTU_PAYLOAD * 2), False, skip={0})
    assert f.feed(3, b"k3", True) == [(b"k3", True)]       # no hace falta esperar al 2


def test_sender_restart_is_accepted():
    f = Feeder()
    f.feed(1, b"k", True)
    for i in range(2, 200):
        f.feed(i, b"d", False)
    assert f.feed(1, b"again", True) == [(b"again", True)]  # numeración reiniciada
    assert f.feed(2, b"d2", False) == [(b"d2", False)]


def test_nack_packet_and_send_cache():
    assert parse(nack_packet(7, [1, 5, 9])) == ("nack", 7, [1, 5, 9])
    assert parse(nack_packet(7, [])) == ("nack", 7, [])
    assert parse(nack_packet(7, [1])[:-1]) is None          # truncado
    c = SendCache(max_frames=3)
    for fid in range(1, 6):
        c.add(fragment(fid, os.urandom(MTU_PAYLOAD * 2), False))
    assert c.get(1, []) == [] and len(c.get(5, [])) == 2 and len(c.get(5, [1, 99])) == 1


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


async def test_restart_sharing_in_same_call(vab):
    """Parar y volver a compartir (o pasar de pantalla a cámara) en la misma llamada:
    el otro tiene que volver a ver el video, no quedarse en «Conectando…»."""
    a, b = vab
    assert await a.voice.start_call(b.id)
    await wait_for(lambda: b.voice.call and b.voice.call.state == "ringing")
    await b.voice.accept()
    await wait_for(lambda: a.voice.call and a.voice.call.state == "active")

    for i, kind in enumerate(("screen", "screen", "camera", "screen")):
        b.frames.clear()
        assert await a.video.start(kind)
        await wait_for(lambda: b.voice.call.peer_video == kind)
        # Tiene que verse enseguida, aunque antes se compartiera un buen rato
        await wait_for(lambda: b.frames.get(a.id, 0) > 5, timeout=1.5)
        assert b.video.streams() == [a.id]
        if i == 0:
            await asyncio.sleep(3)  # la primera vez se comparte ~3 s (≈90 frames)
        await a.video.stop()
        await wait_for(lambda: b.video.streams() == [], timeout=5)


async def test_video_survives_packet_loss(vab, monkeypatch):
    """Con un 5 % de paquetes perdidos (WiFi malo) el video sigue llegando: lo perdido
    se pide y se reenvía, en vez de quedarse en «Conectando…»."""
    import random

    from app.core.video import session as vs
    rnd = random.Random(1)
    real = vs._Proto.datagram_received

    def lossy(self, data, addr):
        if rnd.random() >= 0.05:
            real(self, data, addr)
    monkeypatch.setattr(vs._Proto, "datagram_received", lossy)

    a, b = vab
    assert await a.voice.start_call(b.id)
    await wait_for(lambda: b.voice.call and b.voice.call.state == "ringing")
    await b.voice.accept()
    await wait_for(lambda: a.voice.call and a.voice.call.state == "active")
    monkeypatch.setattr(V, "PROFILES", {**V.PROFILES})
    assert await a.video.start("screen")
    await wait_for(lambda: b.frames.get(a.id, 0) > 40, timeout=10)
    sess_a, sess_b = a.video.call_session, b.video.call_session
    rem = next(iter(sess_b._remotes.values()))
    assert sess_a.resent > 0 and rem.reasm.recovered > 0
    assert b.video.streams() == [a.id]


def test_static_screen_is_not_resent():
    """Pantalla quieta: se codifica un frame, y después solo uno por segundo (keepalive)."""
    from app.core.video import session as vs
    sent = []
    snd = vs._Sender(V.SCREEN, False, lambda frags: sent.append(frags), lambda img, m: None, lambda: True)
    frame = pattern_frame(0, 1280, 720)
    t = [1000.0]
    real = vs.time.monotonic
    vs.time.monotonic = lambda: t[0]
    try:
        for i in range(10):          # 10 frames idénticos en 1 s
            snd(frame); t[0] += 0.1
        assert len(sent) == 1 and snd.skipped == 9
        t[0] += 1.0                   # pasado el keepalive, vuelve a enviar
        snd(frame)
        assert len(sent) == 2
        snd(pattern_frame(5, 1280, 720))  # la pantalla cambia: se envía al momento
        assert len(sent) == 3
        snd.key_req.set()             # piden keyframe: aunque sea igual, se envía
        snd(pattern_frame(5, 1280, 720))
        assert len(sent) == 4
    finally:
        vs.time.monotonic = real


async def test_screen_quality_profiles(vab):
    a, b = vab
    assert a.video.profile("screen") == V.SCREEN_QUALITIES["balanced"]
    await a.video.set_screen_quality("sharp")
    assert a.video.profile("screen").max_width == 1600 and a.video.profile("screen").fps == 5
    await a.video.set_screen_quality("nope")
    assert a.video.screen_quality == "sharp"

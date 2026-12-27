"""Video: códec, fragmentación, sesiones UDP y servicio con llamadas y salas."""

import asyncio
import os
import sys
import threading
import time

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
    assert fit_size(1920, 1080, V.SCREEN) == (1920, 1080)  # una pantalla Full HD va tal cual
    assert fit_size(3840, 2160, V.SCREEN) == (1920, 1080)
    assert fit_size(2560, 1600, V.SCREEN) == (1728, 1080)
    assert fit_size(1366, 768, V.SCREEN) == (1366, 768)
    assert fit_size(320, 240, V.CAMERA) == (320, 240)  # nunca agranda
    assert fit_size(1920, 1080, V.SCREEN, 0.75) == (1440, 810)  # equipo que no puede con el perfil


def test_fit_box_never_enlarges():
    from app.core.video.codec import fit_box
    assert fit_box(1920, 1080, None) == (1920, 1080)
    assert fit_box(1920, 1080, (960, 600, False)) == (960, 540)   # entera dentro de la vista
    assert fit_box(1920, 1080, (960, 600, True)) == (1066, 600)   # recortada: cubre la vista
    assert fit_box(640, 360, (2560, 1440, False)) == (640, 360)   # ampliar lo hace quien pinta
    assert fit_box(1920, 1080, (0, 0, False)) == (1920, 1080)


def test_decoder_delivers_at_view_size():
    """El receptor entrega el frame ya reducido al tamaño de la vista, y puede volver
    a entregar el último a otro tamaño (la vista cambió y la pantalla está quieta)."""
    enc, dec = VideoEncoder(640, 360, V.CAMERA), VideoDecoder()
    data = enc.encode(pattern_frame(0).reformat(640, 360, "yuv420p"), keyframe=True)[0]
    assert dec.decode(data, box=(320, 200, False)).shape == (180, 320, 4)
    assert dec.render((160, 90, False)).shape == (90, 160, 4)
    assert dec.render(None).shape == (360, 640, 4)
    assert VideoDecoder().render((160, 90, False)) is None  # aún no hay nada que entregar


def test_screen_encoder_reports_quantizer():
    """Con el perfil de pantalla se sabe con qué calidad salió cada frame (el emisor lo
    usa para dejar de afinar) y una imagen repetida sale cada vez más nítida."""
    enc = VideoEncoder(640, 360, V.SCREEN, 200_000)  # poco bitrate: el primer frame sale flojo
    frame = text_frame(640, 360)
    qs = []
    for i in range(25):
        assert enc.encode(frame.reformat(640, 360, "yuv420p"), keyframe=(i == 0))
        qs.append(enc.last_q)
    assert all(q is not None and 0 <= q <= 63 for q in qs)
    assert min(qs[10:]) < qs[0]


def text_frame(w=640, h=360, seed=1):
    """Algo parecido a una pantalla: fondo oscuro con «texto» (rayitas claras)."""
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), 30, np.uint8)
    for y in range(8, h - 8, 12):
        x = 10
        while x < w - 40:
            n = int(rng.integers(6, 40))
            img[y:y + 7:2, x:min(w - 4, x + n):2] = rng.integers(150, 255)
            x += n + int(rng.integers(4, 12))
    return av.VideoFrame.from_ndarray(img, format="rgb24")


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


class FakeClock:
    """Sustituye time.monotonic del emisor."""

    def __init__(self, vs):
        self.vs, self.t, self.real = vs, 1000.0, vs.time.monotonic

    def __enter__(self):
        self.vs.time.monotonic = lambda: self.t
        return self

    def __exit__(self, *exc):
        self.vs.time.monotonic = self.real


def psnr(a, b):
    return 10 * np.log10(255 ** 2 / max(1e-9, ((a.astype(np.float32) - b.astype(np.float32)) ** 2).mean()))


def test_static_screen_is_refined_then_not_resent():
    """Pantalla quieta: se sigue enviando la misma imagen hasta que queda nítida (VP8
    manda primero una versión borrosa) y después solo una por segundo (keepalive)."""
    from app.core.video import session as vs
    sent = []
    snd = vs._Sender(V.SCREEN, False, lambda frags: sent.append(frags), lambda img, m: None, lambda: True)
    frame = text_frame(1280, 720)
    with FakeClock(vs) as clock:
        for _ in range(60):          # 4 s de la misma imagen a 15 fps
            snd(frame); clock.t += 1 / 15
        refined = len(sent)
        assert 3 <= refined < 45 and snd.refined >= 2   # afinó, y paró sola
        for _ in range(5):           # ya nítida: no se reenvía
            snd(frame); clock.t += 0.05
        assert len(sent) == refined and snd.skipped >= 5
        clock.t += 1.0               # pasado el keepalive, vuelve a enviar
        snd(frame)
        assert len(sent) == refined + 1
        snd(text_frame(1280, 720, seed=2))  # la pantalla cambia: se envía al momento
        assert len(sent) == refined + 2
        snd.key_req.set()            # piden keyframe: aunque sea igual, se envía
        snd(text_frame(1280, 720, seed=2))
        assert len(sent) == refined + 3

    # Lo que ve el receptor: la última versión afinada se parece más al original que la primera
    dec = VideoDecoder()
    ref = frame.reformat(1280, 720, "rgba").to_ndarray()
    shots = [dec.decode(b"".join(parse(f)[5] for f in frags)) for frags in sent[:refined]]
    assert psnr(shots[-1], ref) > psnr(shots[0], ref) + 3


def test_camera_static_frame_is_not_refined():
    """La cámara no afina: un frame idéntico (no pasa con una cámara real) no se reenvía."""
    from app.core.video import session as vs
    sent = []
    snd = vs._Sender(V.CAMERA, False, lambda frags: sent.append(frags), lambda img, m: None, lambda: True)
    frame = pattern_frame(0)
    with FakeClock(vs) as clock:
        for _ in range(10):
            snd(frame); clock.t += 0.05
        assert len(sent) == 1 and snd.skipped == 9 and snd.refined == 0


def test_static_detection_ignores_row_padding():
    """Con anchos que no son múltiplo de 32 (1366×768) cada fila lleva relleno con basura:
    no debe contar como cambio, o una pantalla quieta se reenviaría sin parar."""
    from app.core.video.session import frame_digest
    src = text_frame(1366, 768)
    for fmt, bpp in (("yuv420p", 1), ("bgra", 4), ("nv12", 1)):   # mss da bgra; macOS, nv12
        a, b = src.reformat(1366, 768, fmt), src.reformat(1366, 768, fmt)
        plane = b.planes[0]
        assert plane.line_size > 1366 * bpp, fmt
        rows = np.frombuffer(memoryview(plane), np.uint8).reshape(-1, plane.line_size)
        rows[:, 1366 * bpp:] = 123                 # basura en el relleno
        assert frame_digest(a) == frame_digest(b), fmt
        rows[400, 700 * bpp] ^= 0xFF               # un píxel de verdad
        assert frame_digest(a) != frame_digest(b), fmt
    # también cuenta un cambio solo de color (plano de croma)
    a, b = src.reformat(640, 360, "yuv420p"), src.reformat(640, 360, "yuv420p")
    np.frombuffer(memoryview(b.planes[1]), np.uint8)[5000] ^= 0xFF
    assert frame_digest(a) != frame_digest(b)


class FakeSource:
    cheap_capture = False
    fps = 15.0
    grab_cost = 0.0


def test_sender_paces_capture():
    """El emisor marca el ritmo de captura: mínimo si nadie mira, completo mientras la
    imagen cambia, bajo cuando lleva un rato quieta."""
    from app.core.video import session as vs
    src, watched = FakeSource(), [False]
    snd = vs._Sender(V.SCREEN, False, lambda frags: None, lambda img, m: None, lambda: watched[0], src)
    snd.duty = 100.0  # sin límite de CPU en esta prueba
    with FakeClock(vs) as clock:
        snd(text_frame(640, 360)); clock.t += 0.2
        assert src.fps == vs.IDLE_FPS and snd.frames == 0   # nadie mira: ni se codifica
        watched[0] = True
        for i in range(4):                                  # cambia en cada captura
            snd(text_frame(640, 360, seed=i)); clock.t += 1 / 15
        assert src.fps == V.SCREEN.fps
        for _ in range(100):                                # quieta: afina y luego baja el ritmo
            snd(text_frame(640, 360, seed=3)); clock.t += 1 / 15
        assert src.fps == vs.STATIC_FPS
        snd(text_frame(640, 360, seed=9))                   # se mueve otra vez
        assert src.fps == V.SCREEN.fps


def test_sender_adapts_to_slow_machine():
    """Equipo que no puede con el perfil: primero baja los fotogramas; si ni así llega,
    reduce la resolución, y la recupera cuando vuelve a sobrar."""
    from app.core.video import session as vs
    src = FakeSource()
    snd = vs._Sender(V.SCREEN, False, lambda frags: None, lambda img, m: None, lambda: True, src)
    snd.duty = 0.5
    t = [1000.0]

    def run(seconds, work, step=0.1):
        """`seconds` codificando sin parar, a `work` segundos de CPU por frame."""
        end = t[0] + seconds
        while t[0] < end:
            snd._work = work
            snd._last_change = t[0]
            snd._pace(t[0], encoded=True)
            t[0] += step

    run(10, 0.05)                          # 50 ms por frame -> caben 10 fps de 15
    assert src.fps == pytest.approx(10) and snd.res_scale == 1.0   # se queda con la resolución

    run(vs.RES_DOWN_AFTER - 1, 0.2)        # 200 ms por frame -> 2,5 fps: no es usable...
    assert snd.res_scale == 1.0            # ...pero puede ser un pico
    run(2, 0.2)
    assert snd.res_scale == 0.75

    run(vs.RES_UP_AFTER - 2, 0.01)         # ahora sobra: sube tras un buen rato, no enseguida
    assert snd.res_scale == 0.75
    run(4, 0.01)
    assert snd.res_scale == 1.0

    # Con la pantalla quieta (un frame por segundo) no se toca la resolución
    run(1, 0.2)
    for _ in range(10):
        snd._work = 0.2
        snd._pace(t[0], encoded=True)      # keepalive
        t[0] += 1.0
    assert snd.res_scale == 1.0

    # Si lo que pesa es capturar, bajar la resolución no ayuda: no se baja
    src.grab_cost = 0.3
    run(vs.RES_DOWN_AFTER + 2, 0.02)
    assert snd.res_scale == 1.0 and src.fps < 3
    src.grab_cost = 0.0

    # La calidad fluida (720p) no baja de 540 líneas
    fluid = vs._Sender(V.SCREEN_QUALITIES["fluid"], False, lambda frags: None, lambda img, m: None, lambda: True, FakeSource())
    fluid.duty = 0.5
    snd = fluid
    run(30, 0.5)
    assert fluid.res_scale == 0.75

    # Al cambiar, el coste se estima según los píxeles hasta volver a medir
    fluid._work = 0.2
    fluid._set_res(1.0, t[0])
    assert fluid._work == pytest.approx(0.2 / 0.75 ** 2)


def test_bitrate_follows_viewers_and_loss():
    from app.core.video import session as vs
    assert vs.viewers_scale(1) == 1.0 and vs.viewers_scale(3) < 1.0 and vs.viewers_scale(6) < vs.viewers_scale(3)

    lc, t, sent, resent = vs.LossControl(), [0.0], [0], [0]

    def interval(packets, lost):
        t[0] += vs.RATE_EVERY + 0.1
        sent[0] += packets
        resent[0] += lost
        return lc.review(t[0], sent[0], resent[0])
    assert interval(1000, 0) == 1.0                 # primera llamada: solo toma la referencia
    assert interval(1000, 5) == 1.0                 # la red va bien: nunca por encima del perfil
    assert interval(1000, 200) == vs.RATE_DOWN      # 20 % de reenvíos: bajar ya
    assert lc.review(t[0] + 0.5, sent[0] + 500, resent[0] + 400) == vs.RATE_DOWN  # aún no toca revisar
    assert interval(1000, 50) == vs.RATE_DOWN       # zona intermedia: no tocar
    assert interval(10, 9) == vs.RATE_DOWN          # casi nada enviado (pantalla quieta): no se sabe
    assert interval(1000, 5) == vs.RATE_DOWN        # una revisión buena no basta...
    assert interval(1000, 5) > vs.RATE_DOWN         # ...dos seguidas, sí: sube un paso
    for _ in range(20):
        interval(1000, 500)
    assert lc.scale == vs.RATE_MIN                  # con suelo
    for _ in range(20):
        interval(1000, 0)
    assert lc.scale == 1.0                          # y se recupera del todo

    # El codificador se rehace con el bitrate nuevo
    out = []
    snd = vs._Sender(V.SCREEN, False, lambda frags: out.append(frags), lambda img, m: None, lambda: True)
    snd(text_frame(640, 360))
    full = snd.enc.bitrate
    snd.rate_scale = 0.5
    snd(text_frame(640, 360, seed=2))
    assert snd.enc.bitrate == full // 2
    assert parse(out[-1][0])[4]                     # empieza con keyframe


def test_sender_thread_keeps_only_newest_frame():
    """Con su propio hilo, el emisor no hace cola: si llegan frames más rápido de lo que
    codifica, se queda con el último."""
    from app.core.video import session as vs
    done, gate = [], threading.Event()

    def out(frags):
        done.append(frags)
        gate.wait(2)   # codificador «lento»
    snd = vs._Sender(V.CAMERA, False, out, lambda img, m: None, lambda: True)
    snd.start()
    try:
        snd(pattern_frame(0))
        deadline = time.monotonic() + 3
        while not done and time.monotonic() < deadline:
            time.sleep(0.01)
        for i in range(1, 20):
            snd(pattern_frame(i))   # 19 frames mientras está ocupado
        gate.set()
        deadline = time.monotonic() + 3
        while len(done) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.2)
        assert len(done) == 2       # el primero y solo el más reciente
    finally:
        gate.set()
        snd.stop()
    assert snd._thread is None


def test_device_frames_are_spread_evenly():
    """Captura que entrega a su ritmo (pantalla en macOS): no perder frames cuando se
    piden todos, y repartirlos bien cuando se piden menos."""
    from app.core.video import sources

    class Dev:
        def __init__(self, clock, n, period):
            self.clock, self.n, self.period = clock, n, period

        def decode(self, video=0):
            for i in range(self.n):
                # llegan con un poco de adelanto o retraso, como en la realidad
                self.clock[0] = i * self.period + (0.004 if i % 2 else -0.004)
                yield i

    real = sources.time.monotonic
    clock = [0.0]
    sources.time.monotonic = lambda: clock[0]
    try:
        for want, expect in ((30, 90), (15, 45), (20, 60), (5, 15)):
            src = sources.VideoSource(want)
            got = []
            src._pump(Dev(clock, 90, 1 / 30), got.append, even=True)   # 3 s a 30 fps
            assert abs(len(got) - expect) <= 2, (want, len(got))
    finally:
        sources.time.monotonic = real


def test_cursor_is_drawn_and_clipped():
    from app.core.video import cursor
    fill, edge = cursor.arrow(1.0)
    assert fill.any() and edge.any() and not (fill & edge).any()
    img = np.full((720, 1280, 4), 40, np.uint8)
    cursor.draw(img, 100, 100)
    assert (img[100:125, 100:115, :3] == 255).any() and (img[100:125, 100:115, :3] == 0).any()
    assert (img[..., 3] == 40).all()             # el canal alfa no se toca
    before = img.copy()
    cursor.draw(img, 5000, 5000)                 # fuera de la pantalla (otro monitor)
    cursor.draw(img, -500, -500)
    assert (img == before).all()
    cursor.draw(img, 1279, 719)                  # en el borde: recortada, sin error
    cursor.draw(img, -3, -3)
    big = np.zeros((2160, 3840, 4), np.uint8)    # en 4K la flecha es más grande
    cursor.draw(big, 10, 10)
    assert (big[..., 0] == 255).sum() > (img[100:130, 100:120, 0] == 255).sum()
    pos = cursor.position()
    if sys.platform == "win32":
        assert pos is None or len(pos) == 2      # None si está oculto (sesión sin escritorio)
    else:
        assert pos is None                       # en macOS y Linux lo añade la propia captura


@pytest.mark.skipif(sys.platform != "win32", reason="captura de pantalla de Windows (GDI + puntero + temporizador)")
def test_windows_screen_capture_smoke():
    """En Windows: capturar la pantalla de verdad unos fotogramas, con el puntero
    dibujado y el ritmo adaptable, sin errores."""
    from app.core.video.sources import ScreenSource
    src = ScreenSource(15, 1)
    got, errors = [], []
    src.on_error = errors.append
    src.start(got.append)
    deadline = time.monotonic() + 8
    while len(got) < 5 and not errors and time.monotonic() < deadline:
        time.sleep(0.05)
    src.fps = 30                                 # el emisor sube el ritmo sobre la marcha
    time.sleep(0.3)
    src.stop()
    assert not errors and src.error is None, errors or src.error
    assert len(got) >= 5
    f = got[-1]
    assert f.width >= 320 and f.height >= 200 and f.format.name == "bgra"
    assert src.grab_cost > 0 and not src.cheap_capture and not src.native


async def test_frames_arrive_at_view_size(vab):
    """La interfaz dice a qué tamaño pinta a cada colega y los frames llegan ya así."""
    a, b = vab
    shapes = []
    b.video.on_frame.append(lambda pid, img, m: shapes.append(img.shape[:2]) if pid == a.id else None)
    assert await a.voice.start_call(b.id)
    await wait_for(lambda: b.voice.call and b.voice.call.state == "ringing")
    await b.voice.accept()
    await wait_for(lambda: a.voice.call and a.voice.call.state == "active")
    assert await a.video.start("screen")           # la fuente de prueba da 320×180
    await wait_for(lambda: len(shapes) > 3, timeout=8)
    assert shapes[-1] == (180, 320)
    b.video.set_view_box(a.id, (160, 96, False))   # vista pequeña (modo compacto)
    await wait_for(lambda: shapes[-1] == (90, 160), timeout=5)
    b.video.set_view_box(a.id, None)               # sin vista: tamaño completo otra vez
    await wait_for(lambda: shapes[-1] == (180, 320), timeout=5)


async def test_screen_quality_profiles(vab):
    a, b = vab
    assert a.video.profile("screen") == V.SCREEN_QUALITIES["balanced"]
    await a.video.set_screen_quality("sharp")
    assert a.video.profile("screen").max_width == 2560 and a.video.profile("screen").fps == 8
    assert all(p.screen for p in V.SCREEN_QUALITIES.values()) and not V.CAMERA.screen
    await a.video.set_screen_quality("nope")
    assert a.video.screen_quality == "sharp"

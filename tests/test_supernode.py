"""Voz de sala con supernodo mezclador (5 nodos reales, umbral bajado a 4)."""

import asyncio

import numpy as np
import pytest

from app.core import room_voice as RV
from app.core.audio import FRAME_SAMPLES
from app.core.rooms import LOBBY_ID
from tests.test_audio import tone
from tests.test_peers import wait_for
from tests.test_rooms import Node, link


def dominant_freq(frames):
    x = np.concatenate([f.astype(np.float32) for f in frames])
    if not x.any():
        return 0
    spec = np.abs(np.fft.rfft(x))
    return np.fft.rfftfreq(x.size, 1 / 48000)[spec.argmax()]


def energy(frames):
    return max((int(np.abs(f).max()) for f in frames), default=0)


@pytest.fixture
async def five(tmp_path, monkeypatch):
    monkeypatch.setattr(RV, "SUPERNODE_MIN", 4)
    nodes = [Node(n, tmp_path) for n in ("ana", "beto", "carla", "dani", "eva")]
    for n in nodes:
        await n.pm.start()
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            await link(a, b)
    for n in nodes:
        await n.rooms.join(LOBBY_ID)
    await wait_for(lambda: all(len(n.rooms.voice_endpoints()) == 4 for n in nodes), timeout=10)
    yield sorted(nodes, key=lambda n: n.id)  # [0] = supernodo (peer_id más bajo)
    for n in nodes:
        await n.rooms.leave()
        await n.pm.stop()


async def speak(node, freq, frames=40):
    """Habla en tiempo real (20 ms por frame) para que el mezclador lo recoja."""
    for i in range(frames):
        node.voice._audio.on_capture(tone(freq=freq, amp=8000, phase=i * FRAME_SAMPLES))
        await asyncio.sleep(0.02)


async def listen(node, frames=40):
    out = []
    for _ in range(frames):
        out.append(node.voice._pull())
        await asyncio.sleep(0.02)
    return out


async def test_everyone_agrees_on_supernode(five):
    sn = five[0]
    assert all(n.voice.supernode == sn.id for n in five)
    assert sn.voice.is_supernode and sn.voice._mixer is not None
    assert all(n.voice._mixer is None for n in five[1:])


async def test_speaker_sends_once_and_everyone_hears(five):
    sn, b, c, d, e = five
    talk = asyncio.ensure_future(speak(b, 440))
    heard = await asyncio.gather(listen(c), listen(d), listen(sn))
    await talk
    assert b.voice.tx_datagrams == b.voice.tx_packets  # 1 destino: solo el supernodo (malla serían 4)
    for frames in heard:
        assert energy(frames) > 1000
        assert abs(dominant_freq(frames) - 440) < 30
    assert (b.id, True) in c.speaking  # indicador de quién habla llega en la mezcla
    assert energy(await listen(b, 10)) == 0  # Beto no se oye a sí mismo


async def test_mix_minus_two_speakers(five):
    sn, b, c, d, e = five
    tasks = [asyncio.ensure_future(speak(b, 400, 50)), asyncio.ensure_future(speak(c, 1200, 50))]
    hb, hc, hd = await asyncio.gather(listen(b, 50), listen(c, 50), listen(d, 50))
    await asyncio.gather(*tasks)
    assert abs(dominant_freq(hb) - 1200) < 40  # Beto oye a Carla…
    assert abs(dominant_freq(hc) - 400) < 40  # …y Carla a Beto, sin oírse a sí mismos
    spec = np.abs(np.fft.rfft(np.concatenate(hd).astype(np.float32)))
    freqs = np.fft.rfftfreq(spec.size * 2 - 2, 1 / 48000)
    near = lambda f: spec[(freqs > f - 30) & (freqs < f + 30)].max()
    assert near(400) > spec.mean() * 20 and near(1200) > spec.mean() * 20  # Dani oye a los dos


async def test_supernode_speaks_and_handover(five):
    sn, b, c, d, e = five
    talk = asyncio.ensure_future(speak(sn, 700))
    frames = await listen(e)
    await talk
    assert abs(dominant_freq(frames) - 700) < 30

    await sn.rooms.leave()  # se va el supernodo: el siguiente toma el relevo
    await wait_for(lambda: all(n.voice.supernode == b.id for n in (b, c, d, e)))
    assert b.voice._mixer is not None
    talk = asyncio.ensure_future(speak(c, 500))
    frames = await listen(d)
    await talk
    assert abs(dominant_freq(frames) - 500) < 30


async def test_back_to_mesh_below_threshold(five):
    sn, b, c, d, e = five
    await d.rooms.leave()
    await e.rooms.leave()
    await wait_for(lambda: all(n.voice.supernode is None for n in (sn, b, c)))
    assert sn.voice._mixer is None
    talk = asyncio.ensure_future(speak(b, 440, 20))
    frames = await listen(c, 20)
    await talk
    assert energy(frames) > 1000
    assert b.voice.tx_datagrams == 2 * b.voice.tx_packets  # malla: a cada uno

"""Llamadas de voz completas entre dos nodos, con audio simulado."""

import asyncio

import numpy as np
import pytest

from app.core.audio import FRAME_SAMPLES
from app.core.audio.dsp import rms_dbfs
from app.core.identity import Identity
from app.core.peers import PeerManager
from app.core.voice import CallManager
from tests.test_audio import tone
from tests.test_peers import wait_for


class FakeAudio:
    """Sustituye a AudioIO: el test inyecta micro y lee altavoz."""
    instances = []

    def __init__(self, on_capture, pull, in_dev=None, out_dev=None):
        self.on_capture, self.pull = on_capture, pull
        self.started = False
        FakeAudio.instances.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.started = False


class Side:
    def __init__(self, name):
        self.pm = PeerManager(Identity.generate(), name, host="127.0.0.1")
        self.voice = CallManager(self.pm, audio_factory=FakeAudio)
        self.ended, self.speaking, self.errors = [], [], []
        self.voice.on_ended.append(lambda p, r: self.ended.append(r))
        self.voice.on_remote_speaking.append(lambda p, v: self.speaking.append(v))
        self.voice.on_error.append(self.errors.append)

    @property
    def id(self):
        return self.pm.identity.peer_id

    @property
    def audio(self):
        return self.voice._audio

    def speak(self, frames=10, amp=8000):
        for i in range(frames):
            self.audio.on_capture(tone(amp=amp, phase=i * FRAME_SAMPLES))

    def hear(self, frames=10):
        return [self.audio.pull() for _ in range(frames)]


@pytest.fixture
async def ab():
    a, b = Side("ana"), Side("beto")
    await a.pm.start()
    await b.pm.start()
    a.pm.connect_manual("127.0.0.1", b.pm.port)
    await wait_for(lambda: b.id in a.pm.connections and a.id in b.pm.connections)
    yield a, b
    await a.voice.close()
    await b.voice.close()
    await a.pm.stop()
    await b.pm.stop()


async def start_active_call(a, b):
    assert await a.voice.start_call(b.id)
    await wait_for(lambda: b.voice.call and b.voice.call.state == "ringing")
    await b.voice.accept()
    await wait_for(lambda: a.voice.call and a.voice.call.state == "active")


async def test_call_carries_audio_both_ways(ab):
    a, b = ab
    await start_active_call(a, b)
    a.speak(10)
    await wait_for(lambda: len(b.voice._jitter._frames) >= 5)
    heard = [f for f in b.hear(10) if rms_dbfs(f) > -60]
    assert len(heard) >= 5, "Beto debería oír a Ana"
    assert abs(rms_dbfs(heard[-1]) - rms_dbfs(tone())) < 3
    assert True in b.speaking

    b.speak(10)
    await wait_for(lambda: len(a.voice._jitter._frames) >= 5)
    assert any(rms_dbfs(f) > -60 for f in a.hear(10))


async def test_vad_silence_not_sent(ab):
    a, b = ab
    await start_active_call(a, b)
    sock = a.voice.call.sock
    a.speak(20, amp=3)  # ruido casi nulo: por debajo del umbral
    await asyncio.sleep(0.1)
    assert sock.tx_packets == 0


async def test_mute_and_ptt(ab):
    a, b = ab
    await start_active_call(a, b)
    sock = a.voice.call.sock
    await a.voice.set_muted(True)
    a.speak(5)
    assert sock.tx_packets == 0
    await wait_for(lambda: b.voice.call.peer_muted)
    await a.voice.set_muted(False)

    a.voice.set_mode("ptt")
    a.speak(5)
    assert sock.tx_packets == 0
    a.voice.set_ptt(True)
    a.speak(5)
    assert sock.tx_packets == 5


async def test_peer_volume(ab):
    a, b = ab
    await start_active_call(a, b)
    b.voice.set_peer_volume(a.id, 0.0)
    a.speak(10)
    await wait_for(lambda: len(b.voice._jitter._frames) >= 5)
    assert all(rms_dbfs(f) < -80 for f in b.hear(10))


async def test_reject_and_busy(ab):
    a, b = ab
    await a.voice.start_call(b.id)
    await wait_for(lambda: b.voice.call is not None)
    await b.voice.reject()
    await wait_for(lambda: a.ended == ["rejected"])
    assert a.voice.call is None and b.voice.call is None

    # Beto ocupado
    c = Side("carla")
    await c.pm.start()
    try:
        c.pm.connect_manual("127.0.0.1", b.pm.port)
        await wait_for(lambda: c.id in b.pm.connections)
        await start_active_call(a, b)
        await c.voice.start_call(b.id)
        await wait_for(lambda: c.ended == ["busy"])
        assert b.voice.call.peer_id == a.id  # la llamada original sigue
    finally:
        await c.pm.stop()


async def test_hangup_and_disconnect_end_call(ab):
    a, b = ab
    await start_active_call(a, b)
    await a.voice.hangup()
    await wait_for(lambda: b.ended == ["ended_by_peer"])
    assert not FakeAudio.instances[-1].started

    await start_active_call(a, b)
    await a.pm.stop()  # Ana se cae
    await wait_for(lambda: "peer_lost" in b.ended)
    assert b.voice.call is None


async def test_caller_cancel(ab):
    a, b = ab
    await a.voice.start_call(b.id)
    await wait_for(lambda: b.voice.call is not None)
    await a.voice.hangup()
    await wait_for(lambda: b.ended == ["cancelled"])


async def test_cannot_call_disconnected_peer(ab):
    a, b = ab
    assert not await a.voice.start_call("f" * 64)
    assert a.errors


async def test_warns_when_mic_is_blocked(ab):
    a, b = ab
    await start_active_call(a, b)
    for _ in range(100):
        a.audio.on_capture(np.zeros(FRAME_SAMPLES, np.int16))
    assert any("permiso" in e for e in a.errors)

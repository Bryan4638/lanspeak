import asyncio

import numpy as np

from app.core.audio import FRAME_SAMPLES
from app.core.audio.codec import OpusDecoder, OpusEncoder
from app.core.audio.dsp import VoiceGate, apply_gain, mix, rms_dbfs
from app.core.audio.jitter import JitterBuffer
from app.core.audio.media import MediaSocket


def tone(freq=440, amp=8000, n=FRAME_SAMPLES, phase=0):
    t = (np.arange(n) + phase) / 48000
    return (np.sin(2 * np.pi * freq * t) * amp).astype(np.int16)


def frame(v):
    return np.full(FRAME_SAMPLES, v, dtype=np.int16)


# ------------------------------------------------------------------ dsp
def test_levels():
    assert rms_dbfs(np.zeros(960, np.int16)) == -90.0
    assert -4 < rms_dbfs(np.full(960, 32767, np.int16)) <= 0.1


def test_gain_and_mix_saturate():
    assert apply_gain(frame(20000), 2.0).max() == 32767
    assert mix([frame(20000), frame(20000)], FRAME_SAMPLES).max() == 32767
    assert (mix([], FRAME_SAMPLES) == 0).all()


def test_voice_gate_hangover():
    g = VoiceGate(threshold_db=-40, hangover_frames=3)
    assert g.process(-20)
    assert [g.process(-80) for _ in range(4)] == [True, True, True, False]


# --------------------------------------------------------------- jitter
def test_jitter_reorders():
    jb = JitterBuffer(prebuffer=3)
    for seq in (2, 1, 3):
        jb.push(seq, frame(seq))
    assert [jb.pop()[0] for _ in range(3)] == [1, 2, 3]


def test_jitter_prebuffers_and_marks_loss():
    jb = JitterBuffer(prebuffer=2)
    jb.push(1, frame(1))
    assert jb.pop() is None  # aún acumulando
    jb.push(3, frame(3))
    assert jb.pop()[0] == 1
    assert jb.pop() is None and jb.lost == 1  # el 2 se perdió
    assert jb.pop()[0] == 3


def test_jitter_drops_late():
    jb = JitterBuffer(prebuffer=1)
    jb.push(5, frame(5))
    jb.pop()
    jb.push(4, frame(4))
    assert jb.late == 1


def test_jitter_catches_up_when_flooded():
    jb = JitterBuffer(prebuffer=3, max_frames=10)
    for s in range(1, 40):
        jb.push(s, frame(s))
    assert jb.pop()[0] >= 39 - 10  # descarta lo viejo: nunca más de max_frames de retraso


# ---------------------------------------------------------------- opus
def test_opus_roundtrip_keeps_level():
    enc, dec = OpusEncoder(), OpusDecoder()
    levels = []
    for i in range(10):
        (pkt,) = enc.encode(tone(phase=i * FRAME_SAMPLES))
        assert len(pkt) < 200  # ~32 kbps
        levels.append(rms_dbfs(dec.decode(pkt)))
    assert abs(levels[-1] - rms_dbfs(tone())) < 2


# ----------------------------------------------------------- media UDP
async def test_media_socket_encrypts_and_filters():
    key = b"k" * 32
    got = []
    a = await MediaSocket.open(b"tag1", key, True, lambda s, p: None)
    b = await MediaSocket.open(b"tag1", key, False, lambda s, p: got.append((s, p)))
    intruder = await MediaSocket.open(b"tag1", b"x" * 32, True, lambda s, p: None)
    try:
        a.remote = ("127.0.0.1", b.port)
        intruder.remote = ("127.0.0.1", b.port)
        a.send(b"hola")
        a.send(b"mundo")
        intruder.send(b"falso")  # otra clave => descartado
        for _ in range(50):
            if len(got) >= 2:
                break
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.05)
        assert got == [(1, b"hola"), (2, b"mundo")]
    finally:
        for s in (a, b, intruder):
            s.close()

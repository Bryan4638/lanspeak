"""Procesado de audio WebRTC: ruido, eco, y que se aplique en el flujo real."""

import numpy as np
import pytest

from app.core.audio import FRAME_SAMPLES
from app.core.audio.dsp import rms_dbfs
from app.core.audio.processing import AudioProcessor, available
from app.core.voice import CallManager
from app.core.identity import Identity
from app.core.peers import PeerManager
from tests.test_voice import FakeAudio

pytestmark = [pytest.mark.processing, pytest.mark.skipif(not available()[0], reason="sin livekit")]
rng = np.random.default_rng(1)


def frames(x):
    return [x[i:i + FRAME_SAMPLES].astype(np.int16) for i in range(0, len(x) - FRAME_SAMPLES + 1, FRAME_SAMPLES)]


def level(fs):
    return rms_dbfs(np.concatenate(fs))


def test_noise_suppression_reduces_background_noise():
    p = AudioProcessor(noise=True, echo=False)
    noise = frames(rng.normal(0, 1500, 48000 * 3))
    out = [p.capture(f) for f in noise]
    assert level(out[-50:]) < level(noise[-50:]) - 8


def test_echo_cancellation_removes_speaker_signal():
    p = AudioProcessor(noise=False, echo=True)
    p.set_delay(40)
    far = rng.normal(0, 4000, 48000 * 6) * (0.5 + 0.5 * np.sin(np.arange(48000 * 6) / 4800))
    near = np.concatenate([np.zeros(1920), far[:-1920]]) * 0.5  # el micro oye el altavoz 40 ms después
    out = []
    for f, n in zip(frames(far), frames(near)):
        p.render(f)
        out.append(p.capture(n))
    assert level(out[-100:]) < level(frames(near)[-100:]) - 25


def test_disabled_is_passthrough():
    p = AudioProcessor(False, False, False)
    f = rng.normal(0, 3000, FRAME_SAMPLES).astype(np.int16)
    assert not p.enabled and p.capture(f) is f


def test_call_audio_goes_through_processor():
    calls = CallManager(PeerManager(Identity.generate(), "x"), audio_factory=FakeAudio)
    got = []
    audio = calls.open_audio(got.append, lambda: np.full(FRAME_SAMPLES, 5, np.int16))
    noise = frames(rng.normal(0, 1500, 48000 * 2))
    for f in noise:
        audio.on_capture(f)
    assert level(got[-30:]) < level(noise[-30:]) - 8  # el micro llega limpio
    calls.set_processing(noise=False, echo=False, agc=False)
    got.clear()
    audio.on_capture(noise[0])
    assert np.array_equal(got[0], noise[0])
    assert audio.pull()[0] == 5

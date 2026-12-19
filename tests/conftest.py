"""Configuración común de los tests."""

import pytest

from app.core import voice as voice_mod
from app.core.audio.processing import AudioProcessor


@pytest.fixture(autouse=True)
def _no_audio_processing(request, monkeypatch):
    """Los tests de red usan tonos puros, que la supresión de ruido trataría
    como ruido. El procesado se prueba aparte (marcador `processing`)."""
    if "processing" not in request.keywords:
        monkeypatch.setattr(voice_mod, "AudioProcessor", lambda *a, **k: AudioProcessor(False, False, False))

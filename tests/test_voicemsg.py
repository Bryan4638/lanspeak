"""Mensajes de voz: Opus en .ogg, onda, velocidad y envío como archivo «voice»."""

import asyncio

import numpy as np

from app.core.audio import voicemsg as vm
from app.core.files import AUTO_ACCEPT_VOICE
from tests.test_files import ab, make_file, wait_for  # noqa: F401  (fixture)


def tone(sec, quiet_tail=0.0):
    t = np.arange(int(48000 * (sec + quiet_tail))) / 48000
    return (np.sin(2 * np.pi * 220 * t) * 12000 * (t < sec)).astype(np.int16)


def test_encode_decode_and_wave(tmp_path):
    p = tmp_path / "v.ogg"
    assert vm.encode_ogg(tone(2, 1), p) == 3.0
    assert p.stat().st_size < 20_000            # ~4 KB/s
    info = vm.info(p)
    assert abs(info["duration"] - 3.0) < 0.05
    assert len(info["wave"]) == vm.WAVE_BARS
    assert min(info["wave"][:20]) > 0.8 and max(info["wave"][-10:]) < 0.1  # tono y luego silencio
    for speed, expect in ((1.0, 3.0), (1.5, 2.0), (2.0, 1.5)):
        assert abs(len(vm.decode(p, speed)) / 48000 - expect) < 0.1


def test_bad_file_info(tmp_path):
    bad = tmp_path / "x.ogg"
    bad.write_bytes(b"no es audio")
    assert vm.info(bad) == {"duration": 0.0, "wave": []}


async def test_voice_file_auto_accepted(ab, tmp_path):  # noqa: F811
    a, b = ab
    p = tmp_path / "Mensaje de voz.ogg"
    vm.encode_ogg(tone(1.5), p)
    t = await a.files.send_file(b.id, str(p), kind="voice")
    await wait_for(lambda: t.fid in b.files.transfers and b.files.get(t.fid).status == "completed", timeout=10)
    rt = b.files.get(t.fid)
    assert rt.kind == "voice" and vm.info(rt.path)["duration"] > 1.4
    # se guarda en la base de datos
    assert [r["kind"] for r in b.db.files() if r["fid"] == t.fid] == ["voice"]


async def test_voice_kind_only_for_ogg(ab, tmp_path):  # noqa: F811
    a, b = ab
    src = make_file(tmp_path, "virus.exe", 1000)
    t = await a.files.send_file(b.id, str(src), kind="voice")  # un emisor malicioso
    await wait_for(lambda: t.fid in b.files.transfers)
    rt = b.files.get(t.fid)
    assert rt.kind == "" and rt.status == "offered"  # no se descarga solo
    assert AUTO_ACCEPT_VOICE == 2 * 1024 * 1024


# ------------------------------------------- duración y onda sin bloquear la interfaz
def test_info_does_not_read_files_that_are_not_voice_messages(tmp_path, monkeypatch):
    """Una película compartida en el chat no es un mensaje de voz: no se decodifica.
    (Decodificar una de 1,7 GB dejaba la ventana 10 s sin responder al entrar en la sala.)"""
    calls = []
    monkeypatch.setattr(vm, "decode", lambda p: calls.append(p) or np.zeros(48000, np.int16))
    monkeypatch.setattr(vm, "MAX_INFO_BYTES", 1000)
    vm._info.cache_clear()
    movie = tmp_path / "pelicula.mp4"
    movie.write_bytes(b"\0" * 5000)
    assert vm.info(movie) == {"duration": 0.0, "wave": []}
    assert calls == []
    voice = tmp_path / "voz.ogg"
    voice.write_bytes(b"\0" * 500)
    assert vm.info(voice)["duration"] == 1.0 and calls == [str(voice)]
    vm._info.cache_clear()


async def test_bridge_info_is_computed_in_background(tmp_path, monkeypatch):
    import threading
    import time
    from pathlib import Path

    from PySide6.QtCore import QUrl
    from PySide6.QtWidgets import QApplication

    from app.ui.bridges.voicemsg_bridge import VoiceMsgBridge
    QApplication.instance() or QApplication([])
    calls = []

    def slow_info(p):
        calls.append((Path(p), threading.current_thread() is threading.main_thread()))
        time.sleep(0.3)
        return {"duration": 12.5, "wave": [0.5] * 48}
    monkeypatch.setattr(vm, "info", slow_info)
    voice = tmp_path / "voz.ogg"
    voice.write_bytes(b"x")
    url = QUrl.fromLocalFile(str(voice)).toString()
    bridge = VoiceMsgBridge(node=None)
    ready = []
    bridge.infoReady.connect(ready.append)

    t0 = time.perf_counter()
    assert bridge.info(url) == {"duration": 0.0, "wave": []}     # aún no se sabe: no espera
    assert bridge.info(url) == {"duration": 0.0, "wave": []}     # y no lo pide dos veces
    assert time.perf_counter() - t0 < 0.1
    for _ in range(100):
        if ready:
            break
        await asyncio.sleep(0.02)
    assert ready == [url]
    assert calls == [(voice, False)]                            # una vez, y fuera del hilo de la interfaz
    assert bridge.info(url)["duration"] == 12.5 and len(calls) == 1   # ya en memoria

    # un archivo que no es audio: se recuerda que no hay nada y no se reintenta cada vez
    monkeypatch.setattr(vm, "info", lambda p: calls.append((Path(p), False)) or {"duration": 0.0, "wave": []})
    other = tmp_path / "juego.zip"
    other.write_bytes(b"x")
    ourl = QUrl.fromLocalFile(str(other)).toString()
    bridge.info(ourl)
    await asyncio.sleep(0.2)
    bridge.info(ourl)
    await asyncio.sleep(0.1)
    assert [c[0] for c in calls].count(other) == 1 and ready == [url]

    # aún no descargado: no se da por perdido, se vuelve a mirar cuando exista
    later = tmp_path / "luego.ogg"
    lurl = QUrl.fromLocalFile(str(later)).toString()
    bridge.info(lurl)
    await asyncio.sleep(0.1)
    monkeypatch.setattr(vm, "info", lambda p: {"duration": 3.0, "wave": [1.0]})
    later.write_bytes(b"x")
    bridge.info(lurl)
    for _ in range(100):
        if lurl in ready:
            break
        await asyncio.sleep(0.02)
    assert bridge.info(lurl)["duration"] == 3.0


def test_only_voice_cards_ask_for_audio_info(tmp_path):
    """La burbuja crea una VoiceCard para cualquier archivo: solo la de un mensaje de voz
    (active) pide su duración y su onda."""
    from pathlib import Path

    from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])

    class FakeVoice(QObject):
        infoReady = Signal(str)
        changed = Signal()

        def __init__(self):
            super().__init__()
            self.asked, self.known = [], {}

        current = Property(str, lambda self: "", notify=changed)
        playing = Property(bool, lambda self: False, notify=changed)
        speed = Property(float, lambda self: 1.0, notify=changed)
        position = Property(float, lambda self: 0.0, notify=changed)

        @Slot(str, result="QVariantMap")
        def info(self, url):
            self.asked.append(url)
            return self.known.get(url, {"duration": 0.0, "wave": []})

    comps = QUrl.fromLocalFile(str(Path(__file__).parent.parent / "app" / "ui" / "qml" / "components"))
    engine = QQmlEngine()
    fake = FakeVoice()
    engine.rootContext().setContextProperty("voicemsg", fake)
    c = QQmlComponent(engine)
    c.setData(f'''import QtQuick
import "{comps.toString()}"
Item {{
    property real voiceDuration: voice.meta.duration
    property real movieDuration: movie.meta.duration
    VoiceCard {{ id: movie; url: "file:///pelicula.mp4"; active: false }}
    VoiceCard {{ id: voice; url: "file:///voz.ogg"; active: true }}
}}'''.encode(), QUrl())
    root = c.create()
    assert root is not None, c.errors()
    assert fake.asked == ["file:///voz.ogg"]
    # la respuesta llega después, en segundo plano
    fake.known["file:///voz.ogg"] = {"duration": 7.0, "wave": [0.2, 0.9]}
    fake.infoReady.emit("file:///pelicula.mp4")
    fake.infoReady.emit("file:///voz.ogg")
    app.processEvents()
    assert fake.asked == ["file:///voz.ogg", "file:///voz.ogg"]
    assert root.property("voiceDuration") == 7.0 and root.property("movieDuration") == 0.0
    root.deleteLater()

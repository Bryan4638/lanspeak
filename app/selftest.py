"""Autocomprobación del ejecutable: `LanSpeak --selftest`.

Ejercita cada librería nativa empaquetada (códecs, procesado de voz, cifrado,
red, iconos e interfaz QML) sin abrir ventana ni tocar la red, y termina con
código 0 si todo está bien. La usan los builds de CI en cada sistema.
"""

from __future__ import annotations

import os
import sys
import traceback


def _check(name: str, fn, results: list) -> None:
    try:
        detail = fn() or ""
        results.append((True, name, detail))
    except Exception as e:  # noqa: BLE001
        results.append((False, name, f"{type(e).__name__}: {e}"))
        if os.environ.get("LANSPEAK_SELFTEST_TRACE"):
            traceback.print_exc()


def run() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    results: list = []

    def opus():
        import numpy as np
        from app.core.audio import FRAME_SAMPLES
        from app.core.audio.codec import OpusDecoder, OpusEncoder
        t = np.arange(FRAME_SAMPLES * 10)
        pcm = (np.sin(t / 10) * 8000).astype(np.int16)
        enc, dec = OpusEncoder(), OpusDecoder()
        pkts = [p for i in range(10) for p in enc.encode(pcm[i * FRAME_SAMPLES:(i + 1) * FRAME_SAMPLES])]
        out = dec.decode(pkts[-1])
        assert pkts and out.size == FRAME_SAMPLES
        return f"{len(pkts)} paquetes"

    def vp8():
        import av
        import numpy as np
        from app.core.video import CAMERA
        from app.core.video.codec import VideoDecoder, VideoEncoder
        enc, dec = VideoEncoder(320, 180, CAMERA), VideoDecoder()
        img = np.random.randint(0, 255, (180, 320, 3), np.uint8)
        frames = 0
        for i in range(5):
            for pkt in enc.encode(av.VideoFrame.from_ndarray(img, format="rgb24"), keyframe=(i == 0)):
                frames += dec.decode(pkt) is not None
        assert frames > 0
        return f"{frames} fotogramas"

    def processing():
        import numpy as np
        from app.core.audio import FRAME_SAMPLES
        from app.core.audio.processing import AudioProcessor, available
        ok, err = available()
        assert ok, err
        ap = AudioProcessor(True, True, False)
        assert ap.enabled
        out = ap.capture(np.zeros(FRAME_SAMPLES, np.int16))
        assert out.size == FRAME_SAMPLES
        return "WebRTC APM"

    def crypto():
        import nacl.secret
        import nacl.utils
        box = nacl.secret.SecretBox(nacl.utils.random(32))
        assert box.decrypt(box.encrypt(b"hola")) == b"hola"

    def audio_devices():
        import sounddevice as sd
        return sd.get_portaudio_version()[1].split(",")[0]

    def network():
        import zeroconf
        import msgpack
        assert msgpack.unpackb(msgpack.packb({"a": 1})) == {"a": 1}
        return f"zeroconf {zeroconf.__version__}"

    def screen():
        import mss  # noqa: F401

    def hotkeys():
        from app.core.hotkeys import HotkeyManager
        HotkeyManager()

    def updates():
        import json
        import ssl
        import certifi
        from nacl.signing import SigningKey
        from app.core import update_key
        from app.core.updates import SIG_CONTEXT, UpdateError, verify_manifest
        assert len(update_key.PUBLIC_KEY) == 64, "falta la clave pública de actualizaciones"
        ssl.create_default_context(cafile=certifi.where())
        k = SigningKey.generate()
        raw = json.dumps({"app": "lanspeak", "version": "9.9.9", "assets": {}}).encode()
        verify_manifest(raw, k.sign(SIG_CONTEXT + raw).signature, k.verify_key.encode().hex())
        try:
            verify_manifest(raw + b" ", k.sign(SIG_CONTEXT + raw).signature, k.verify_key.encode().hex())
        except UpdateError:
            pass
        else:
            raise AssertionError("aceptó un manifiesto manipulado")
        return "firma y HTTPS"

    def notifications():
        import app.ui.notifier  # noqa: F401
        if sys.platform == "darwin":
            import UserNotifications  # noqa: F401
            return "Centro de notificaciones"
        if sys.platform == "win32":
            from PySide6.QtWidgets import QSystemTrayIcon  # noqa: F401
            return "bandeja de Windows"
        return "freedesktop"

    def ui():
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQml import QQmlComponent, QQmlEngine, qmlRegisterType
        from PySide6.QtQuickControls2 import QQuickStyle
        from app.main import QML_DIR
        from app.ui.bridges.video_bridge import VideoView
        from app.ui.icons import IconProvider, render
        qmlRegisterType(VideoView, "LanSpeak", 1, 0, "VideoView")
        QQuickStyle.setStyle("Basic")
        app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
        img = render("mic", "FFFFFF", QSize(32, 32))
        assert any(img.pixelColor(x, 16).alpha() for x in range(32)), "icono vacío"
        engine = QQmlEngine()
        engine.addImageProvider("icon", IconProvider())
        engine.addImportPath(str(QML_DIR))
        # Compila todos los componentes (sin instanciarlos: necesitarían los puentes)
        bad = []
        comps = sorted((QML_DIR / "components").glob("*.qml")) + [QML_DIR / "Main.qml"]
        for f in comps:
            c = QQmlComponent(engine, str(f))
            if c.isError():
                bad.append(f"{f.name}: {c.errors()[0].toString()}")
        del app
        assert not bad, "; ".join(bad)
        return f"{len(comps)} componentes QML"

    for name, fn in (("Opus", opus), ("VP8", vp8), ("Procesado de voz", processing), ("Cifrado", crypto),
                     ("Audio", audio_devices), ("Red", network), ("Captura de pantalla", screen),
                     ("Atajos", hotkeys), ("Actualizaciones", updates), ("Notificaciones", notifications), ("Interfaz", ui)):
        _check(name, fn, results)

    from app import __version__
    failed = [r for r in results if not r[0]]
    lines = [f"LanSpeak {__version__} · autocomprobación ({sys.platform})"]
    lines += [f"  {'OK   ' if ok else 'FALLO'} {name}{(' — ' + detail) if detail else ''}" for ok, name, detail in results]
    lines.append("Todo correcto" if not failed else f"{len(failed)} fallo(s)")
    report = "\n".join(lines) + "\n"
    # El .exe de Windows sin consola no tiene stdout: LANSPEAK_SELFTEST_OUT=archivo
    if out := os.environ.get("LANSPEAK_SELFTEST_OUT"):
        with open(out, "w", encoding="utf-8") as f:
            f.write(report)
    if sys.stdout is not None:
        sys.stdout.write(report)
    return 1 if failed else 0

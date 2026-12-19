"""Fuentes de video: cámara (PyAV/FFmpeg), pantalla (mss) y patrón de prueba.

Cada fuente corre en su propio hilo y entrega av.VideoFrame al ritmo pedido.
"""

from __future__ import annotations

import glob
import logging
import re
import sys
import threading
import time
from collections.abc import Callable

import av
import numpy as np

log = logging.getLogger(__name__)

FrameCallback = Callable[[av.VideoFrame], None]


class VideoSource:
    kind = "camera"
    mirror = False  # la vista propia de la cámara se ve en espejo

    def __init__(self, fps: int) -> None:
        self.fps = fps
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.error: str | None = None
        self.on_error: Callable[[str], None] = lambda msg: None

    def start(self, on_frame: FrameCallback) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(on_frame,), daemon=True,
                                        name=f"lanspeak-{self.kind}")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        self._thread = None

    def _run(self, on_frame: FrameCallback) -> None:
        try:
            self._loop(on_frame)
        except Exception as e:
            log.warning("Fuente de video %s: %s", self.kind, e)
            self.error = str(e)
            if not self._stop.is_set():
                self.on_error(self._friendly(e))

    def _friendly(self, e: Exception) -> str:
        return f"Error de captura: {e}"

    def _paced(self, grab: Callable[[], av.VideoFrame | None], on_frame: FrameCallback) -> None:
        """Captura a ritmo fijo (fuentes que no marcan el ritmo solas)."""
        period = 1.0 / self.fps
        nxt = time.monotonic()
        while not self._stop.is_set():
            f = grab()
            if f is not None:
                on_frame(f)
            nxt += period
            delay = nxt - time.monotonic()
            if delay > 0:
                self._stop.wait(delay)
            else:
                nxt = time.monotonic()

    def _loop(self, on_frame: FrameCallback) -> None:
        raise NotImplementedError


# ------------------------------------------------------------------ cámara
def _platform_input() -> str | None:
    if sys.platform == "darwin":
        return "avfoundation"
    if sys.platform == "win32":
        return "dshow"
    return "v4l2"


def list_cameras() -> list[str]:
    """Nombres de cámaras (mejor esfuerzo; FFmpeg las lista en su log)."""
    fmt = _platform_input()
    if fmt == "v4l2":
        return sorted(glob.glob("/dev/video*"))
    if fmt not in av.formats_available:
        return []
    names: list[str] = []
    prev = av.logging.get_level()
    try:
        av.logging.set_level(av.logging.INFO)  # FFmpeg solo lista en su log
        with av.logging.Capture(True) as logs:
            try:
                av.open("dummy" if fmt == "dshow" else "", format=fmt, options={"list_devices": "true"})
            except Exception:
                pass
    except Exception:
        return []
    finally:
        av.logging.set_level(prev)
    section_video = fmt == "dshow"
    for _level, _name, msg in logs:
        msg = (msg or "").strip()
        if fmt == "avfoundation":
            if "video devices" in msg.lower():
                section_video = True
                continue
            if "audio devices" in msg.lower():
                section_video = False
            m = re.match(r"\[(\d+)\]\s+(.+?)(\s+\[uid:.*)?$", msg)
            if section_video and m and not m.group(2).lower().startswith("capture screen"):
                names.append(m.group(2).strip())
        else:  # dshow:  "Integrated Camera" (video)
            m = re.match(r'"(.+)"\s+\(video\)', msg)
            if m:
                names.append(m.group(1))
    return names


class CameraSource(VideoSource):
    kind = "camera"
    mirror = True

    def __init__(self, fps: int, device: int = 0) -> None:
        super().__init__(fps)
        self.device = device

    def _open(self):
        fmt = _platform_input()
        if fmt == "avfoundation":
            target = f"{self.device}:none"
        elif fmt == "dshow":
            cams = list_cameras()
            if not cams:
                raise RuntimeError("No se encontró ninguna cámara")
            target = f"video={cams[min(self.device, len(cams) - 1)]}"
        else:
            cams = list_cameras()
            if not cams:
                raise RuntimeError("No se encontró ninguna cámara")
            target = cams[min(self.device, len(cams) - 1)]
        last = None
        # Las cámaras son quisquillosas con la combinación tamaño/fps: probar varias
        attempts = [{"framerate": "30", "video_size": "1280x720"}, {"framerate": "30", "video_size": "640x480"},
                    {"framerate": "15", "video_size": "640x480"}, {"framerate": "30"}]
        if fmt == "avfoundation":  # nv12 es lo más eficiente; si no, lo que dé la cámara
            attempts = [{**o, "pixel_format": "nv12"} for o in attempts] + attempts
        for opts in attempts + [{}]:
            try:
                return av.open(target, format=fmt, options=opts)
            except Exception as e:
                last = e
        raise last or RuntimeError("No se pudo abrir la cámara")

    def _friendly(self, e: Exception) -> str:
        if sys.platform == "darwin":
            return ("No se pudo abrir la cámara. Revisa el permiso en Ajustes del Sistema › "
                    "Privacidad y seguridad › Cámara.")
        return f"No se pudo abrir la cámara: {e}"

    def _loop(self, on_frame: FrameCallback) -> None:
        container = self._open()
        try:
            period, last = 1.0 / self.fps, 0.0
            for frame in container.decode(video=0):
                if self._stop.is_set():
                    break
                now = time.monotonic()
                if now - last < period * 0.9:
                    continue  # la cámara da 30 fps; enviamos menos
                last = now
                on_frame(frame)
        finally:
            container.close()


# ------------------------------------------------------------------ pantalla
def list_screens() -> list[str]:
    try:
        import mss
        with (getattr(mss, "MSS", None) or mss.mss)() as s:
            return [f"Pantalla {i} ({m['width']}×{m['height']})" for i, m in enumerate(s.monitors[1:], 1)]
    except Exception:
        return []


class ScreenSource(VideoSource):
    kind = "screen"

    def __init__(self, fps: int, monitor: int = 1) -> None:
        super().__init__(fps)
        self.monitor = monitor

    def _friendly(self, e: Exception) -> str:
        if sys.platform == "darwin":
            return ("No se pudo capturar la pantalla. Revisa el permiso en Ajustes del Sistema › "
                    "Privacidad y seguridad › Grabación de pantalla.")
        return f"No se pudo capturar la pantalla: {e}"

    def _loop(self, on_frame: FrameCallback) -> None:
        import mss
        make = getattr(mss, "MSS", None) or mss.mss
        with make() as sct:
            mons = sct.monitors
            mon = mons[self.monitor] if 0 < self.monitor < len(mons) else mons[1 if len(mons) > 1 else 0]

            def grab():
                shot = sct.grab(mon)
                arr = np.frombuffer(shot.raw, np.uint8).reshape(shot.height, shot.width, 4)  # sin copia
                return av.VideoFrame.from_ndarray(arr, format="bgra")
            self._paced(grab, on_frame)


# ------------------------------------------------------------------ prueba
class PatternSource(VideoSource):
    """Patrón animado (tests y equipos sin cámara: LANSPEAK_FAKE_VIDEO=1)."""

    def __init__(self, fps: int, kind: str = "camera", size: tuple[int, int] = (640, 360), label: str = "") -> None:
        super().__init__(fps)
        self.kind = kind
        self.size = size
        self.frames = 0

    def _loop(self, on_frame: FrameCallback) -> None:
        w, h = self.size
        x = np.linspace(0, 255, w, dtype=np.float32)[None, :]
        y = np.linspace(0, 255, h, dtype=np.float32)[:, None]

        def grab():
            t = self.frames
            self.frames += 1
            img = np.empty((h, w, 3), np.uint8)
            img[..., 0] = ((x + t * 4) % 256).astype(np.uint8)
            img[..., 1] = ((y + t * 2) % 256).astype(np.uint8)
            img[..., 2] = 160
            bx = int((w - 80) * (0.5 + 0.5 * np.sin(t / 10)))
            img[h // 2 - 40:h // 2 + 40, bx:bx + 80] = 255  # bloque que se mueve
            return av.VideoFrame.from_ndarray(img, format="rgb24")
        self._paced(grab, on_frame)

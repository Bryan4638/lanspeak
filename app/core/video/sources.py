"""Fuentes de video: cámara (PyAV/FFmpeg), pantalla (AVFoundation en macOS, mss en el
resto) y patrón de prueba.

Cada fuente corre en su propio hilo y entrega av.VideoFrame al ritmo pedido.
"""

from __future__ import annotations

import ctypes
import glob
import logging
import os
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
    cheap_capture = True  # False: cada captura cuesta CPU (conviene capturar menos con la imagen quieta)

    def __init__(self, fps: float) -> None:
        self.fps = fps  # el emisor lo va ajustando mientras se captura
        self.grab_cost = 0.0  # s que cuesta cada captura (media); el emisor lo cuenta en su presupuesto de CPU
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
        # Windows redondea las esperas a ~15,6 ms: a 30 fps el vídeo iría a trompicones.
        # Mientras se captura se pide precisión de 1 ms (se devuelve al parar).
        fine = False
        if sys.platform == "win32":
            try:
                fine = ctypes.windll.winmm.timeBeginPeriod(1) == 0
            except Exception:
                fine = False
        try:
            self._capture(on_frame)
        finally:
            if fine:
                try:
                    ctypes.windll.winmm.timeEndPeriod(1)
                except Exception:
                    pass

    def _capture(self, on_frame: FrameCallback) -> None:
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
        """Captura al ritmo de `self.fps` (fuentes que no marcan el ritmo solas)."""
        while not self._stop.is_set():
            start = time.monotonic()
            t0 = time.perf_counter()
            f = grab()
            cost = time.perf_counter() - t0
            self.grab_cost = cost if not self.grab_cost else self.grab_cost * 0.85 + cost * 0.15
            if f is not None:
                on_frame(f)
            # Esperar en trozos cortos, releyendo el ritmo: si el emisor lo sube (la imagen
            # vuelve a moverse), la siguiente captura no espera al periodo largo.
            while not self._stop.is_set():
                left = start + 1.0 / max(0.5, self.fps) - time.monotonic()
                if left <= 0:
                    break
                self._stop.wait(min(left, 0.05))

    def _pump(self, container, on_frame: FrameCallback, even: bool = False) -> None:
        """Dispositivos que entregan frames a su ritmo: quedarse con los que tocan.
        `even`: repartirlos para acercarse al ritmo pedido aunque no divida al del
        dispositivo (y no perder ninguno cuando los dos coinciden)."""
        last = due = 0.0
        for frame in container.decode(video=0):
            if self._stop.is_set():
                break
            now = time.monotonic()
            period = 1.0 / max(0.5, self.fps)
            if even:
                if now < due - period * 0.25:
                    continue
                due = max(due + period, now)
            else:
                if now - last < period * 0.9:
                    continue  # el dispositivo da más de lo que se pide
                last = now
            on_frame(frame)

    def _loop(self, on_frame: FrameCallback) -> None:
        raise NotImplementedError


# ------------------------------------------------------------------ cámara
def _platform_input() -> str | None:
    if sys.platform == "darwin":
        return "avfoundation"
    if sys.platform == "win32":
        return "dshow"
    return "v4l2"


def _log_lines(logs) -> list[str]:
    """FFmpeg escribe cada línea en varias llamadas de log (p. ej. dshow: `"Cámara"` y luego
    ` (video)`); PyAV las entrega por separado. Se unen y se cortan por saltos de línea."""
    text = "".join(msg or "" for _lvl, _name, msg in logs)
    return [ln.strip() for ln in text.replace("\r", "").split("\n") if ln.strip()]


def parse_dshow(lines: list[str]) -> list[tuple[str, str]]:
    """[(nombre, nombre alternativo)] de las cámaras en la salida de `-list_devices` de dshow.

    Soporta el formato antiguo (secciones «DirectShow video devices») y el de FFmpeg ≥ 5
    (`"Nombre" (video)` seguido de `Alternative name "@device_pnp_…"`)."""
    out: list[tuple[str, str]] = []
    section = None  # formato antiguo: "video" | "audio"
    pending: str | None = None
    for ln in lines:
        ln = ln.strip()
        low = ln.lower()
        if "directshow video devices" in low:
            section = "video"; continue
        if "directshow audio devices" in low:
            section = "audio"; continue
        alt = re.match(r'alternative name\s+"(.+)"', ln, re.I)
        if alt:
            if pending is not None:
                out[-1] = (pending, alt.group(1))
                pending = None
            continue
        m = re.match(r'"(.+)"\s*(?:\((video|audio|none)\))?$', ln)
        if not m:
            continue
        kind = m.group(2) or section
        pending = None
        if kind == "video" and m.group(1) not in [n for n, _ in out]:
            out.append((m.group(1), ""))
            pending = m.group(1)
    return out


def _windows_pnp_cameras() -> list[str]:
    """Respaldo en Windows: cámaras que conoce el sistema (clases Camera e Image)."""
    import subprocess
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-PnpDevice -PresentOnly -Class Camera,Image -Status OK | "
             "Select-Object -ExpandProperty FriendlyName"],
            capture_output=True, text=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
    except Exception as e:
        log.info("No se pudo preguntar a Windows por las cámaras: %s", e)
        return []


_dshow_cache: list[tuple[str, str]] = []


def _dshow_devices() -> list[tuple[str, str]]:
    logs = []
    prev = av.logging.get_level()
    try:
        av.logging.set_level(av.logging.INFO)  # FFmpeg solo lista en su log
        with av.logging.Capture(True) as logs:
            try:
                av.open("dummy", format="dshow", options={"list_devices": "true"})
            except Exception:
                pass
    except Exception as e:
        log.warning("No se pudo listar las cámaras con FFmpeg: %s", e)
    finally:
        av.logging.set_level(prev)
    lines = _log_lines(logs)
    devs = parse_dshow(lines)
    if not devs:
        log.warning("FFmpeg no listó cámaras (dshow). Salida: %s", " | ".join(lines)[:2000] or "(vacía)")
        devs = [(n, "") for n in _windows_pnp_cameras()]
    log.info("Cámaras (Windows): %s", [n for n, _ in devs] or "ninguna")
    _dshow_cache[:] = devs
    return devs


def list_cameras() -> list[str]:
    """Nombres de cámaras (mejor esfuerzo; FFmpeg las lista en su log)."""
    fmt = _platform_input()
    if fmt == "v4l2":
        return sorted(glob.glob("/dev/video*"))
    if fmt not in av.formats_available:
        log.warning("Este FFmpeg no trae el dispositivo de entrada %s", fmt)
        return []
    if fmt == "dshow":
        return [n for n, _ in _dshow_devices()]
    names: list[str] = []
    prev = av.logging.get_level()
    logs = []
    try:
        av.logging.set_level(av.logging.INFO)
        with av.logging.Capture(True) as logs:
            try:
                av.open("", format=fmt, options={"list_devices": "true"})
            except Exception:
                pass
    except Exception:
        return []
    finally:
        av.logging.set_level(prev)
    section_video = False
    for msg in _log_lines(logs):  # avfoundation: "[0] FaceTime HD Camera"
        if "video devices" in msg.lower():
            section_video = True
            continue
        if "audio devices" in msg.lower():
            section_video = False
        m = re.search(r"\[(\d+)\]\s+(.+?)(\s+\[uid:.*)?$", msg)
        if section_video and m and not m.group(2).lower().startswith("capture screen"):
            names.append(m.group(2).strip())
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
            devs = _dshow_devices()
            if not devs:
                raise RuntimeError("Windows no encuentra ninguna cámara (¿está conectada y sin usar por otra app?)")
            name, alt = devs[min(self.device, len(devs) - 1)]
            return self._open_dshow(name, alt)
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

    # Se envía a 640×360: pedir 1280×720 obliga a decodificar (suele ser MJPEG) y
    # reducir el triple de píxeles para nada. 720p queda como último recurso.
    ATTEMPTS = [{"framerate": "30", "video_size": "640x360"}, {"framerate": "30", "video_size": "640x480"},
                {"framerate": "15", "video_size": "640x480"}, {"framerate": "30", "video_size": "1280x720"},
                {"framerate": "30"}, {}]

    def _open_dshow(self, name: str, alt: str):
        """Windows: probar por nombre alternativo (@device_pnp_…, inmune a acentos) y por nombre."""
        last = None
        for target in [t for t in (alt, name) if t]:
            for opts in self.ATTEMPTS:
                try:
                    c = av.open(f"video={target}", format="dshow", options={"rtbufsize": "64M", **opts})
                    log.info("Cámara abierta: %s %s", name, opts or "(opciones por defecto)")
                    return c
                except Exception as e:
                    last = e
            log.warning("No se pudo abrir la cámara «%s» como %s: %s", name, target[:60], last)
        raise last or RuntimeError("No se pudo abrir la cámara")

    def _friendly(self, e: Exception) -> str:
        if sys.platform == "darwin":
            return ("No se pudo abrir la cámara. Revisa el permiso en Ajustes del Sistema › "
                    "Privacidad y seguridad › Cámara.")
        return f"No se pudo abrir la cámara: {e}"

    def _loop(self, on_frame: FrameCallback) -> None:
        container = self._open()
        try:
            self._pump(container, on_frame)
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


_mac_screen_cache: list[int] = []


def _mac_screens() -> list[int]:
    """Índices de dispositivo de AVFoundation para «Capture screen 0, 1…» (macOS)."""
    if _mac_screen_cache:
        return _mac_screen_cache
    logs = []
    prev = av.logging.get_level()
    try:
        av.logging.set_level(av.logging.INFO)
        with av.logging.Capture(True) as logs:
            try:
                av.open("", format="avfoundation", options={"list_devices": "true"})
            except Exception:
                pass
    except Exception:
        return []
    finally:
        av.logging.set_level(prev)
    found = {}
    for msg in _log_lines(logs):
        m = re.search(r"\[(\d+)\]\s+Capture screen (\d+)", msg)
        if m:
            found[int(m.group(2))] = int(m.group(1))
    _mac_screen_cache[:] = [found[k] for k in sorted(found)]
    return _mac_screen_cache


class ScreenSource(VideoSource):
    kind = "screen"

    def __init__(self, fps: int, monitor: int = 1) -> None:
        super().__init__(fps)
        self.monitor = monitor
        self.native = False  # captura del sistema (macOS) en vez de mss
        self.cheap_capture = False

    def _friendly(self, e: Exception) -> str:
        if sys.platform == "darwin":
            return ("No se pudo capturar la pantalla. Revisa el permiso en Ajustes del Sistema › "
                    "Privacidad y seguridad › Grabación de pantalla.")
        return f"No se pudo capturar la pantalla: {e}"

    def _loop(self, on_frame: FrameCallback) -> None:
        if sys.platform == "darwin" and "avfoundation" in av.formats_available and not os.environ.get("LANSPEAK_SCREEN_MSS"):
            delivered = False

            def counted(frame: av.VideoFrame) -> None:
                nonlocal delivered
                delivered = True
                on_frame(frame)
            try:
                self._loop_native(counted)
                return
            except Exception as e:
                if delivered:
                    raise
                log.warning("La captura de pantalla del sistema no funcionó (%s): se usa la alternativa", e)
        self._loop_mss(on_frame)

    def _loop_native(self, on_frame: FrameCallback) -> None:
        """macOS: AVFoundation entrega la pantalla ya en YUV y con el puntero; cuesta
        la décima parte de CPU que copiarla píxel a píxel."""
        screens = _mac_screens()
        if not screens:
            raise RuntimeError("AVFoundation no ofrece captura de pantalla")
        idx = screens[self.monitor - 1] if 0 < self.monitor <= len(screens) else screens[0]
        rate = str(max(5, min(30, round(self.fps))))
        container = None
        for opts in ({"framerate": rate, "capture_cursor": "1", "pixel_format": "nv12"},
                     {"framerate": rate, "capture_cursor": "1"}):
            try:
                container = av.open(f"{idx}:none", format="avfoundation", options=opts)
                break
            except Exception as e:
                err = e
        if container is None:
            raise err
        self.native = self.cheap_capture = True
        try:
            self._pump(container, on_frame, even=True)
        finally:
            container.close()

    def _loop_mss(self, on_frame: FrameCallback) -> None:
        import mss

        from app.core.video import cursor
        self.native, self.cheap_capture = False, False
        make = getattr(mss, "MSS", None) or mss.mss
        # En Linux mss puede añadir el puntero real; en Windows se dibuja una flecha
        kwargs = {"with_cursor": True} if sys.platform.startswith("linux") else {}
        try:
            sct = make(**kwargs)
        except Exception:
            sct = make()
        with sct:
            mons = sct.monitors
            mon = mons[self.monitor] if 0 < self.monitor < len(mons) else mons[1 if len(mons) > 1 else 0]

            def grab():
                shot = sct.grab(mon)
                arr = np.frombuffer(shot.raw, np.uint8).reshape(shot.height, shot.width, 4)  # sin copia
                pos = cursor.position()
                if pos is not None and arr.flags.writeable:
                    cursor.draw(arr, pos[0] - mon["left"], pos[1] - mon["top"])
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

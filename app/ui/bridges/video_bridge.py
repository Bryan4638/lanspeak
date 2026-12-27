"""Video en la interfaz: elemento QML que pinta frames + puente `video`."""

from __future__ import annotations

import asyncio

import numpy as np
from PySide6.QtCore import Property, QObject, QRectF, Qt, Signal, Slot
from PySide6.QtGui import QImage, QPainter
from PySide6.QtQuick import QQuickPaintedItem

from app.core import video as V
from app.core.node import Node
from app.core.video.sources import list_cameras, list_screens
from app.ui.bridges.peers_model import PeersModel, avatar_color


class FrameHub:
    """Último frame de cada flujo ("me" o peer_id) y las vistas que lo muestran."""

    BOX_STEP = 32  # el tamaño pedido se redondea hacia arriba: al redimensionar no se pide uno por píxel

    def __init__(self) -> None:
        self.latest: dict[str, tuple[QImage, np.ndarray, bool]] = {}
        self.views: set[VideoView] = set()
        self.on_box = None  # (stream, (ancho, alto, recortar) | None): tamaño al que se pinta cada flujo
        self._boxes: dict[str, tuple[int, int, bool]] = {}

    def view_changed(self, stream: str) -> None:
        """Una vista de `stream` cambió de tamaño, apareció o desapareció: pedir los
        frames al tamaño de la mayor que lo muestra (los escala el hilo del decodificador)."""
        if not stream or stream == "me":
            return
        w = h = 0
        cover = False
        for v in list(self.views):
            try:
                if v.streamId != stream or not v.isVisible():
                    continue
                vw, vh = v.pixel_size()
            except RuntimeError:
                self.views.discard(v)
                continue
            w, h, cover = max(w, vw), max(h, vh), cover or v.cover
        step = self.BOX_STEP
        box = (-(-w // step) * step, -(-h // step) * step, cover) if w > 0 and h > 0 else None
        if box != self._boxes.get(stream):
            if box is None:
                self._boxes.pop(stream, None)
            else:
                self._boxes[stream] = box
            if self.on_box:
                self.on_box(stream, box)

    def push(self, stream: str, rgba: np.ndarray, mirror: bool) -> None:
        h, w = rgba.shape[:2]
        img = QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888)  # sin copiar (arr vive con ella)
        self.latest[stream] = (img, rgba, mirror)
        for v in list(self.views):
            try:
                if v.streamId == stream:
                    v.set_frame(img, mirror)
            except RuntimeError:  # vista destruida
                self.views.discard(v)

    def clear(self, stream: str) -> None:
        if self.latest.pop(stream, None):
            for v in list(self.views):
                try:
                    if v.streamId == stream:
                        v.set_frame(None, False)
                except RuntimeError:
                    self.views.discard(v)


HUB = FrameHub()


class VideoView(QQuickPaintedItem):
    """`VideoView { streamId: "me" }` en QML. `cover`: recorta para llenar."""
    streamChanged = Signal()
    frameChanged = Signal()
    coverChanged = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._stream = ""
        self._img: QImage | None = None
        self._mirror = False
        self._cover = False
        self.setRenderTarget(QQuickPaintedItem.RenderTarget.FramebufferObject)
        self.setAntialiasing(False)
        HUB.views.add(self)
        self.destroyed.connect(self._gone)
        for sig in (self.widthChanged, self.heightChanged, self.visibleChanged, self.windowChanged):
            sig.connect(self._resized)

    def _gone(self, *_) -> None:
        HUB.views.discard(self)
        HUB.view_changed(self._stream)

    def _resized(self, *_) -> None:
        HUB.view_changed(self._stream)

    def pixel_size(self) -> tuple[int, int]:
        """Tamaño de la vista en píxeles reales de la pantalla."""
        win = self.window()
        dpr = win.effectiveDevicePixelRatio() if win else 1.0
        return int(self.width() * dpr + 0.5), int(self.height() * dpr + 0.5)

    def _get_stream(self) -> str:
        return self._stream

    def _set_stream(self, s: str) -> None:
        if s != self._stream:
            old, self._stream = self._stream, s
            img = HUB.latest.get(s)
            self.set_frame(img[0] if img else None, img[2] if img else False)
            self.streamChanged.emit()
            HUB.view_changed(old)
            HUB.view_changed(s)

    streamId = Property(str, _get_stream, _set_stream, notify=streamChanged)

    def _get_cover(self) -> bool:
        return self._cover

    def _set_cover(self, v: bool) -> None:
        if v != self._cover:
            self._cover = v
            self.coverChanged.emit()
            self.update()
            HUB.view_changed(self._stream)

    cover = Property(bool, _get_cover, _set_cover, notify=coverChanged)

    @Property(bool, notify=frameChanged)
    def hasFrame(self) -> bool:
        return self._img is not None

    def set_frame(self, img: QImage | None, mirror: bool) -> None:
        had = self._img is not None
        self._img, self._mirror = img, mirror
        if had != (img is not None):
            self.frameChanged.emit()
        self.update()

    def paint(self, p: QPainter) -> None:
        img = self._img
        if img is None or img.isNull():
            return
        W, H = self.width(), self.height()
        iw, ih = img.width(), img.height()
        if W <= 0 or H <= 0 or iw <= 0 or ih <= 0:
            return
        s = max(W / iw, H / ih) if self._cover else min(W / iw, H / ih)
        dw, dh = iw * s, ih * s
        target = QRectF((W - dw) / 2, (H - dh) / 2, dw, dh)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)  # opaco: copiar sin mezclar
        if self._mirror:
            p.translate(W, 0)
            p.scale(-1, 1)
        p.drawImage(target, img)


class VideoBridge(QObject):
    changed = Signal()
    devicesChanged = Signal()
    error = Signal(str)

    def __init__(self, node: Node, peers_model: PeersModel, parent=None) -> None:
        super().__init__(parent)
        self._node = node
        self._v = node.video
        self._peers = peers_model
        self._tasks: set[asyncio.Task] = set()
        self._cameras: list[str] = []
        self._screens: list[str] = []
        self._v.on_frame.append(HUB.push)
        HUB.on_box = self._v.set_view_box
        self._v.on_changed.append(self._changed)
        self._v.on_error.append(self.error.emit)
        node.voice.on_call.append(lambda c: self._changed())
        node.rooms.on_changed.append(self._changed)

    def _changed(self) -> None:
        live = set(self._v.streams())
        for s in list(HUB.latest):
            if s == "me" and not self._v.my_kind:
                HUB.clear(s)
            elif s != "me" and s not in live:
                HUB.clear(s)
        self.changed.emit()

    def _run(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def _name(self, pid: str) -> str:
        p = self._peers.get(pid)
        return p.name if p else "Colega"

    # ------------------------------------------------------------ propiedades
    @Property(str, notify=changed)
    def myVideo(self) -> str:
        return self._v.my_kind or ""

    @Property(str, notify=changed)
    def context(self) -> str:
        return self._v.context or ""

    @Property(list, notify=changed)
    def tiles(self) -> list:
        """Mosaicos del contexto activo: [{stream, peerId, name, kind, color, me, live}]."""
        me = self._node.identity.peer_id
        live = set(self._v.streams())
        out = []
        ctx = self._v.context
        if ctx == "call":
            c = self._node.voice.call
            if c and c.peer_video:
                out.append({"stream": c.peer_id, "peerId": c.peer_id, "name": self._name(c.peer_id),
                            "kind": c.peer_video, "color": avatar_color(c.peer_id), "me": False,
                            "live": c.peer_id in live})
        elif ctx == "room":
            for pid, kind in self._v.room_videos()[:V.MAX_ROOM_VIDEOS]:
                if pid != me:
                    out.append({"stream": pid, "peerId": pid, "name": self._name(pid), "kind": kind,
                                "color": avatar_color(pid), "me": False, "live": pid in live})
        if self._v.my_kind:
            out.append({"stream": "me", "peerId": me, "name": "Tú", "kind": self._v.my_kind,
                        "color": avatar_color(me), "me": True, "live": True})
        return out

    @Property(int, constant=True)
    def maxVideos(self) -> int:
        return V.MAX_ROOM_VIDEOS

    @Property(int, notify=changed)
    def slotsFree(self) -> int:
        return self._v.slots_free() if self._v.context == "room" else 1

    @Property(list, notify=devicesChanged)
    def cameras(self) -> list:
        return self._cameras or ["Cámara predeterminada"]

    @Property(list, notify=devicesChanged)
    def screens(self) -> list:
        return self._screens or ["Pantalla principal"]

    @Property(int, notify=devicesChanged)
    def cameraIndex(self) -> int:
        return self._v.camera_device

    @Property(int, notify=devicesChanged)
    def screenIndex(self) -> int:
        return max(0, self._v.screen_monitor - 1)

    QUALITIES = ["fluid", "balanced", "sharp"]

    @Property(int, notify=devicesChanged)
    def screenQualityIndex(self) -> int:
        q = self._v.screen_quality
        return self.QUALITIES.index(q) if q in self.QUALITIES else 1

    @Slot(int)
    def setScreenQuality(self, i: int) -> None:
        if 0 <= i < len(self.QUALITIES):
            q = self.QUALITIES[i]
            self._node.db.set("video.screen_quality", q)
            self._run(self._v.set_screen_quality(q))
            self.devicesChanged.emit()

    # --------------------------------------------------------------- acciones
    @Slot()
    def toggleCamera(self) -> None:
        self._run(self._v.toggle("camera"))

    @Slot()
    def toggleScreen(self) -> None:
        self._run(self._v.toggle("screen"))

    @Slot()
    def stop(self) -> None:
        self._run(self._v.stop())

    @Slot(int)
    def setCamera(self, i: int) -> None:
        self._v.camera_device = max(0, i)
        self._node.db.set("video.camera", str(self._v.camera_device))
        self.devicesChanged.emit()
        if self._v.my_kind == "camera":  # reabrir con la nueva cámara
            self._run(self._restart("camera"))

    @Slot(int)
    def setScreen(self, i: int) -> None:
        self._v.screen_monitor = max(0, i) + 1
        self.devicesChanged.emit()
        if self._v.my_kind == "screen":
            self._run(self._restart("screen"))

    async def _restart(self, kind: str) -> None:
        await self._v.stop()
        await self._v.start(kind)

    @Slot()
    def refreshDevices(self) -> None:
        async def go():
            loop = asyncio.get_running_loop()
            self._cameras = await loop.run_in_executor(None, list_cameras)
            self._screens = await loop.run_in_executor(None, list_screens)
            self.devicesChanged.emit()
        self._run(go())

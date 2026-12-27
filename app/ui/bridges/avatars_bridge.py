"""Puente QML de los avatares: lo que dibuja Avatar.qml y el editor del perfil."""

from __future__ import annotations

import asyncio
import json
import logging

from PySide6.QtCore import Property, QBuffer, QByteArray, QIODevice, QObject, QRect, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QImage

from app.core import avatars as av
from app.core.node import Node

log = logging.getLogger(__name__)

PHOTO_SIZE = 256
TARGET = 24 * 1024


def image_ok(data: bytes) -> bool:
    img = QImage()
    return img.loadFromData(QByteArray(data)) and 0 < img.width() <= 1024 and 0 < img.height() <= 1024


def make_photo(path: str) -> bytes | None:
    """Recorta al centro en cuadrado, 256×256 y JPEG lo bastante pequeño (≤ 64 KB)."""
    img = QImage(path)
    if img.isNull():
        return None
    side = min(img.width(), img.height())
    img = img.copy(QRect((img.width() - side) // 2, (img.height() - side) // 2, side, side))
    img = img.scaled(PHOTO_SIZE, PHOTO_SIZE, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    img = img.convertToFormat(QImage.Format_RGB32)
    best = None
    for q in (88, 80, 70, 60, 50, 40, 30):
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "JPEG", q)
        best = bytes(buf.data())
        if len(best) <= TARGET:
            break
    return best if best and len(best) <= av.MAX_PHOTO else None


class AvatarsBridge(QObject):
    changed = Signal()      # cualquier avatar cambió (revision sube)
    error = Signal(str)

    def __init__(self, node: Node, parent=None) -> None:
        super().__init__(parent)
        self._node = node
        self._svc = node.avatars
        self._svc.image_ok = image_ok
        self._rev = 0
        self._svc.on_changed.append(lambda pid: self._bump())
        self._tasks: set[asyncio.Task] = set()

    def _bump(self) -> None:
        self._rev += 1
        self.changed.emit()

    @Property(int, notify=changed)
    def revision(self) -> int:
        return self._rev

    @Property(str, constant=True)
    def myId(self) -> str:
        return self._node.identity.peer_id

    @Property("QVariantList", constant=True)
    def icons(self) -> list:
        return av.ICONS

    @Property("QVariantList", constant=True)
    def palette(self) -> list:
        return av.PALETTE

    @Property("QVariantList", constant=True)
    def roomIcons(self) -> list:
        return av.ROOM_ICONS

    @Slot(str, result=str)
    def preparePhoto(self, url: str) -> str:
        """Recorta y comprime una imagen para usarla de icono de sala; devuelve su hash
        (vacío si no se pudo). Se guarda ya, para la vista previa y para servirla después."""
        u = QUrl(url)
        data = make_photo(u.toLocalFile() if u.isLocalFile() else url)
        h = self._svc.store_photo(data) if data else None
        if not h:
            self.error.emit("No se pudo usar esa imagen")
            return ""
        return h

    @Slot(str, result="QVariantMap")
    def look(self, peer_id: str) -> dict:
        """{type, color, emoji, icon, photo(url)} para Avatar.qml."""
        spec = dict(self._svc.spec(peer_id)) if peer_id else {"type": "initials", "color": "", "emoji": "", "icon": "", "hash": ""}
        photo = ""
        if spec["type"] == "photo":
            if self._svc.has_photo(spec["hash"]):
                photo = QUrl.fromLocalFile(str(self._svc.photo_path(spec["hash"]))).toString()
            else:
                spec["type"] = "initials"  # aún no ha llegado la foto
        spec["photo"] = photo
        return spec

    def _run(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    @Slot(str)
    def setMine(self, spec_json: str) -> None:
        """Iniciales, emoji o icono: {"type", "color", "emoji", "icon"}."""
        try:
            spec = json.loads(spec_json)
        except ValueError:
            return
        if spec.get("type") == "photo":  # reutiliza la foto actual con otro color
            spec["hash"] = self._svc.mine.get("hash", "")
        self._run(self._svc.set_mine(spec))

    @Slot(str)
    def setPhoto(self, url: str) -> None:
        u = QUrl(url)
        data = make_photo(u.toLocalFile() if u.isLocalFile() else url)
        if not data:
            self.error.emit("No se pudo usar esa imagen como foto de perfil")
            return
        self._run(self._svc.set_mine({"type": "photo", "color": self._svc.mine.get("color", "")}, data))

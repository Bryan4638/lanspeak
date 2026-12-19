"""Puente QML ↔ actualizaciones (aviso en la barra lateral, ventana de novedades y Ajustes)."""

from __future__ import annotations

import asyncio
import time

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from app import config
from app.core.node import Node


def _ago(ts: float | None) -> str:
    if ts is None:
        return "nunca"
    s = int(time.time() - ts)
    if s < 60:
        return "ahora mismo"
    if s < 3600:
        return f"hace {s // 60} min"
    if s < 86400:
        return f"hace {s // 3600} h"
    return f"hace {s // 86400} d"


class UpdatesBridge(QObject):
    changed = Signal()

    def __init__(self, node: Node) -> None:
        super().__init__()
        self._u = node.updates
        self._dismissed = ""
        self._checked_manually = False
        self._tasks: set[asyncio.Task] = set()
        self._u.on_changed.append(self.changed.emit)

    def _run(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    # ---------------------------------------------------------- propiedades
    @Property(str, notify=changed)
    def state(self) -> str:
        return self._u.state

    @Property(str, constant=True)
    def currentVersion(self) -> str:
        return config.APP_VERSION

    @Property(str, notify=changed)
    def latestVersion(self) -> str:
        return self._u.latest_version

    @Property(bool, notify=changed)
    def available(self) -> bool:
        return self._u.available

    @Property(bool, notify=changed)
    def required(self) -> bool:
        return self._u.required

    @Property(str, notify=changed)
    def notes(self) -> str:
        return self._u.notes

    @Property(float, notify=changed)
    def progress(self) -> float:
        return self._u.progress

    @Property(str, notify=changed)
    def source(self) -> str:
        return self._u.source

    @Property(str, notify=changed)
    def error(self) -> str:
        return self._u.error

    @Property(str, notify=changed)
    def info(self) -> str:
        return self._u.info

    @Property(bool, notify=changed)
    def canInstall(self) -> bool:
        return self._u.can_install[0]

    @Property(str, notify=changed)
    def installHint(self) -> str:
        return self._u.can_install[1]

    @Property(bool, notify=changed)
    def autoCheck(self) -> bool:
        return self._u.auto

    @Property(str, notify=changed)
    def lastCheck(self) -> str:
        return _ago(self._u.last_check)

    @Property(bool, notify=changed)
    def upToDate(self) -> bool:
        """Tras una comprobación manual sin novedades: para decir «tienes la última versión»."""
        return self._checked_manually and self._u.last_check is not None and not self._u.available \
            and self._u.state == "idle" and not self._u.error

    @Property(bool, notify=changed)
    def showBanner(self) -> bool:
        u = self._u
        if not u.available:
            return False
        if u.state in ("downloading", "ready", "installing") or u.required:
            return True
        return self._dismissed != u.latest_version

    # --------------------------------------------------------------- acciones
    @Slot()
    def check(self) -> None:
        self._checked_manually = True
        self._run(self._u.check(manual=True))

    @Slot()
    def download(self) -> None:
        self._u.download()

    @Slot()
    def cancel(self) -> None:
        self._u.cancel()

    @Slot()
    def install(self) -> None:
        self._u.install()

    @Slot()
    def dismiss(self) -> None:
        self._dismissed = self._u.latest_version
        self.changed.emit()

    @Slot()
    def openReleasePage(self) -> None:
        QDesktopServices.openUrl(QUrl(self._u.release_url))

    @Slot(bool)
    def setAutoCheck(self, on: bool) -> None:
        self._u.set_auto(on)

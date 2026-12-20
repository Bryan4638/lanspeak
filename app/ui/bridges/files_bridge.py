"""Puente QML para archivos (expuesto como `files`) + roles para los modelos de chat."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from app.core.files import Transfer
from app.core.node import Node

FILE_ROLES = ["fid", "fileStatus", "fileSize", "fileDone", "fileSpeed", "fileError", "fileImage",
              "fileUrl", "fileDownloads", "fileExt"]


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def file_role(t: Transfer | None, fid: str | None, role: str):
    """Valor de un rol de archivo para un mensaje (vacío si no es un archivo)."""
    if role == "fid":
        return fid or ""
    if not t:
        return {"fileStatus": "", "fileSize": "", "fileDone": 0.0, "fileSpeed": "", "fileError": "",
                "fileImage": False, "fileUrl": "", "fileDownloads": 0, "fileExt": ""}.get(role)
    if role == "fileStatus":
        return t.status
    if role == "fileSize":
        return human_size(t.size)
    if role == "fileDone":
        return 1.0 if t.size == 0 and t.status == "completed" else (t.done / t.size if t.size else 0.0)
    if role == "fileSpeed":
        return f"{human_size(t.speed)}/s" if t.speed > 0 else ""
    if role == "fileError":
        return t.error or ""
    if role == "fileImage":
        return t.is_image
    if role == "fileUrl":
        ready = t.outgoing or t.status == "completed"
        return QUrl.fromLocalFile(t.path).toString() if ready and t.path and Path(t.path).exists() else ""
    if role == "fileDownloads":
        return t.downloads
    if role == "fileExt":
        return Path(t.name).suffix.lower().lstrip(".")
    return None


class FilesBridge(QObject):
    error = Signal(str)
    transferCompleted = Signal(str, str)  # (nombre, quién) para avisos

    def __init__(self, node: Node, refresh, parent=None) -> None:
        super().__init__(parent)
        self._node = node
        self._f = node.files
        self._refresh = refresh  # callable(fid): refresca la fila en los modelos de chat
        self._tasks: set[asyncio.Task] = set()
        self._f.on_update.append(self._updated)

    def _updated(self, t: Transfer) -> None:
        self._refresh(t.fid)

    def _run(self, coro) -> None:
        async def wrapped():
            try:
                await coro
            except FileNotFoundError:
                self.error.emit("No se encontró el archivo")
            except Exception as e:
                self.error.emit(f"Error con el archivo: {e}")
        t = asyncio.ensure_future(wrapped())
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    @staticmethod
    def _path(url_or_path: str) -> str:
        u = QUrl(url_or_path)
        return u.toLocalFile() if u.isLocalFile() else url_or_path

    @Slot(str, str)
    def sendToPeer(self, peer_id: str, url: str) -> None:
        self._run(self._f.send_file(peer_id, self._path(url)))

    @Slot(str)
    def shareInRoom(self, url: str) -> None:
        self._run(self._f.share_in_room(self._path(url)))

    @Slot(str)
    def accept(self, fid: str) -> None:
        self._f.accept(fid)

    @Slot(str)
    def decline(self, fid: str) -> None:
        self._run(self._f.decline(fid))

    @Slot(str)
    def cancel(self, fid: str) -> None:
        self._run(self._f.cancel(fid))

    @Slot(str)
    def pause(self, fid: str) -> None:
        self._run(self._f.pause(fid))

    @Slot(str)
    def resume(self, fid: str) -> None:
        self._f.resume(fid)

    @Slot(str)
    def open(self, fid: str) -> None:
        t = self._f.get(fid)
        if t and t.path and Path(t.path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(t.path))

    @Slot(str)
    def showInFolder(self, fid: str) -> None:
        t = self._f.get(fid)
        if not t or not t.path or not Path(t.path).exists():
            return
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", "-R", t.path])
            elif sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", t.path])
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(t.path).parent)))
        except OSError:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(t.path).parent)))

    @Slot()
    def openDownloads(self) -> None:
        d = self._node.settings.download_dir
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

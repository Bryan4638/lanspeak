"""Puente QML para archivos (expuesto como `files`) + roles para los modelos de chat."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QMimeData, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication, QImage

from app.core import stream
from app.core.files import Transfer
from app.core.node import Node

FILE_ROLES = ["fid", "fileStatus", "fileSize", "fileDone", "fileSpeed", "fileError", "fileImage",
              "fileUrl", "fileDownloads", "fileExt", "fileKind"]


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
                "fileImage": False, "fileUrl": "", "fileDownloads": 0, "fileExt": "", "fileKind": ""}.get(role)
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
    if role == "fileKind":
        return t.kind
    return None


class FilesBridge(QObject):
    error = Signal(str)
    info = Signal(str)
    transferCompleted = Signal(str, str)  # (nombre, quién) para avisos

    def __init__(self, node: Node, refresh, parent=None) -> None:
        super().__init__(parent)
        self._node = node
        self._f = node.files
        self._refresh = refresh  # callable(fid): refresca la fila en los modelos de chat
        self._tasks: set[asyncio.Task] = set()
        self._f.on_update.append(self._updated)
        self._stream: stream.StreamServer | None = None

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

    # ---- Pegar archivos o capturas (Ctrl/Cmd+V en la barra de escritura)
    CLIP_TTL = 30 * 24 * 3600  # las capturas pegadas se guardan un mes (el colega puede reanudar)

    def _clip_dir(self) -> Path:
        d = self._node.settings.data_dir / "pegados"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def clean_pasted(self) -> None:
        try:
            for f in self._clip_dir().glob("*.png"):
                if time.time() - f.stat().st_mtime > self.CLIP_TTL:
                    f.unlink(missing_ok=True)
        except OSError:
            pass

    def pasted(self, md: QMimeData | None, image: QImage | None = None) -> dict:
        """Qué trae el portapapeles: archivos locales, una imagen (se guarda en PNG) o nada."""
        if md is None:
            return {"kind": "none"}
        paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
        paths = [p for p in paths if Path(p).is_file()]
        if paths:
            return {"kind": "files", "urls": [QUrl.fromLocalFile(p).toString() for p in paths],
                    "names": [Path(p).name for p in paths], "sizes": [human_size(Path(p).stat().st_size) for p in paths]}
        if md.hasImage():
            img = image if image is not None else QImage(md.imageData())
            if img.isNull():
                return {"kind": "none"}
            name = f"Captura {datetime.now():%Y-%m-%d %H.%M.%S}.png"
            path = self._clip_dir() / name
            if not img.save(str(path), "PNG"):
                return {"kind": "none"}
            return {"kind": "image", "urls": [QUrl.fromLocalFile(str(path)).toString()], "names": [name],
                    "sizes": [human_size(path.stat().st_size)]}
        return {"kind": "none"}

    @Slot(result="QVariantMap")
    def clipboardFiles(self) -> dict:
        cb = QGuiApplication.clipboard()
        md = cb.mimeData()
        return self.pasted(md, cb.image() if md is not None and md.hasImage() else None)

    @Slot(str)
    def discardPasted(self, url: str) -> None:
        """Cancelar el envío de una captura pegada: borrar el PNG temporal."""
        p = Path(self._path(url))
        if p.parent == self._clip_dir():
            p.unlink(missing_ok=True)

    @Slot(str, str)
    def sendToPeer(self, peer_id: str, url: str) -> None:
        self._run(self._f.send_file(peer_id, self._path(url)))

    @Slot(str)
    def shareInRoom(self, url: str) -> None:
        self._run(self._f.share_in_room(self._path(url)))

    @Slot(str, str)
    def sendVoice(self, peer_id: str, url: str) -> None:
        self._run(self._f.send_file(peer_id, self._path(url), kind="voice"))

    @Slot(str)
    def shareVoiceInRoom(self, url: str) -> None:
        self._run(self._f.share_in_room(self._path(url), kind="voice"))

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

    @Slot(str, result=bool)
    def isVideo(self, name: str) -> bool:
        return stream.is_video(name)

    @Slot(str)
    def play(self, fid: str) -> None:
        """Reproduce un vídeo aunque no haya terminado de bajar (lo empieza a descargar si hace falta)."""
        t = self._f.get(fid)
        if not t or t.outgoing:
            return
        if t.status == "completed":
            return self.open(fid)
        if t.status in ("offered", "interrupted", "paused", "failed"):
            self._f.accept(fid)

        async def go() -> None:
            if self._stream is None:
                self._stream = stream.StreamServer(self._f)
            await self._stream.start()
            url = self._stream.url(t)
            player = stream.open_in_player(url)
            if player:
                self.info.emit(f"Reproduciendo en {player} mientras se descarga…")
            else:
                QDesktopServices.openUrl(QUrl(url))
                self.info.emit("Reproduciendo en el navegador mientras se descarga (con VLC se ven más formatos)")
        self._run(go())

    def close(self) -> None:
        if self._stream is not None:
            self._run(self._stream.close())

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

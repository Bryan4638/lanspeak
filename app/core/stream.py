"""Reproducir vídeos mientras se descargan.

Un servidor HTTP mínimo, solo en 127.0.0.1 y con un secreto en la URL, sirve
un archivo que se está descargando a un reproductor (VLC, mpv o el navegador)
con peticiones por rangos (`Range: bytes=…`):

- lo ya descargado se lee del .part;
- lo que está a punto de llegar se espera;
- lo que está lejos (el índice `moov` que muchos MP4 guardan al final, o un
  salto adelante en la línea de tiempo) se pide al emisor como un rango aparte
  y se guarda en una caché en memoria.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import shutil
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path
from urllib.parse import quote, unquote

from app.core.files import CHUNK, FileService, Transfer

log = logging.getLogger(__name__)

VIDEO_EXT = {"mp4", "m4v", "mov", "webm", "mkv", "avi", "ogv"}
MIME = {"mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/quicktime", "webm": "video/webm",
        "mkv": "video/x-matroska", "avi": "video/x-msvideo", "ogv": "video/ogg"}
AHEAD = 24 * CHUNK        # a menos de esto del frente de descarga: esperar en vez de pedir aparte
FETCH_BATCH = 4           # bloques por rango pedido al emisor
CACHE_CHUNKS = 64         # caché de rangos sueltos (64 MiB)
WAIT_TIMEOUT = 120.0


def is_video(name: str) -> bool:
    return Path(name).suffix.lower().lstrip(".") in VIDEO_EXT


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """'bytes=a-b' | 'bytes=a-' | 'bytes=-n' → (inicio, fin incluido). None = sin rango/ inválido."""
    if not header or not header.startswith("bytes=") or size <= 0:
        return None
    spec = header[6:].split(",")[0].strip()
    a, _, b = spec.partition("-")
    try:
        if a == "":
            n = int(b)
            if n <= 0:
                return None
            return max(0, size - n), size - 1
        start = int(a)
        end = int(b) if b else size - 1
    except ValueError:
        return None
    if start < 0 or start >= size or end < start:
        return None
    return start, min(end, size - 1)


class StreamServer:
    def __init__(self, files: FileService) -> None:
        self.files = files
        self.secret = os.urandom(16).hex()
        self.port = 0
        self._server: asyncio.base_events.Server | None = None
        self._cache: OrderedDict[tuple[str, int], bytes] = OrderedDict()
        self._fetching: dict[tuple[str, int], tuple[asyncio.Future, int]] = {}  # bloque -> (rango, 1.er bloque)

    async def start(self) -> None:
        if self._server is None:
            self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
            self.port = self._server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None

    def url(self, t: Transfer) -> str:
        return f"http://127.0.0.1:{self.port}/{self.secret}/{t.fid}/{quote(t.name)}"

    # ---------------------------------------------------------------- HTTP
    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            if len(head) > 16384:
                return
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = (lines[0].split(" ") + ["", "", ""])[:3]
            headers = {}
            for ln in lines[1:]:
                k, _, v = ln.partition(":")
                headers[k.strip().lower()] = v.strip()
            await self._respond(writer, method, path, headers)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError,
                ConnectionError, OSError):
            pass  # el reproductor cerró la conexión (al saltar a otro punto, p. ej.)
        except Exception:
            log.exception("Error sirviendo el vídeo")
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def _simple(self, writer, code: str) -> None:
        writer.write(f"HTTP/1.1 {code}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
        await writer.drain()

    async def _respond(self, writer, method: str, path: str, headers: dict) -> None:
        if method not in ("GET", "HEAD"):
            return await self._simple(writer, "405 Method Not Allowed")
        # Solo desde esta máquina y con nuestro nombre de host (evita «DNS rebinding»)
        if headers.get("host") not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            return await self._simple(writer, "403 Forbidden")
        parts = unquote(path.split("?")[0]).lstrip("/").split("/")
        if len(parts) < 2 or not hmac.compare_digest(parts[0], self.secret):
            return await self._simple(writer, "404 Not Found")
        t = self.files.get(parts[1])
        if not t or not t.path or t.status in ("cancelled", "declined", "failed"):
            return await self._simple(writer, "404 Not Found")

        size = t.size
        rng = parse_range(headers.get("range"), size)
        if headers.get("range") and rng is None:
            writer.write(f"HTTP/1.1 416 Range Not Satisfiable\r\nContent-Range: bytes */{size}\r\n"
                         "Content-Length: 0\r\nConnection: close\r\n\r\n".encode())
            return await writer.drain()
        start, end = rng or (0, size - 1)
        mime = MIME.get(Path(t.name).suffix.lower().lstrip("."), "application/octet-stream")
        status = "206 Partial Content" if rng else "200 OK"
        hdr = [f"HTTP/1.1 {status}", f"Content-Type: {mime}", "Accept-Ranges: bytes",
               f"Content-Length: {end - start + 1}", "Cache-Control: no-store", "Connection: close"]
        if rng:
            hdr.append(f"Content-Range: bytes {start}-{end}/{size}")
        writer.write(("\r\n".join(hdr) + "\r\n\r\n").encode())
        await writer.drain()
        if method == "HEAD" or size == 0:
            return
        pos = start
        while pos <= end:
            idx = pos // CHUNK
            data = await self.chunk(t, idx)
            lo = pos - idx * CHUNK
            piece = data[lo: lo + (end - pos + 1)]
            if not piece:
                break
            writer.write(piece)
            await writer.drain()
            pos += len(piece)

    # ------------------------------------------------------------- bloques
    async def chunk(self, t: Transfer, idx: int) -> bytes:
        """Bloque `idx` del archivo: del disco, de la caché, esperando o pidiéndolo al emisor."""
        lo, hi = idx * CHUNK, min(t.size, (idx + 1) * CHUNK)
        loop = asyncio.get_running_loop()
        waited = 0.0
        while True:
            if t.status in ("cancelled", "declined", "failed"):
                raise ConnectionError("descarga cancelada")
            if t.status == "completed" or t.done >= hi:
                data = await loop.run_in_executor(None, _read, t, lo, hi - lo)
                if data is not None and len(data) == hi - lo:
                    return data
            key = (t.fid, idx)
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            if t.status == "transferring" and lo < t.done + AHEAD:
                if waited > WAIT_TIMEOUT:
                    raise ConnectionError("la descarga no avanza")
                await asyncio.sleep(0.15)
                waited += 0.15
                continue
            return await self._fetch(t, idx)

    async def _fetch(self, t: Transfer, idx: int) -> bytes:
        key = (t.fid, idx)
        if key in self._fetching:  # otro rango en curso ya trae este bloque
            fut, first = self._fetching[key]
            return (await asyncio.shield(fut))[idx - first]
        total = (t.size + CHUNK - 1) // CHUNK
        keys = [key]  # bloques seguidos que aún no tenemos ni se están pidiendo
        for i in range(idx + 1, min(total, idx + FETCH_BATCH)):
            if (t.fid, i) in self._cache or (t.fid, i) in self._fetching:
                break
            keys.append((t.fid, i))
        fut = asyncio.ensure_future(self.files.fetch_range(t, idx, len(keys)))
        for k in keys:
            self._fetching[k] = (fut, idx)
        try:
            blocks = await fut
        finally:
            for k in keys:
                self._fetching.pop(k, None)
        for i, b in enumerate(blocks):
            self._cache[(t.fid, idx + i)] = b
        while len(self._cache) > CACHE_CHUNKS:
            self._cache.popitem(last=False)
        return blocks[0]


def _read(t: Transfer, offset: int, n: int) -> bytes | None:
    for p in (Path(t.path + ".part"), Path(t.path)):  # .part mientras baja; el final al completarse
        try:
            with open(p, "rb") as f:
                f.seek(offset)
                return f.read(n)
        except OSError:
            continue
    return None


# ------------------------------------------------------------- reproductor
def find_player() -> list[str] | None:
    """Comando para abrir una URL en VLC o mpv, si están instalados."""
    if sys.platform == "darwin":
        for app in ("VLC", "IINA"):
            if Path(f"/Applications/{app}.app").exists():
                return ["open", "-a", app]
    elif sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            exe = Path(base) / "VideoLAN" / "VLC" / "vlc.exe"
            if exe.exists():
                return [str(exe)]
    for name in ("vlc", "mpv"):
        exe = shutil.which(name)
        if exe:
            return [exe]
    return None


def open_in_player(url: str) -> str | None:
    """Abre la URL en un reproductor instalado. Devuelve su nombre (o None si no hay)."""
    cmd = find_player()
    if not cmd:
        return None
    try:
        subprocess.Popen(cmd + [url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=sys.platform != "win32")
    except OSError as e:
        log.info("No se pudo abrir el reproductor: %s", e)
        return None
    return cmd[-1] if cmd[0] == "open" else Path(cmd[0]).stem

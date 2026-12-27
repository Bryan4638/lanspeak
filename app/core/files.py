"""Transferencia de archivos P2P.

1. OFERTA (por el canal de control cifrado):
     {fid, name, size, port, token, key, room?}
   `token` es de un solo uso y distinto para cada receptor; `key` cifra los datos.
2. DATOS (conexión TCP aparte, para no bloquear chat ni voz):
     receptor → emisor:  {t: file_get, fid, from, token, offset}
     emisor → receptor:  frames cifrados {i, d} de 256 KiB … y al final {end, sha256}
3. VERIFICACIÓN: el receptor calcula SHA-256 del archivo completo y lo compara.
4. REANUDAR: el .part se conserva; se pide desde el último bloque completo.
5. RANGOS: {file_get ..., offset, count} sirve solo `count` bloques (sin el
   SHA-256 final ni cambiar el estado). Lo usa la reproducción mientras se
   descarga para pedir el índice de un vídeo (al final) o saltar adelante.

Estados:
  saliente: offered → transferring → completed | declined | cancelled | failed
            (en salas: "shared", se sirve a cada miembro que lo pida)
  entrante: offered → transferring → completed | interrupted | paused | declined | cancelled | failed
            (paused: el usuario la detuvo; el .part se conserva y se puede reanudar.
             Los .part en pausa sin tocar en PAUSED_TTL (7 días) se borran al arrancar.)
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path


import struct
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from nacl import bindings as sodium
from nacl.exceptions import CryptoError

from app.core import protocol
from app.core.peers import PeerManager, PeerState
from app.storage.db import Database

log = logging.getLogger(__name__)

CHUNK = 1024 * 1024
PIPELINE = 6  # bloques cifrándose/descifrándose en paralelo
MAX_RANGE_CHUNKS = 16  # un rango pide como mucho 16 MiB
END_INDEX = 2**64 - 1  # bloque final: lleva el SHA-256

# libsodium suelta el GIL mientras cifra: varios hilos cifran bloques a la vez
# sin bloquear el hilo principal (interfaz y voz).
_crypto_pool = ThreadPoolExecutor(max_workers=min(PIPELINE, os.cpu_count() or 2), thread_name_prefix="lanspeak-crypto")


def seal_chunk(key: bytes, index: int, data: bytes) -> bytes:
    """XChaCha20-Poly1305: nonce aleatorio ‖ cifrado. El índice va autenticado (AD)."""
    nonce = os.urandom(24)
    return nonce + sodium.crypto_aead_xchacha20poly1305_ietf_encrypt(data, struct.pack(">Q", index), nonce, key)


def open_chunk(key: bytes, index: int, frame: bytes) -> bytes:
    return sodium.crypto_aead_xchacha20poly1305_ietf_decrypt(frame[24:], struct.pack(">Q", index), frame[:24], key)
PROGRESS_INTERVAL = 0.2
AUTO_ACCEPT_IMAGES = 10 * 1024 * 1024  # imágenes pequeñas se aceptan solas (vista previa)
AUTO_ACCEPT_VOICE = 2 * 1024 * 1024    # mensajes de voz: se descargan solos
PAUSED_TTL = 7 * 24 * 3600  # s: los .part en pausa se borran pasada una semana
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}

FILE_OFFER = "file_offer"
FILE_DECLINE = "file_decline"
FILE_CANCEL = "file_cancel"
FILE_DONE = "file_done"  # el receptor confirma que lo tiene completo y verificado
FILE_GET = "file_get"  # primer frame de una conexión de datos


@dataclass
class Transfer:
    fid: str
    peer_id: str  # el otro extremo ("" en ofertas salientes de sala)
    room_id: str | None
    outgoing: bool
    name: str
    size: int
    path: str  # saliente: origen; entrante: destino final
    status: str
    done: int = 0
    token: bytes = b""
    key: bytes = b""
    port: int = 0
    sha256: str | None = None
    ts: float = field(default_factory=time.time)
    error: str | None = None
    kind: str = ""  # "" archivo · "voice" mensaje de voz (.ogg Opus)
    # en memoria
    speed: float = 0.0  # bytes/s
    downloads: int = 0  # salientes de sala: cuántos lo han descargado

    def row(self) -> dict:
        d = asdict(self)
        d.pop("speed")
        d.pop("downloads")
        d["outgoing"] = int(self.outgoing)
        return d

    @property
    def is_image(self) -> bool:
        return Path(self.name).suffix.lower() in IMAGE_EXT


def safe_name(name: str) -> str:
    name = os.path.basename(str(name).replace("\\", "/")).strip()
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", name).lstrip(".")
    return (name or "archivo")[:180]


def unique_path(folder: Path, name: str) -> Path:
    p = folder / name
    stem, suffix, n = p.stem, p.suffix, 1
    while p.exists() or p.with_name(p.name + ".part").exists():
        p = folder / f"{stem} ({n}){suffix}"
        n += 1
    return p


def receiver_token(master: bytes, receiver_id: str) -> bytes:
    return hashlib.blake2b(receiver_id.encode(), key=master, digest_size=32).digest()


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


class FileService:
    def __init__(self, peers: PeerManager, db: Database, download_dir: Path) -> None:
        self.peers = peers
        self.db = db
        self.download_dir = download_dir
        self.transfers: dict[str, Transfer] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._hashes: dict[str, asyncio.Future] = {}

        # Integraciones (las conecta Node)
        self.add_chat_message: Callable[[str, str, str, bool], None] = lambda *a: None  # (peer, fid, name, out)
        self.add_room_message: Callable[[str, str, str, str, str], None] = lambda *a: None  # (room, sender, name_s, fid, name)
        self.room_members: Callable[[], tuple[str | None, list[str]]] = lambda: (None, [])
        self.peer_name: Callable[[str], str] = lambda pid: pid[:8]

        self.on_update: list[Callable[[Transfer], None]] = []
        self.voice_dir: Path | None = None  # mis grabaciones de voz (se borran al olvidarlas)

        peers.on_message(FILE_OFFER, self._rx_offer)
        peers.on_message(FILE_DECLINE, self._rx_decline)
        peers.on_message(FILE_CANCEL, self._rx_cancel)
        peers.on_message(FILE_DONE, self._rx_done)
        peers.on_raw_connection(FILE_GET, self._serve)
        peers.on_update(self._peer_updated)
        self._load()

    # ------------------------------------------------------------- estado
    def _load(self) -> None:
        for row in self.db.files():
            row["outgoing"] = bool(row["outgoing"])
            t = Transfer(**row)
            if t.outgoing and t.room_id:
                t.downloads = self.db.download_count(t.fid)
            if t.status == "paused" and self._part_age(t) > PAUSED_TTL:
                self._remove_part(t)  # pausa abandonada
                t.status, t.done = "cancelled", 0
                self._save(t)
            if not t.outgoing and t.status == "transferring":
                t.status = "interrupted"  # la app se cerró a mitad
            if t.outgoing and t.status == "transferring":
                t.status = "offered"
            self.transfers[t.fid] = t

    def _save(self, t: Transfer) -> None:
        self.db.save_file(t.row())

    def _emit(self, t: Transfer) -> None:
        for cb in self.on_update:
            cb(t)

    def _set(self, t: Transfer, status: str, error: str | None = None) -> None:
        t.status, t.error = status, error
        if status != "transferring":
            t.speed = 0.0
        self._save(t)
        self._emit(t)

    def get(self, fid: str) -> Transfer | None:
        return self.transfers.get(fid)

    # ============================================================ enviar
    def _new_outgoing(self, path: str, peer_id: str, room_id: str | None, kind: str = "") -> Transfer:
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(path)
        t = Transfer(fid=uuid.uuid4().hex, peer_id=peer_id, room_id=room_id, outgoing=True,
                     name=safe_name(p.name), size=p.stat().st_size, path=str(p.resolve()),
                     status="shared" if room_id else "offered", token=os.urandom(32), key=os.urandom(32),
                     port=self.peers.port, kind=kind)
        self.transfers[t.fid] = t
        self._save(t)
        # SHA-256 en segundo plano (se necesita al terminar cada envío)
        self._hashes[t.fid] = asyncio.ensure_future(asyncio.get_running_loop().run_in_executor(None, sha256_file, t.path))
        return t

    def _offer_msg(self, t: Transfer, receiver: str) -> dict:
        msg = {"t": FILE_OFFER, "fid": t.fid, "name": t.name, "size": t.size, "port": t.port,
               "token": receiver_token(t.token, receiver), "key": t.key, "room": t.room_id}
        if t.kind:
            msg["kind"] = t.kind
        return msg

    async def send_file(self, peer_id: str, path: str, kind: str = "") -> Transfer:
        t = self._new_outgoing(path, peer_id, None, kind)
        self.add_chat_message(peer_id, t.fid, t.name, True)
        if not await self.peers.send(peer_id, self._offer_msg(t, peer_id)):
            self._set(t, "failed", "El colega no está conectado")
        self._emit(t)
        return t

    async def share_in_room(self, path: str, kind: str = "") -> Transfer | None:
        room_id, members = self.room_members()
        if not room_id:
            return None
        t = self._new_outgoing(path, "", room_id, kind)
        self.add_room_message(room_id, self.peers.identity.peer_id, self.peers.name, t.fid, t.name)
        for pid in members:
            if pid != self.peers.identity.peer_id:
                await self.peers.send(pid, self._offer_msg(t, pid))
        self._emit(t)
        return t

    async def pause(self, fid: str) -> None:
        """Detiene una descarga conservando lo bajado (se reanuda con `resume`)."""
        t = self.transfers.get(fid)
        if not t or t.outgoing or t.status not in ("transferring", "interrupted"):
            return
        task = self._tasks.pop(fid, None)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        part = self._part(t) if t.path else None
        t.done = part.stat().st_size if part and part.exists() else 0
        self._set(t, "paused")

    async def forget(self, fids: list[str]) -> int:
        """Olvida los archivos de una conversación que se ha vaciado. Devuelve cuántos.

        Lo ya descargado se queda en el disco; una descarga a medias se detiene y se
        borra su .part. Lo que ofrezco yo y aún me pueden pedir (un envío privado sin
        descargar, lo compartido en una sala) se sigue sirviendo: vaciar mi chat no le
        quita el archivo a nadie."""
        gone = 0
        for fid in fids:
            t = self.transfers.get(fid)
            if not t or (t.outgoing and t.status in ("offered", "shared", "transferring")):
                continue
            task = self._tasks.pop(fid, None)
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if not t.outgoing and t.status != "completed":
                self._remove_part(t)
            if t.outgoing and t.kind == "voice" and self.voice_dir and Path(t.path).parent == self.voice_dir:
                try:
                    Path(t.path).unlink(missing_ok=True)  # mi grabación: solo servía para este mensaje
                except OSError:
                    pass
            self.transfers.pop(fid, None)
            self.db.delete_file(fid)
            gone += 1
        return gone

    def _part_age(self, t: Transfer) -> float:
        try:
            return time.time() - self._part(t).stat().st_mtime if t.path else 0.0
        except OSError:
            return 0.0

    async def cancel(self, fid: str) -> None:
        t = self.transfers.get(fid)
        if not t or t.status in ("completed", "cancelled", "declined"):
            return
        task = self._tasks.pop(fid, None)
        if task:
            task.cancel()
        if t.peer_id:
            await self.peers.send(t.peer_id, {"t": FILE_CANCEL, "fid": fid})
        elif t.room_id:  # oferta de sala: avisar a los miembros
            _, members = self.room_members()
            for pid in members:
                await self.peers.send(pid, {"t": FILE_CANCEL, "fid": fid})
        if not t.outgoing:
            self._remove_part(t)
        self._set(t, "cancelled")

    # ============================================================ recibir
    def _rx_offer(self, peer_id: str, m: dict) -> None:
        fid, token, key = m.get("fid"), m.get("token"), m.get("key")
        size, port = m.get("size"), m.get("port")
        if not (isinstance(fid, str) and len(fid) <= 64 and isinstance(token, bytes) and isinstance(key, bytes)
                and len(key) == 32 and isinstance(size, int) and size >= 0 and isinstance(port, int)):
            return
        if fid in self.transfers:
            return
        room = m.get("room") if isinstance(m.get("room"), str) else None
        name = safe_name(m.get("name", ""))
        kind = "voice" if m.get("kind") == "voice" and name.lower().endswith(".ogg") else ""
        t = Transfer(fid=fid, peer_id=peer_id, room_id=room, outgoing=False, name=name,
                     size=size, path="", status="offered", token=token, key=key, port=port, kind=kind)
        self.transfers[fid] = t
        self._save(t)
        if room:
            self.add_room_message(room, peer_id, self.peer_name(peer_id), fid, t.name)
        else:
            self.add_chat_message(peer_id, fid, t.name, False)
        if (t.is_image and t.size <= AUTO_ACCEPT_IMAGES) or (t.kind == "voice" and t.size <= AUTO_ACCEPT_VOICE):
            self.accept(fid)
        self._emit(t)

    def accept(self, fid: str) -> None:
        t = self.transfers.get(fid)
        if not t or t.outgoing or t.status not in ("offered", "interrupted", "paused", "failed"):
            return
        if not t.path:
            self.download_dir.mkdir(parents=True, exist_ok=True)
            t.path = str(unique_path(self.download_dir, t.name))
        self._start_download(t)

    resume = accept

    async def decline(self, fid: str) -> None:
        t = self.transfers.get(fid)
        if t and not t.outgoing and t.status == "offered":
            await self.peers.send(t.peer_id, {"t": FILE_DECLINE, "fid": fid})
            self._set(t, "declined")

    def _start_download(self, t: Transfer) -> None:
        if fid_task := self._tasks.get(t.fid):
            if not fid_task.done():
                return
        self._set(t, "transferring")
        self._tasks[t.fid] = asyncio.ensure_future(self._download(t))

    async def fetch_range(self, t: Transfer, index: int, count: int) -> list[bytes]:
        """Pide al emisor `count` bloques desde `index` (descifrados y verificados uno a uno)."""
        total = (t.size + CHUNK - 1) // CHUNK
        count = max(1, min(count, MAX_RANGE_CHUNKS, total - index))
        conn = self.peers.connections.get(t.peer_id)
        if t.outgoing or not conn or not 0 <= index < total:
            raise RuntimeError("No se puede pedir ese trozo del archivo")
        reader, writer = await asyncio.wait_for(asyncio.open_connection(conn.remote_host, t.port), 5)
        try:
            await protocol.write_frame(writer, {"t": FILE_GET, "fid": t.fid, "from": self.peers.identity.peer_id,
                                                "token": t.token, "offset": index * CHUNK, "count": count})
            head = await asyncio.wait_for(protocol.read_frame(reader), 10)
            if head.get("t") != "file_ok":
                raise RuntimeError(head.get("reason") or "El emisor rechazó el rango")
            out = []
            loop = asyncio.get_running_loop()
            for i in range(index, index + count):
                frame = await asyncio.wait_for(protocol.read_raw(reader), 30)
                out.append(await loop.run_in_executor(_crypto_pool, open_chunk, t.key, i, frame))
            return out
        finally:
            writer.close()

    def _part(self, t: Transfer) -> Path:
        return Path(t.path + ".part")

    def _remove_part(self, t: Transfer) -> None:
        try:
            if t.path:
                self._part(t).unlink(missing_ok=True)
        except OSError:
            pass

    async def _download(self, t: Transfer) -> None:
        loop = asyncio.get_running_loop()
        conn = self.peers.connections.get(t.peer_id)
        if not conn:
            self._set(t, "interrupted", "El colega no está conectado")
            return
        part = self._part(t)
        offset = part.stat().st_size if part.exists() else 0
        offset -= offset % CHUNK  # reanudar desde un bloque completo
        writer = None
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(conn.remote_host, t.port), 5)
            await protocol.write_frame(writer, {"t": FILE_GET, "fid": t.fid, "from": self.peers.identity.peer_id,
                                                "token": t.token, "offset": offset})
            head = await asyncio.wait_for(protocol.read_frame(reader), 10)
            if head.get("t") != "file_ok":
                raise RuntimeError(head.get("reason") or "El emisor rechazó la descarga")
            f = await loop.run_in_executor(None, _open_part, part, offset)
            try:
                t.done = offset
                index = offset // CHUNK
                total = (t.size + CHUNK - 1) // CHUNK
                last_emit, last_bytes, last_t = 0.0, offset, time.monotonic()
                pending: deque = deque()  # descifrados en curso, en orden

                async def flush_one() -> None:
                    data = await pending.popleft()
                    await loop.run_in_executor(None, _write_flush, f, data)  # en disco: se puede reproducir ya
                    t.done += len(data)

                while index < total:
                    frame = await protocol.read_raw(reader)
                    pending.append(loop.run_in_executor(_crypto_pool, open_chunk, t.key, index, frame))
                    index += 1
                    if len(pending) >= PIPELINE:
                        await flush_one()
                    now = time.monotonic()
                    if now - last_emit > PROGRESS_INTERVAL:
                        t.speed = (t.done - last_bytes) / max(1e-3, now - last_t)
                        last_bytes, last_t, last_emit = t.done, now, now
                        self._emit(t)
                while pending:
                    await flush_one()
                t.sha256 = open_chunk(t.key, END_INDEX, await protocol.read_raw(reader)).decode()
            finally:
                for fut in pending:
                    fut.cancel()
                await loop.run_in_executor(None, f.close)

            # Verificar integridad del archivo completo
            got = await loop.run_in_executor(None, sha256_file, part)
            if t.done != t.size or got != t.sha256:
                self._remove_part(t)
                t.done = 0
                self._set(t, "failed", "El archivo llegó dañado (no coincide el SHA-256)")
                return
            final = Path(t.path)
            if final.exists():
                final = unique_path(final.parent, final.name)
                t.path = str(final)
            part.rename(final)
            self._set(t, "completed")
            await self.peers.send(t.peer_id, {"t": FILE_DONE, "fid": t.fid})
        except asyncio.CancelledError:
            raise
        except (CryptoError, protocol.ProtocolError):
            self._set(t, "failed", "Datos corruptos o manipulados")
        except Exception as e:
            log.info("Descarga %s interrumpida: %s", t.name, e)
            if t.status == "transferring":
                self._set(t, "interrupted", str(e) or "Conexión interrumpida")
        finally:
            if writer:
                writer.close()
            self._tasks.pop(t.fid, None)

    def _peer_updated(self, p: PeerState) -> None:
        # Al volver un colega, reanudar sus descargas interrumpidas
        if p.connected:
            for t in self.transfers.values():
                if not t.outgoing and t.peer_id == p.peer_id and t.status == "interrupted" and t.path:
                    self._start_download(t)

    # ============================================================= servir
    async def _serve(self, first: dict, reader, writer) -> None:
        fid, who, token, offset = first.get("fid"), first.get("from"), first.get("token"), first.get("offset", 0)
        count = first.get("count")
        ranged = isinstance(count, int) and not isinstance(count, bool) and count > 0
        t = self.transfers.get(fid) if isinstance(fid, str) else None

        async def refuse(reason: str) -> None:
            await protocol.write_frame(writer, {"t": "file_err", "reason": reason})

        if not t or not t.outgoing or not isinstance(who, str) or not isinstance(token, bytes):
            return await refuse("Transferencia desconocida")
        if not hmac.compare_digest(receiver_token(t.token, who), token):
            return await refuse("Token inválido")
        conn = self.peers.connections.get(who)
        peer_ip = writer.get_extra_info("peername")[0] if writer.get_extra_info("peername") else ""
        if not conn or conn.remote_host != peer_ip:
            return await refuse("Solo puede descargarlo el destinatario")
        if t.status in ("cancelled", "failed"):
            return await refuse("El envío se canceló")
        src = Path(t.path)
        if not src.is_file() or src.stat().st_size != t.size:
            self._set(t, "failed", "El archivo original ya no está o cambió")
            return await refuse("El archivo original ya no está disponible")
        if not isinstance(offset, int) or offset < 0 or offset > t.size or offset % CHUNK:
            return await refuse("Desplazamiento inválido")
        if ranged and (offset >= t.size or count > MAX_RANGE_CHUNKS):
            return await refuse("Rango inválido")

        await protocol.write_frame(writer, {"t": "file_ok", "size": t.size})
        loop = asyncio.get_running_loop()
        private = t.room_id is None and not ranged  # un rango no cambia el estado ni el progreso
        if private:
            self._set(t, "transferring")
        left = count if ranged else -1
        f = await loop.run_in_executor(None, open, src, "rb")
        try:
            await loop.run_in_executor(None, f.seek, offset)
            index, sent = offset // CHUNK, offset
            last_emit, last_bytes, last_t = 0.0, sent, time.monotonic()
            pending: deque = deque()  # (tamaño, futuro cifrando) en orden

            async def send_one() -> int:
                size, fut = pending.popleft()
                protocol.write_raw(writer, await fut)
                await writer.drain()
                return size

            eof = False
            while not eof or pending:
                if not eof and len(pending) < PIPELINE:
                    data = await loop.run_in_executor(None, f.read, CHUNK) if left != 0 else b""
                    if data:
                        left -= 1
                        pending.append((len(data), loop.run_in_executor(_crypto_pool, seal_chunk, t.key, index, data)))
                        index += 1
                        continue
                    eof = True
                    if not pending:
                        break
                sent += await send_one()
                if private:
                    t.done = sent
                    now = time.monotonic()
                    if now - last_emit > PROGRESS_INTERVAL:
                        t.speed = (sent - last_bytes) / max(1e-3, now - last_t)
                        last_bytes, last_t, last_emit = sent, now, now
                        self._emit(t)
            if not ranged:
                digest = await self._hash(t)
                protocol.write_raw(writer, seal_chunk(t.key, END_INDEX, digest.encode()))
                await writer.drain()
        except (ConnectionError, OSError) as e:
            if private and t.status == "transferring":
                self._set(t, "offered", f"Interrumpido: {e}")  # el receptor puede reanudar
        finally:
            await loop.run_in_executor(None, f.close)

    async def _hash(self, t: Transfer) -> str:
        fut = self._hashes.get(t.fid)
        if fut is None or (fut.done() and fut.exception()):
            fut = self._hashes[t.fid] = asyncio.ensure_future(
                asyncio.get_running_loop().run_in_executor(None, sha256_file, t.path))
        return await fut

    # ========================================================= notificaciones
    def _rx_decline(self, peer_id: str, m: dict) -> None:
        t = self.transfers.get(m.get("fid"))
        if t and t.outgoing and t.peer_id == peer_id:
            self._set(t, "declined")

    def _rx_cancel(self, peer_id: str, m: dict) -> None:
        t = self.transfers.get(m.get("fid"))
        if not t or t.status in ("completed", "cancelled"):
            return
        if (t.outgoing and t.peer_id == peer_id) or (not t.outgoing and t.peer_id == peer_id):
            task = self._tasks.pop(t.fid, None)
            if task:
                task.cancel()
            if not t.outgoing:
                self._remove_part(t)
            self._set(t, "cancelled")

    def _rx_done(self, peer_id: str, m: dict) -> None:
        t = self.transfers.get(m.get("fid"))
        if not t or not t.outgoing:
            return
        if t.room_id:
            if self.db.set_receipt(t.fid, peer_id, "downloaded", time.time()):
                t.downloads = self.db.download_count(t.fid)  # personas distintas
                self._emit(t)
        elif t.peer_id == peer_id:
            self.db.set_receipt(t.fid, peer_id, "downloaded", time.time())
            t.done = t.size
            self._set(t, "completed")

    async def close(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)


def _write_flush(f, data: bytes) -> None:
    f.write(data)
    f.flush()


def _open_part(part: Path, offset: int):
    f = open(part, "r+b" if part.exists() else "wb")
    f.truncate(offset)
    f.seek(offset)
    return f

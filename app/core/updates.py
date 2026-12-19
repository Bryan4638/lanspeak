"""Actualizaciones de LanSpeak: GitHub Releases + red local, siempre firmadas.

Cómo se publica una versión (ver README): se sube una etiqueta `vX.Y.Z`, CI
construye los instaladores y publica en la Release un `manifest.json` con el
nombre, tamaño y SHA-256 de cada instalador, firmado con Ed25519
(`manifest.json.sig`). La clave pública va dentro de la app
(app/core/update_key.py); la privada solo la tiene quien publica.

Cómo se actualiza una app:
1. Consulta GitHub al arrancar y cada pocas horas (o a mano desde Ajustes).
2. Al conectar con un colega, cada uno le cuenta qué manifiesto tiene y qué
   instaladores guarda. Así un equipo sin internet se entera de la versión
   nueva y se la descarga de un compañero por la LAN.
3. Nunca se confía en nadie: el manifiesto se verifica con la clave pública y
   el instalador descargado (de GitHub o de un colega) tiene que coincidir con
   el SHA-256 firmado. Si no, se borra.
4. Instalar: Windows ejecuta el instalador en modo silencioso, macOS sustituye
   LanSpeak.app y Linux sustituye el AppImage. En los tres casos la app se
   cierra y se vuelve a abrir ya actualizada.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import platform
import re
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from app import config
from app.core import protocol, update_key
from app.core.peers import PeerManager, PeerState
from app.storage.db import Database

log = logging.getLogger(__name__)

GITHUB_REPO = "Bryan4638/lanspeak"
API_LATEST = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
DOWNLOAD_URL = "https://github.com/" + GITHUB_REPO + "/releases/download/v{version}/{name}"

SIG_CONTEXT = b"lanspeak-update-v1:"  # separa estas firmas de cualquier otro uso de la clave
MANIFEST, SIGNATURE = "manifest.json", "manifest.json.sig"
CHECK_INTERVAL = 6 * 3600
FIRST_CHECK_DELAY = 20.0
CHUNK = 256 * 1024
MAX_SMALL = 2 * 1024 * 1024  # manifiesto / respuesta de la API
PROGRESS_INTERVAL = 0.15

UPD_HAVE = "upd_have"  # {t, manifest, sig, assets: [claves que puedo servir], port}
UPD_GET = "upd_get"    # conexión de datos: {t, asset, version}

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class UpdateError(Exception):
    pass


# ------------------------------------------------------------------ utilidades
def parse_version(v: str) -> tuple[int, ...]:
    parts = []
    for p in str(v).strip().lstrip("vV").split("."):
        digits = re.match(r"\d*", p).group()
        parts.append(int(digits) if digits else 0)
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(a: str, b: str) -> bool:
    return parse_version(a) > parse_version(b)


def verify_manifest(raw: bytes, sig: bytes, public_key: str | None = None) -> dict:
    """Comprueba la firma y la forma del manifiesto. Lanza UpdateError si algo falla."""
    key = public_key if public_key is not None else update_key.PUBLIC_KEY
    if not key:
        raise UpdateError("Esta versión no tiene clave de actualizaciones")
    if isinstance(sig, str):
        sig = sig.encode()
    sig = bytes(sig)
    try:
        if len(sig) != 64:  # firma en hexadecimal (archivo .sig), no binaria
            sig = bytes.fromhex(sig.decode("ascii").strip())
        VerifyKey(bytes.fromhex(key)).verify(SIG_CONTEXT + bytes(raw), sig)
    except (BadSignatureError, ValueError, UnicodeDecodeError) as e:
        raise UpdateError("Firma del manifiesto inválida") from e
    try:
        m = json.loads(raw)
    except ValueError as e:
        raise UpdateError("Manifiesto ilegible") from e
    if not isinstance(m, dict) or m.get("app") != "lanspeak" or not isinstance(m.get("version"), str):
        raise UpdateError("Manifiesto no válido")
    assets = m.get("assets")
    if not isinstance(assets, dict):
        raise UpdateError("Manifiesto sin instaladores")
    for k, a in assets.items():
        if not (isinstance(a, dict) and isinstance(a.get("name"), str) and _NAME_RE.match(a["name"])
                and isinstance(a.get("size"), int) and a["size"] > 0
                and isinstance(a.get("sha256"), str) and _HEX64.match(a["sha256"])):
            raise UpdateError(f"Instalador mal descrito en el manifiesto: {k}")
    return m


def platform_asset_keys() -> list[str]:
    """Instaladores que sirven para este equipo, por orden de preferencia."""
    m = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}.get(m, m)
    if sys.platform == "win32":
        return ["windows-x64"]
    if sys.platform == "darwin":
        return [f"macos-{arch}"] + (["macos-x86_64"] if arch == "arm64" else [])
    return [f"linux-{arch}"]


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def install_supported() -> tuple[bool, str]:
    """¿Puede esta instalación actualizarse sola? (motivo si no)."""
    if not frozen():
        return False, "Ejecutando desde el código fuente: actualiza con git pull"
    if sys.platform.startswith("linux") and not os.environ.get("APPIMAGE"):
        return False, "Solo el AppImage se actualiza solo; descarga la versión nueva desde GitHub"
    return True, ""


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def http_get(url: str, dest: Path | None = None, on_progress: Callable[[int, int], None] | None = None,
             cancelled: Callable[[], bool] | None = None, timeout: float = 20) -> bytes | None:
    """GET bloqueante (se usa desde un hilo). Con `dest` guarda en disco y devuelve None."""
    req = urllib.request.Request(url, headers={
        "User-Agent": f"LanSpeak-updater/{config.APP_VERSION}",
        "Accept": "*/*" if dest else "application/vnd.github+json, */*",
    })
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as r:
        if dest is None:
            data = r.read(MAX_SMALL + 1)
            if len(data) > MAX_SMALL:
                raise UpdateError("Respuesta demasiado grande")
            return data
        total, done = int(r.headers.get("Content-Length") or 0), 0
        with open(dest, "wb") as f:
            while chunk := r.read(CHUNK):
                if cancelled and cancelled():
                    raise UpdateError("Descarga cancelada")
                f.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)
    return None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------- instalación
_MAC_SCRIPT = r"""#!/bin/sh
# Instala la actualización de LanSpeak en cuanto la app se cierra.
PID="$1"; DMG="$2"; APP="$3"
while kill -0 "$PID" 2>/dev/null; do sleep 0.3; done
MNT=$(mktemp -d /tmp/lanspeak-update.XXXXXX)
if hdiutil attach -nobrowse -readonly -noautoopen -mountpoint "$MNT" "$DMG"; then
  rm -rf "$APP.new"
  if ditto "$MNT/LanSpeak.app" "$APP.new"; then
    rm -rf "$APP.old"
    if mv "$APP" "$APP.old"; then
      if mv "$APP.new" "$APP"; then rm -rf "$APP.old"; else mv "$APP.old" "$APP"; fi
    fi
    xattr -dr com.apple.quarantine "$APP" 2>/dev/null
  fi
  rm -rf "$APP.new"
  hdiutil detach "$MNT" -quiet
fi
rmdir "$MNT" 2>/dev/null
open "$APP"
"""

_LINUX_SCRIPT = r"""#!/bin/sh
# Sustituye el AppImage de LanSpeak en cuanto la app se cierra.
PID="$1"; NEW="$2"; TARGET="$3"
while kill -0 "$PID" 2>/dev/null; do sleep 0.3; done
cp -f "$NEW" "$TARGET.new" && chmod +x "$TARGET.new" && mv -f "$TARGET.new" "$TARGET"
nohup "$TARGET" >/dev/null 2>&1 &
"""


def current_app_bundle() -> Path | None:
    for parent in Path(sys.executable).resolve().parents:
        if parent.suffix == ".app":
            return parent
    return None


def _spawn_script(script: str, *args: str) -> None:
    fd, path = tempfile.mkstemp(prefix="lanspeak-update-", suffix=".sh")
    with os.fdopen(fd, "w") as f:
        f.write(script)
    os.chmod(path, 0o755)
    subprocess.Popen(["/bin/sh", path, *args], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def launch_installer(path: Path) -> bool:
    """Arranca la instalación. True = la app debe cerrarse para que termine;
    False = se abrió el instalador para que el usuario lo complete a mano."""
    if sys.platform == "win32":
        import ctypes
        # ShellExecute (no Popen): el instalador pide permisos de administrador (UAC)
        params = "/SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS"
        rc = ctypes.windll.shell32.ShellExecuteW(None, "open", str(path), params, None, 1)
        if rc <= 32:
            raise UpdateError("No se pudo iniciar el instalador (¿se canceló el permiso de administrador?)")
        return True
    if sys.platform == "darwin":
        app = current_app_bundle()
        if app is None or not os.access(app.parent, os.W_OK) or str(app).startswith("/Volumes/"):
            subprocess.Popen(["open", str(path)])  # que lo arrastre a Aplicaciones
            return False
        _spawn_script(_MAC_SCRIPT, str(os.getpid()), str(path), str(app))
        return True
    target = os.environ.get("APPIMAGE")
    if not target:
        raise UpdateError("Solo el AppImage se puede actualizar solo")
    _spawn_script(_LINUX_SCRIPT, str(os.getpid()), str(path), target)
    return True


# ------------------------------------------------------------------- servicio
class UpdateService:
    """Estado: idle · checking · available · downloading · ready · installing."""

    def __init__(self, peers: PeerManager, db: Database, folder: Path, *,
                 fetch: Callable[..., bytes | None] = http_get, current: str = config.APP_VERSION,
                 first_check_delay: float = FIRST_CHECK_DELAY) -> None:
        self.peers, self.db, self.folder = peers, db, folder
        self.fetch = fetch
        self.current = current
        self.first_check_delay = first_check_delay
        folder.mkdir(parents=True, exist_ok=True)

        self.state = "idle"
        self.error = ""
        self.info = ""      # aviso no grave (p. ej. "se abrió el instalador")
        self.progress = 0.0
        self.source = ""    # de dónde se descarga: "GitHub" o el nombre del colega
        self.manifest: dict | None = None
        self._raw = b""
        self._sig = b""
        self.notes = ""
        self.release_url = RELEASES_PAGE
        self.asset_urls: dict[str, str] = {}
        self.lan_sources: dict[str, dict[str, int]] = {}  # clave -> {peer_id: puerto}
        self.auto = (db.get("updates.auto", "1") or "1") == "1"
        self.last_check: float | None = None
        self._verified: set[str] = set()
        self._greeted: set[str] = set()
        self._cancel = False
        self._loop_task: asyncio.Task | None = None
        self._dl_task: asyncio.Task | None = None
        self._last_emit = 0.0

        self.on_changed: list[Callable[[], None]] = []
        self.request_quit: Callable[[], None] = lambda: None
        self.launcher: Callable[[Path], bool] = launch_installer

        peers.on_message(UPD_HAVE, self._rx_have)
        peers.on_raw_connection(UPD_GET, self._serve)
        peers.on_update(self._peer_updated)
        self._load()

    # ----------------------------------------------------------- consultas
    @property
    def latest_version(self) -> str:
        return self.manifest["version"] if self.manifest else ""

    @property
    def available(self) -> bool:
        return bool(self.manifest) and is_newer(self.manifest["version"], self.current)

    @property
    def asset_key(self) -> str | None:
        if not self.manifest:
            return None
        return next((k for k in platform_asset_keys() if k in self.manifest["assets"]), None)

    @property
    def required(self) -> bool:
        """La versión nueva habla otro protocolo: sin actualizar no te entenderás con quien la tenga."""
        return self.available and int(self.manifest.get("protocol", config.PROTOCOL_VERSION)) != config.PROTOCOL_VERSION

    @property
    def can_install(self) -> tuple[bool, str]:
        if self.available and self.asset_key is None:
            return False, "Esta versión no trae instalador para tu sistema"
        return install_supported()

    def asset_path(self, key: str) -> Path:
        return self.folder / self.manifest["assets"][key]["name"]

    # -------------------------------------------------------- persistencia
    def _load(self) -> None:
        try:
            raw = (self.folder / MANIFEST).read_bytes()
            sig = (self.folder / SIGNATURE).read_bytes()
            self.manifest = verify_manifest(raw, sig)
            self._raw, self._sig = raw, sig
            self.notes = str(self.manifest.get("notes", ""))
        except FileNotFoundError:
            pass
        except Exception as e:
            log.warning("Manifiesto guardado descartado: %s", e)
        self._settle()

    def _verify_local_files(self) -> None:
        """Comprueba (hilo aparte) qué instaladores guardados están completos y sanos."""
        if not self.manifest:
            return
        for k, a in self.manifest["assets"].items():
            p = self.folder / a["name"]
            try:
                if p.is_file() and p.stat().st_size == a["size"] and sha256_file(p) == a["sha256"]:
                    self._verified.add(k)
            except OSError:
                pass

    def _settle(self) -> None:
        if self.state in ("downloading", "installing"):
            return
        if self.available:
            self.state = "ready" if self.asset_key in self._verified else "available"
        else:
            self.state = "idle"

    def _emit(self, force: bool = True) -> None:
        now = time.monotonic()
        if not force and now - self._last_emit < PROGRESS_INTERVAL:
            return
        self._last_emit = now
        for cb in list(self.on_changed):
            try:
                cb()
            except Exception:
                log.exception("Error notificando actualización")

    # -------------------------------------------------------------- ciclo
    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._verify_local_files)
        self._settle()
        self._emit()
        self._loop_task = asyncio.ensure_future(self._periodic())

    async def close(self) -> None:
        self._cancel = True
        for t in (self._loop_task, self._dl_task):
            if t:
                t.cancel()

    async def _periodic(self) -> None:
        await asyncio.sleep(self.first_check_delay)
        while True:
            if self.auto:
                await self.check(manual=False)
            await asyncio.sleep(CHECK_INTERVAL)

    def set_auto(self, on: bool) -> None:
        self.auto = on
        self.db.set("updates.auto", "1" if on else "0")
        self._emit()

    # -------------------------------------------------------------- GitHub
    async def check(self, manual: bool = True) -> None:
        if self.state in ("checking", "downloading", "installing"):
            return
        self.error = self.info = ""
        if manual:
            self.state = "checking"
            self._emit()
        loop = asyncio.get_running_loop()
        try:
            data = await loop.run_in_executor(None, self.fetch, API_LATEST)
            rel = json.loads(data)
            urls = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])
                    if isinstance(a, dict) and "name" in a and "browser_download_url" in a}
            if MANIFEST not in urls or SIGNATURE not in urls:
                raise UpdateError("La última versión publicada no trae manifiesto de actualización")
            raw = await loop.run_in_executor(None, self.fetch, urls[MANIFEST])
            sig = await loop.run_in_executor(None, self.fetch, urls[SIGNATURE])
            m = verify_manifest(raw, sig)
            if not self.manifest or not is_newer(self.manifest["version"], m["version"]):
                self.asset_urls = urls
                self.release_url = str(rel.get("html_url") or RELEASES_PAGE)
                body = str(rel.get("body") or "").strip()
                self._adopt(raw, sig, m)
                if body and self.manifest and self.manifest["version"] == m["version"]:
                    self.notes = body
            self.last_check = time.time()
        except Exception as e:
            msg = str(e) if isinstance(e, UpdateError) else f"No se pudo consultar GitHub: {e}"
            log.info("Comprobación de actualizaciones: %s", msg)
            if manual:
                self.error = msg
        finally:
            if self.state == "checking":
                self.state = "idle"
            self._settle()
            self._emit()

    # ------------------------------------------------------ adoptar manifiesto
    def _adopt(self, raw: bytes, sig: bytes, m: dict) -> bool:
        """Guarda un manifiesto verificado si es más nuevo que el que tenía."""
        if self.manifest and not is_newer(m["version"], self.manifest["version"]):
            return False
        log.info("Manifiesto de actualización %s adoptado", m["version"])
        self.manifest, self._raw, self._sig = m, bytes(raw), bytes(sig)
        self.notes = str(m.get("notes", ""))
        self._verified.clear()
        self.lan_sources.clear()
        (self.folder / MANIFEST).write_bytes(self._raw)
        (self.folder / SIGNATURE).write_bytes(self._sig)
        keep = {MANIFEST, SIGNATURE} | {a["name"] for a in m["assets"].values()}
        for p in self.folder.iterdir():  # instaladores de versiones anteriores
            if p.is_file() and p.name not in keep and not p.name.endswith(".part"):
                p.unlink(missing_ok=True)
        self._settle()
        self.peers.spawn(self._announce_all())
        return True

    # ------------------------------------------------------------- red local
    def _have_msg(self) -> dict:
        return {"t": UPD_HAVE, "manifest": self._raw, "sig": self._sig,
                "assets": sorted(self._verified), "port": self.peers.port}

    async def _announce_all(self) -> None:
        if self.manifest:
            for pid in list(self.peers.connections):
                await self.peers.send(pid, self._have_msg())

    def _peer_updated(self, p: PeerState) -> None:
        if p.connected and p.peer_id not in self._greeted:
            self._greeted.add(p.peer_id)
            if self.manifest:
                self.peers.spawn(self.peers.send(p.peer_id, self._have_msg()))
        elif not p.connected:
            self._greeted.discard(p.peer_id)
            for srcs in self.lan_sources.values():
                srcs.pop(p.peer_id, None)

    def _rx_have(self, peer_id: str, m: dict) -> None:
        raw, sig = m.get("manifest"), m.get("sig")
        if not isinstance(raw, bytes) or not isinstance(sig, bytes):
            return
        try:
            manifest = verify_manifest(raw, sig)
        except UpdateError as e:
            log.warning("Manifiesto de actualización rechazado (de %s): %s", peer_id[:8], e)
            return
        adopted = self._adopt(raw, sig, manifest)
        if not self.manifest or manifest["version"] != self.manifest["version"]:
            # El colega va por detrás: le contamos lo que sabemos
            if self.manifest and is_newer(self.manifest["version"], manifest["version"]):
                self.peers.spawn(self.peers.send(peer_id, self._have_msg()))
            return
        port = m.get("port")
        for k in m.get("assets") or []:
            if isinstance(k, str) and k in self.manifest["assets"] and isinstance(port, int):
                self.lan_sources.setdefault(k, {})[peer_id] = port
        if adopted:
            self.source = ""
        self._emit()

    async def _serve(self, first: dict, reader, writer) -> None:
        key, version = first.get("asset"), first.get("version")

        async def refuse(reason: str) -> None:
            await protocol.write_frame(writer, {"t": "upd_err", "reason": reason})

        peer_ip = (writer.get_extra_info("peername") or ("",))[0]
        if not any(c.remote_host == peer_ip for c in self.peers.connections.values()):
            return await refuse("Solo para colegas conectados")
        if not self.manifest or version != self.manifest["version"] or key not in self._verified:
            return await refuse("No tengo ese instalador")
        path = self.asset_path(key)
        size = self.manifest["assets"][key]["size"]
        await protocol.write_frame(writer, {"t": "upd_ok", "size": size})
        loop = asyncio.get_running_loop()
        f = await loop.run_in_executor(None, open, path, "rb")
        try:
            while data := await loop.run_in_executor(None, f.read, CHUNK):
                protocol.write_raw(writer, data)
                await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            await loop.run_in_executor(None, f.close)

    async def _download_lan(self, peer_id: str, port: int, key: str, part: Path) -> None:
        conn = self.peers.connections.get(peer_id)
        if not conn:
            raise UpdateError("El colega se desconectó")
        a = self.manifest["assets"][key]
        reader, writer = await asyncio.wait_for(asyncio.open_connection(conn.remote_host, port), 5)
        try:
            await protocol.write_frame(writer, {"t": UPD_GET, "asset": key, "version": self.manifest["version"]})
            head = await asyncio.wait_for(protocol.read_frame(reader), 10)
            if head.get("t") != "upd_ok" or head.get("size") != a["size"]:
                raise UpdateError(head.get("reason") or "El colega no pudo enviarlo")
            loop = asyncio.get_running_loop()
            f = await loop.run_in_executor(None, open, part, "wb")
            done = 0
            try:
                while done < a["size"]:
                    if self._cancel:
                        raise UpdateError("Descarga cancelada")
                    data = await asyncio.wait_for(protocol.read_raw(reader), 30)
                    await loop.run_in_executor(None, f.write, data)
                    done += len(data)
                    self.progress = done / a["size"]
                    self._emit(force=False)
            finally:
                await loop.run_in_executor(None, f.close)
        finally:
            writer.close()

    # -------------------------------------------------------------- descarga
    def download(self) -> None:
        if self.state != "available" or self.asset_key is None:
            return
        self._dl_task = asyncio.ensure_future(self._download())

    def cancel(self) -> None:
        self._cancel = True

    async def _download(self) -> None:
        key = self.asset_key
        a = self.manifest["assets"][key]
        version = self.manifest["version"]
        dest = self.asset_path(key)
        part = dest.with_name(dest.name + ".part")
        self.state, self.progress, self.error, self.info, self._cancel = "downloading", 0.0, "", "", False
        self._emit()
        loop = asyncio.get_running_loop()
        errors = []
        ok = False
        # 1) De un colega (más rápido y no necesita internet)
        for pid, port in list(self.lan_sources.get(key, {}).items()):
            if self._cancel:
                break
            p = self.peers.peers.get(pid)
            self.source = p.name if p else pid[:8]
            self.progress = 0.0
            self._emit()
            try:
                await self._download_lan(pid, port, key, part)
                if await loop.run_in_executor(None, sha256_file, part) != a["sha256"]:
                    raise UpdateError("el archivo no coincide con la firma")
                ok = True
                break
            except Exception as e:
                errors.append(f"{self.source}: {e}")
                log.info("Descarga de %s desde %s falló: %s", key, self.source, e)
        # 2) De GitHub
        if not ok and not self._cancel:
            self.source, self.progress = "GitHub", 0.0
            self._emit()
            url = self.asset_urls.get(a["name"]) or DOWNLOAD_URL.format(version=version, name=a["name"])

            def progress(done: int, total: int) -> None:
                self.progress = done / (total or a["size"])
                loop.call_soon_threadsafe(self._emit, False)

            try:
                await loop.run_in_executor(None, lambda: self.fetch(url, part, progress, lambda: self._cancel, 30))
                if part.stat().st_size != a["size"] or await loop.run_in_executor(None, sha256_file, part) != a["sha256"]:
                    raise UpdateError("el archivo descargado no coincide con la firma")
                ok = True
            except Exception as e:
                errors.append(f"GitHub: {e}")
        if ok and self.manifest and self.manifest["version"] == version:
            os.replace(part, dest)
            self._verified.add(key)
            self.state = "idle"
            self._settle()
            self.peers.spawn(self._announce_all())  # ahora puedo pasárselo a otros
        else:
            part.unlink(missing_ok=True)
            self.state = "idle"
            self._settle()
            self.error = "Descarga cancelada" if self._cancel else "No se pudo descargar la actualización (" + "; ".join(errors) + ")"
        self._cancel = False
        self._emit()

    # ------------------------------------------------------------- instalar
    def install(self) -> None:
        ok, why = self.can_install
        if self.state != "ready" or not ok:
            if not ok:
                self.error = why
                self._emit()
            return
        self.state = "installing"
        self.error = self.info = ""
        self._emit()
        try:
            if self.launcher(self.asset_path(self.asset_key)):
                self.request_quit()
                return
            self.info = "Se abrió el instalador: arrastra LanSpeak a Aplicaciones para terminar"
        except Exception as e:
            log.exception("No se pudo lanzar el instalador")
            self.error = str(e)
        self.state = "idle"
        self._settle()
        self._emit()

"""Gestión de peers: servidor TCP, conexiones autenticadas y estado combinado.

Flujo:
1. Discovery avisa de que existe un peer (id, IPs, puerto).
2. Para no abrir dos conexiones, solo conecta el lado con el peer_id menor.
3. Handshake con desafío firmado (Ed25519): cada lado demuestra que posee la
   clave privada de su ID. Así nadie puede hacerse pasar por otro colega.
   En el mismo handshake se intercambian claves X25519 efímeras (firmadas) y a
   partir de ahí todo el tráfico va cifrado de extremo a extremo (ver session.py).
4. Conexión viva con ping/pong (mide latencia y detecta caídas).
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app import config
from app.core import protocol
from app.core.discovery import DiscoveredPeer
from app.core.identity import Identity, fingerprint, verify
from app.core.session import EphemeralKey, Session, SessionError

log = logging.getLogger(__name__)

AUTH_CONTEXT = b"lanspeak-auth-v2:"
PING_INTERVAL = 5.0
CONN_TIMEOUT = 15.0
HANDSHAKE_TIMEOUT = 5.0
RECONNECT_DELAY = 3.0


@dataclass
class PeerState:
    """Lo que la UI necesita saber de un peer."""

    peer_id: str
    name: str
    status: str = "online"
    address: str = ""
    port: int = 0
    discovered: bool = False
    connected: bool = False
    latency_ms: int | None = None
    manual: bool = False  # añadido a mano por IP

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.peer_id)

    @property
    def visible(self) -> bool:
        return self.discovered or self.connected


class Connection:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                 peer_id: str, name: str, outgoing: bool, session: Session) -> None:
        self.reader = reader
        self.session = session
        self.writer = writer
        self.peer_id = peer_id
        self.name = name
        self.outgoing = outgoing
        self.last_rx = time.monotonic()
        self.latency_ms: int | None = None
        self.status = "online"
        self._lock = asyncio.Lock()

    @property
    def remote_host(self) -> str:
        info = self.writer.get_extra_info("peername")
        return info[0] if info else ""

    async def send(self, msg: dict[str, Any]) -> None:
        async with self._lock:
            # cifrar dentro del lock: el contador de secuencia debe ir en orden
            protocol.write_raw(self.writer, self.session.encrypt(protocol.pack(msg)))
            await self.writer.drain()

    async def recv(self) -> dict[str, Any]:
        return protocol.unpack(self.session.decrypt(await protocol.read_raw(self.reader)))

    async def close(self) -> None:
        try:
            self.writer.close()
            await asyncio.wait_for(self.writer.wait_closed(), 1.0)
        except Exception:
            pass


Listener = Callable[[PeerState], None]
MessageHandler = Callable[[str, dict[str, Any]], Awaitable[None] | None]


class PeerManager:
    def __init__(self, identity: Identity, name: str, *, host: str = "0.0.0.0", port: int = 0) -> None:
        self.identity = identity
        self.name = name
        self.status = "online"
        self._host = host
        self._port = port
        self._server: asyncio.base_events.Server | None = None

        self.peers: dict[str, PeerState] = {}
        self.connections: dict[str, Connection] = {}
        self._connecting: set[str] = set()
        self._tasks: set[asyncio.Task] = set()

        self._on_update: list[Listener] = []
        self._on_remove: list[Callable[[str], None]] = []
        self._handlers: dict[str, list[MessageHandler]] = {}
        # Conexiones que no son de control (p. ej. datos de archivos): primer frame -> handler
        self._raw_handlers: dict[str, Callable[[dict, asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]] = {}

    # --------------------------------------------------------------- eventos
    def on_update(self, cb: Listener) -> None:
        self._on_update.append(cb)

    def on_remove(self, cb: Callable[[str], None]) -> None:
        self._on_remove.append(cb)

    def on_message(self, msg_type: str, handler: MessageHandler) -> None:
        """Registra un manejador para un tipo de mensaje (chat, archivos...)."""
        self._handlers.setdefault(msg_type, []).append(handler)

    def on_raw_connection(self, first_type: str, handler) -> None:
        """Atiende conexiones entrantes cuyo primer frame es de este tipo
        (en vez del handshake de control). El handler se queda el socket."""
        self._raw_handlers[first_type] = handler

    def _emit(self, p: PeerState) -> None:
        if not p.visible and not p.manual:
            self.peers.pop(p.peer_id, None)
            for cb in self._on_remove:
                cb(p.peer_id)
            return
        for cb in self._on_update:
            cb(p)

    # ------------------------------------------------------------- ciclo vida
    @property
    def port(self) -> int:
        return self._port

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_incoming, self._host, self._port)
        self._port = self._server.sockets[0].getsockname()[1]
        log.info("Escuchando TCP en puerto %d", self._port)
        self._spawn(self._keepalive_loop())

    async def stop(self) -> None:
        for conn in list(self.connections.values()):
            try:
                await asyncio.wait_for(conn.send({"t": protocol.BYE}), 0.5)
            except Exception:
                pass
            await conn.close()
        self.connections.clear()
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    async def broadcast(self, msg: dict[str, Any]) -> None:
        await asyncio.gather(*(c.send(msg) for c in list(self.connections.values())), return_exceptions=True)

    async def send(self, peer_id: str, msg: dict[str, Any]) -> bool:
        conn = self.connections.get(peer_id)
        if not conn:
            return False
        try:
            await conn.send(msg)
            return True
        except Exception:
            return False

    async def set_profile(self, *, name: str | None = None, status: str | None = None) -> None:
        if name is not None:
            self.name = name
        if status is not None:
            self.status = status
        await self.broadcast({"t": protocol.STATUS, "name": self.name, "status": self.status})

    # -------------------------------------------------------- desde Discovery
    def peer_discovered(self, d: DiscoveredPeer) -> None:
        p = self.peers.get(d.peer_id)
        if p is None:
            p = PeerState(d.peer_id, d.name)
            self.peers[d.peer_id] = p
        p.name, p.status, p.port = d.name, d.status, d.port
        p.address = d.addresses[0] if d.addresses else p.address
        p.discovered = True
        self._emit(p)
        self._maybe_connect(d.peer_id, d.addresses, d.port)

    def peer_lost(self, peer_id: str) -> None:
        p = self.peers.get(peer_id)
        if p:
            p.discovered = False
            self._emit(p)

    def connect_manual(self, host: str, port: int) -> None:
        """Conexión directa por IP (si el descubrimiento está bloqueado)."""
        self._spawn(self._connect([host], port, expected_id=None))

    def _maybe_connect(self, peer_id: str, addrs: list[str], port: int) -> None:
        if peer_id in self.connections or peer_id in self._connecting or not port:
            return
        if self.identity.peer_id > peer_id:
            return  # el otro lado (id menor) es quien conecta
        self._spawn(self._connect(addrs, port, expected_id=peer_id))

    # ----------------------------------------------------------- handshake
    async def _connect(self, addrs: list[str], port: int, expected_id: str | None) -> None:
        key = expected_id or f"{addrs}:{port}"
        if key in self._connecting:
            return
        self._connecting.add(key)
        try:
            for host in addrs:
                try:
                    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 3.0)
                except (OSError, asyncio.TimeoutError):
                    continue
                try:
                    conn = await asyncio.wait_for(self._handshake_out(reader, writer), HANDSHAKE_TIMEOUT)
                except Exception as e:
                    log.warning("Handshake saliente con %s falló: %s", host, e)
                    writer.close()
                    continue
                if expected_id and conn.peer_id != expected_id:
                    log.warning("%s respondió con un ID distinto al anunciado", host)
                    await conn.close()
                    continue
                self._register(conn, manual=expected_id is None)
                return
        finally:
            self._connecting.discard(key)

    async def _handshake_out(self, reader, writer) -> Connection:
        my_nonce = os.urandom(32)
        eph = EphemeralKey()
        await protocol.write_frame(writer, {
            "t": protocol.HELLO, "v": config.PROTOCOL_VERSION,
            "id": self.identity.peer_id, "name": self.name, "status": self.status,
            "nonce": my_nonce, "eph": eph.public,
        })
        ack = await protocol.read_frame(reader)
        if ack.get("t") != protocol.HELLO_ACK:
            raise protocol.ProtocolError("se esperaba hello_ack")
        their_id, their_eph = str(ack["id"]), bytes(ack["eph"])
        # El otro firma: mi desafío + ambas claves efímeras => no hay intermediario posible
        if not verify(their_id, AUTH_CONTEXT + my_nonce + eph.public + their_eph, ack["sig"]):
            raise protocol.ProtocolError("firma inválida")
        await protocol.write_frame(writer, {
            "t": protocol.AUTH, "sig": self.identity.sign(AUTH_CONTEXT + ack["nonce"] + their_eph + eph.public),
        })
        session = eph.derive(their_eph, initiator=True)
        conn = Connection(reader, writer, their_id, str(ack.get("name", "?")), outgoing=True, session=session)
        conn.status = str(ack.get("status", "online"))
        return conn

    async def _handshake_in(self, reader, writer, hello: dict) -> Connection:
        if hello.get("t") != protocol.HELLO:
            raise protocol.ProtocolError("se esperaba hello")
        their_id = str(hello["id"])
        if their_id == self.identity.peer_id:
            raise protocol.ProtocolError("conexión con uno mismo")
        their_eph = bytes(hello["eph"])
        my_nonce = os.urandom(32)
        eph = EphemeralKey()
        await protocol.write_frame(writer, {
            "t": protocol.HELLO_ACK, "v": config.PROTOCOL_VERSION,
            "id": self.identity.peer_id, "name": self.name, "status": self.status,
            "nonce": my_nonce, "eph": eph.public,
            "sig": self.identity.sign(AUTH_CONTEXT + hello["nonce"] + their_eph + eph.public),
        })
        auth = await protocol.read_frame(reader)
        if auth.get("t") != protocol.AUTH or not verify(
            their_id, AUTH_CONTEXT + my_nonce + eph.public + their_eph, auth["sig"]
        ):
            raise protocol.ProtocolError("autenticación fallida")
        session = eph.derive(their_eph, initiator=False)
        conn = Connection(reader, writer, their_id, str(hello.get("name", "?")), outgoing=False, session=session)
        conn.status = str(hello.get("status", "online"))
        return conn

    async def _handle_incoming(self, reader, writer) -> None:
        try:
            first = await asyncio.wait_for(protocol.read_frame(reader), HANDSHAKE_TIMEOUT)
        except Exception:
            writer.close()
            return
        raw = self._raw_handlers.get(first.get("t"))
        if raw:
            try:
                await raw(first, reader, writer)
            except Exception:
                log.exception("Error en conexión de datos")
            finally:
                writer.close()
            return
        try:
            conn = await asyncio.wait_for(self._handshake_in(reader, writer, first), HANDSHAKE_TIMEOUT)
        except Exception as e:
            log.debug("Handshake entrante rechazado: %s", e)
            writer.close()
            return
        self._register(conn)

    # ------------------------------------------------------------ conexión
    def _register(self, conn: Connection, manual: bool = False) -> None:
        old = self.connections.get(conn.peer_id)
        if old:
            # Ya había una (carrera entre ambos lados): nos quedamos con la nueva.
            self._spawn(old.close())
        self.connections[conn.peer_id] = conn
        p = self.peers.get(conn.peer_id) or PeerState(conn.peer_id, conn.name)
        self.peers[conn.peer_id] = p
        p.name = conn.name
        p.status = conn.status
        p.address = conn.remote_host or p.address
        p.connected = True
        p.manual = p.manual or manual
        log.info("Conectado con %s (%s)", p.name, p.fingerprint)
        self._emit(p)
        self._spawn(self._read_loop(conn))

    async def _read_loop(self, conn: Connection) -> None:
        try:
            while True:
                msg = await conn.recv()
                conn.last_rx = time.monotonic()
                await self._dispatch(conn, msg)
        except (asyncio.IncompleteReadError, ConnectionError, protocol.ProtocolError, OSError):
            pass
        except SessionError as e:
            log.warning("Conexión con %s cerrada: %s", conn.name, e)
        except asyncio.CancelledError:
            raise
        finally:
            await self._drop(conn)

    async def _dispatch(self, conn: Connection, msg: dict[str, Any]) -> None:
        t = msg["t"]
        p = self.peers.get(conn.peer_id)
        if t == protocol.PING:
            await conn.send({"t": protocol.PONG, "ts": msg.get("ts")})
        elif t == protocol.PONG:
            ts = msg.get("ts")
            if isinstance(ts, float):
                conn.latency_ms = max(0, int((time.monotonic() - ts) * 1000))
                if p and p.latency_ms != conn.latency_ms:
                    p.latency_ms = conn.latency_ms
                    self._emit(p)
        elif t == protocol.STATUS:
            if p:
                p.name = str(msg.get("name", p.name))
                p.status = str(msg.get("status", p.status))
                self._emit(p)
        elif t == protocol.BYE:
            raise ConnectionError("bye")
        for h in self._handlers.get(t, []):
            try:
                r = h(conn.peer_id, msg)
                if asyncio.iscoroutine(r):
                    await r
            except Exception:
                log.exception("Error manejando mensaje %r de %s", t, conn.name)

    async def _drop(self, conn: Connection) -> None:
        await conn.close()
        if self.connections.get(conn.peer_id) is not conn:
            return  # fue reemplazada por otra conexión
        del self.connections[conn.peer_id]
        p = self.peers.get(conn.peer_id)
        if p:
            p.connected = False
            p.latency_ms = None
            log.info("Desconectado de %s", p.name)
            self._emit(p)
            if p.discovered:
                self._spawn(self._reconnect_later(p.peer_id))

    async def _reconnect_later(self, peer_id: str) -> None:
        await asyncio.sleep(RECONNECT_DELAY)
        p = self.peers.get(peer_id)
        if p and p.discovered and not p.connected:
            self._maybe_connect(peer_id, [p.address], p.port)

    async def _keepalive_loop(self) -> None:
        while True:
            await asyncio.sleep(PING_INTERVAL)
            now = time.monotonic()
            for conn in list(self.connections.values()):
                if now - conn.last_rx > CONN_TIMEOUT:
                    log.info("Timeout con %s", conn.name)
                    await conn.close()  # el read_loop terminará y hará _drop
                    continue
                try:
                    await conn.send({"t": protocol.PING, "ts": now})
                except Exception:
                    await conn.close()

    def spawn(self, coro) -> None:
        """Lanza una tarea ligada al ciclo de vida del PeerManager."""
        self._spawn(coro)

    def _spawn(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

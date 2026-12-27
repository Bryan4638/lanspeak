"""Gestión de peers: servidor TCP, conexiones autenticadas y estado combinado.

Flujo:
1. Discovery avisa de que existe un peer (id, IPs, puerto).
2. Para no abrir dos conexiones, conecta el lado con el peer_id menor. Si pasados
   unos segundos no lo ha hecho (no nos ve, su red filtra el descubrimiento...),
   conecta el otro lado.
3. Handshake con desafío firmado (Ed25519): cada lado demuestra que posee la
   clave privada de su ID. Así nadie puede hacerse pasar por otro colega.
   En el mismo handshake se intercambian claves X25519 efímeras (firmadas) y a
   partir de ahí todo el tráfico va cifrado de extremo a extremo (ver session.py).
4. Conexión viva con ping/pong (mide latencia y detecta caídas).
5. Si se cae, se reintenta mientras el colega siga a la vista (1, 2, 4... hasta
   30 s entre intentos), y de inmediato cuando cambia la red del equipo.
6. Cada colega cuenta a los demás con quién está conectado: así se encuentran
   dos equipos que no se ven entre sí pero comparten un tercero.
"""

from __future__ import annotations

import asyncio
import ipaddress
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
DIAL_TIMEOUT = 3.0      # abrir el TCP con una dirección
DIAL_STAGGER = 0.25     # ventaja de cada dirección antes de probar también la siguiente
RETRY_MIN = 1.0         # primer reintento tras una caída...
RETRY_MAX = 30.0        # ...y tope de la espera, que se duplica en cada intento
FALLBACK_GRACE = 6.0    # lo que espera el lado de id mayor antes de conectar él
FRESH = 8.0             # una conexión con tráfico más reciente que esto está viva
PROBE_TIMEOUT = 5.0     # tras un cambio de red: plazo para que conteste cada conexión
SUPERVISE_INTERVAL = 1.0
STOP_TIMEOUT = 2.0      # al cerrar: lo que se espera a las conexiones entrantes a medias
HINT_TTL = 90.0         # cuánto se insiste con un colega del que solo tenemos una pista
MAX_TARGETS = 256
MAX_ADDRS = 4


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


@dataclass
class _Target:
    """Un colega con el que queremos estar conectados y cómo llegar a él."""

    addrs: list[str]
    port: int
    since: float                    # desde cuándo lo queremos y no lo tenemos
    next_at: float = 0.0            # próximo intento
    delay: float = RETRY_MIN        # espera tras ese intento
    expires: float | None = None    # las pistas caducan; lo descubierto, no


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
        self.listen_port = 0  # puerto TCP en el que escucha el otro lado (0 = no lo dijo)
        self.said_bye = False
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

    def abort(self) -> None:
        """Corta ya, sin esperar a vaciar lo pendiente: para conexiones muertas, donde
        un cierre normal se queda esperando a un colega que no va a contestar."""
        try:
            self.writer.transport.abort()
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
        self._targets: dict[str, _Target] = {}
        self._stopping = False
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
        self._stopping = False
        self._server = await asyncio.start_server(self._handle_incoming, self._host, self._port)
        self._port = self._server.sockets[0].getsockname()[1]
        log.info("Escuchando TCP en puerto %d", self._port)
        self._spawn(self._keepalive_loop())
        self._spawn(self._supervise_loop())

    async def stop(self) -> None:
        # Desde aquí no se conecta ni se acepta a nadie: una conexión que entrase
        # mientras nos despedimos se quedaría abierta, y el cierre esperándola.
        self._stopping = True
        if self._server:
            self._server.close()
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
            try:  # espera a las conexiones entrantes a medias, pero no indefinidamente
                await asyncio.wait_for(self._server.wait_closed(), STOP_TIMEOUT)
            except asyncio.TimeoutError:
                log.debug("Quedaban conexiones entrantes abiertas al cerrar")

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
        self._want(d.peer_id, d.addresses, d.port)

    def peer_lost(self, peer_id: str) -> None:
        t = self._targets.get(peer_id)
        if t:
            if peer_id in self.connections:
                t.expires = time.monotonic() + HINT_TTL  # si luego se cae, insistir un rato
            else:
                del self._targets[peer_id]
        p = self.peers.get(peer_id)
        if p:
            p.discovered = False
            self._emit(p)

    def connect_manual(self, host: str, port: int) -> None:
        """Conexión directa por IP (si el descubrimiento está bloqueado)."""
        self._spawn(self._connect([host], port, expected_id=None))

    def network_changed(self) -> None:
        """La red del equipo cambió (otra wifi, cable, volver de suspensión): reintentar
        ya con todos y comprobar las conexiones abiertas, que pueden haber muerto en
        silencio (seguían atadas a la IP anterior)."""
        now = time.monotonic()
        for t in self._targets.values():
            t.next_at, t.delay = now, RETRY_MIN
        if self.connections:
            self._spawn(self._probe_all())
        self._supervise()

    # ---------------------------------------------------- a quién conectarse
    def _want(self, peer_id: str, addrs: list[str], port: int, ttl: float | None = None) -> None:
        """Apunta que queremos estar conectados con este colega. `ttl`: es solo una
        pista (de otro colega, o una conexión manual) y caduca si no hay suerte."""
        now = time.monotonic()
        t = self._targets.get(peer_id)
        if t is None:
            if len(self._targets) >= MAX_TARGETS:
                return
            self._targets[peer_id] = _Target(list(addrs)[:MAX_ADDRS], port, since=now, next_at=now,
                                             delay=RETRY_MIN, expires=now + ttl if ttl else None)
        else:
            if ttl is None:
                t.expires = None
            elif t.expires is not None:
                t.expires = now + ttl
            if (port and port != t.port) or any(a not in t.addrs for a in addrs):
                # dirección o puerto nuevos (cambió de red, reinició): probar ya, lo nuevo primero
                t.port = port or t.port
                t.addrs = list(dict.fromkeys([*addrs, *t.addrs]))[:MAX_ADDRS]
                t.next_at, t.delay = now, RETRY_MIN
        self._supervise()

    def _supervise(self) -> None:
        """Intenta conectar con cada colega buscado que no tengamos. Entre intentos
        fallidos la espera se duplica (hasta RETRY_MAX): no hay que rendirse nunca,
        pero tampoco machacar a un equipo apagado."""
        if self._stopping:
            return
        now, me = time.monotonic(), self.identity.peer_id
        for pid, t in list(self._targets.items()):
            if pid in self.connections or pid in self._connecting:
                continue
            if t.expires is not None and now > t.expires:
                del self._targets[pid]
                continue
            if now < t.next_at or not t.port or not t.addrs:
                continue
            if me > pid and now - t.since < FALLBACK_GRACE:
                continue  # le toca al otro lado (id menor); si no llega, lo haremos nosotros
            t.next_at = now + t.delay
            t.delay = min(t.delay * 2, RETRY_MAX)
            self._spawn(self._connect(list(t.addrs), t.port, expected_id=pid))

    async def _supervise_loop(self) -> None:
        while True:
            await asyncio.sleep(SUPERVISE_INTERVAL)
            self._supervise()

    async def _probe_all(self) -> None:
        conns, t0 = list(self.connections.values()), time.monotonic()
        for conn in conns:
            self._spawn(self._ping(conn, t0))
        await asyncio.sleep(PROBE_TIMEOUT)
        for conn in conns:
            if conn.last_rx < t0 and self.connections.get(conn.peer_id) is conn:
                log.info("Sin respuesta de %s tras el cambio de red: se reconecta", conn.name)
                conn.abort()

    # ----------------------------------------------------------- handshake
    async def _connect(self, addrs: list[str], port: int, expected_id: str | None) -> None:
        """Abre el TCP con todas las direcciones casi a la vez y se queda con la primera
        que conteste. Un colega con varias redes (wifi y cable, adaptadores virtuales)
        anuncia direcciones a las que no llegamos: de una en una, cada una costaba
        DIAL_TIMEOUT antes de probar la buena."""
        key = expected_id or f"{addrs}:{port}"
        if key in self._connecting:
            return
        self._connecting.add(key)
        queue = list(dict.fromkeys(addrs))
        dials: dict[asyncio.Task, str] = {}
        try:
            while queue or dials:
                if expected_id and expected_id in self.connections:
                    return  # entretanto conectó el otro lado
                if queue:
                    host = queue.pop(0)
                    dials[asyncio.ensure_future(self._open(host, port))] = host
                done, _ = await asyncio.wait(dials, timeout=DIAL_STAGGER if queue else None,
                                             return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    host, link = dials.pop(task), task.result()
                    if link and await self._shake(link, host, port, expected_id):
                        return
        finally:
            for task in dials:  # las que sobran
                if task.done() and not task.cancelled() and task.result():
                    task.result()[1].close()
                task.cancel()
            self._connecting.discard(key)

    @staticmethod
    async def _open(host: str, port: int):
        try:
            return await asyncio.wait_for(asyncio.open_connection(host, port), DIAL_TIMEOUT)
        except (OSError, asyncio.TimeoutError):
            return None

    async def _shake(self, link, host: str, port: int, expected_id: str | None) -> bool:
        """Handshake sobre un TCP ya abierto; si sale bien, registra la conexión."""
        reader, writer = link
        try:
            conn = await asyncio.wait_for(self._handshake_out(reader, writer, port), HANDSHAKE_TIMEOUT)
        except Exception as e:
            log.debug("Handshake saliente con %s falló: %s", host, e)
            writer.close()
            return False
        except BaseException:
            writer.close()
            raise
        if expected_id and conn.peer_id != expected_id:
            log.warning("%s respondió con un ID distinto al anunciado", host)
            await conn.close()
            return False
        t = self._targets.get(conn.peer_id)
        if t and host in t.addrs:  # la que funcionó, la primera la próxima vez
            t.addrs.remove(host)
            t.addrs.insert(0, host)
        self._register(conn, manual=expected_id is None)
        if expected_id is None:  # manual: si se cae, insistir un rato en la misma dirección
            self._want(conn.peer_id, [host], port, ttl=HINT_TTL)
        return True

    async def _handshake_out(self, reader, writer, port: int = 0) -> Connection:
        my_nonce = os.urandom(32)
        eph = EphemeralKey()
        await protocol.write_frame(writer, {
            "t": protocol.HELLO, "v": config.PROTOCOL_VERSION,
            "id": self.identity.peer_id, "name": self.name, "status": self.status,
            "nonce": my_nonce, "eph": eph.public, "port": self._port,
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
        conn.listen_port = port
        return conn

    async def _handshake_in(self, reader, writer, hello: dict) -> Connection:
        if hello.get("t") != protocol.HELLO:
            raise protocol.ProtocolError("se esperaba hello")
        their_id = str(hello["id"])
        if their_id == self.identity.peer_id:
            raise protocol.ProtocolError("conexión con uno mismo")
        if their_id > self.identity.peer_id:
            # Conecta quien no le tocaba (id mayor): vale como respaldo, pero no si ya
            # estamos conectando nosotros o tenemos una conexión viva; así, cuando los
            # dos lados lo intentan a la vez, ambos se quedan con la misma.
            old = self.connections.get(their_id)
            if their_id in self._connecting or (old and time.monotonic() - old.last_rx < FRESH):
                raise protocol.ProtocolError("ya hay una conexión con ese colega")
        their_eph = bytes(hello["eph"])
        my_nonce = os.urandom(32)
        eph = EphemeralKey()
        await protocol.write_frame(writer, {
            "t": protocol.HELLO_ACK, "v": config.PROTOCOL_VERSION,
            "id": self.identity.peer_id, "name": self.name, "status": self.status,
            "nonce": my_nonce, "eph": eph.public, "port": self._port,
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
        port = hello.get("port")
        conn.listen_port = port if isinstance(port, int) and 0 < port < 65536 else 0
        return conn

    async def _handle_incoming(self, reader, writer) -> None:
        try:
            first = await asyncio.wait_for(protocol.read_frame(reader), HANDSHAKE_TIMEOUT)
        except Exception:
            writer.close()
            return
        if self._stopping:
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
        if self._stopping:  # el handshake terminó cuando ya estábamos cerrando
            conn.abort()
            return
        old = self.connections.get(conn.peer_id)
        if old:
            # Ya había una: el otro lado perdió la suya (nosotros aún no lo habíamos
            # notado) y ha vuelto a conectar. Nos quedamos con la nueva, y para los
            # servicios cuenta como caída y reconexión: él ya dio por perdidas salas,
            # llamadas y avisos pendientes, así que hay que volver a sincronizar.
            old.abort()
            prev = self.peers.get(conn.peer_id)
            if prev and prev.connected:
                prev.connected = False
                for cb in self._on_update:
                    cb(prev)
        self.connections[conn.peer_id] = conn
        p = self.peers.get(conn.peer_id) or PeerState(conn.peer_id, conn.name)
        self.peers[conn.peer_id] = p
        p.name = conn.name
        p.status = conn.status
        p.address = conn.remote_host or p.address
        p.port = conn.listen_port or p.port
        p.connected = True
        p.manual = p.manual or manual
        t = self._targets.get(conn.peer_id)
        if t:
            t.delay = RETRY_MIN
        log.info("Conectado con %s (%s)", p.name, p.fingerprint)
        self._emit(p)
        self._spawn(self._read_loop(conn))
        self._spawn(self._share_peers(conn))

    # ------------------------------------------------- colegas de mis colegas
    @staticmethod
    def _entry(conn: Connection) -> dict | None:
        host = conn.remote_host
        return {"id": conn.peer_id, "port": conn.listen_port, "addrs": [host]} if host and conn.listen_port else None

    async def _share_peers(self, new: Connection) -> None:
        """Al conectar con alguien: le digo con quién más estoy conectado, y a ellos
        les digo cómo llegar a él. Dos equipos que no se descubren entre sí (wifi y
        cable, descubrimiento filtrado...) se encuentran si comparten un colega."""
        others = [c for c in self.connections.values() if c is not new]
        entries = [e for c in others if (e := self._entry(c))]
        if entries:
            await self.send(new.peer_id, {"t": protocol.PEERS, "list": entries[:MAX_TARGETS]})
        mine = self._entry(new)
        if mine:
            for c in others:
                await self.send(c.peer_id, {"t": protocol.PEERS, "list": [mine]})

    def _rx_peers(self, msg: dict[str, Any]) -> None:
        entries = msg.get("list")
        for e in entries[:MAX_TARGETS] if isinstance(entries, list) else []:
            try:
                pid, port = e["id"], e["port"]
                addrs = [a for a in e["addrs"][:MAX_ADDRS] if ipaddress.ip_address(a).is_private]
            except (KeyError, TypeError, ValueError):
                continue
            if (not isinstance(pid, str) or not isinstance(port, int) or not 0 < port < 65536 or not addrs
                    or pid == self.identity.peer_id or pid in self.connections):
                continue
            # Solo es una pista: el handshake comprueba que quien contesta es ese colega
            self._want(pid, addrs, port, ttl=HINT_TTL)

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
        elif t == protocol.PEERS:
            self._rx_peers(msg)
        elif t == protocol.BYE:
            conn.said_bye = True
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
        t = self._targets.get(conn.peer_id)
        if t:
            if conn.said_bye and t.expires is not None:
                del self._targets[conn.peer_id]  # cerró LanSpeak: no insistir con una pista
            else:  # volver a intentarlo enseguida, y luego cada vez más espaciado
                now = time.monotonic()
                t.since, t.next_at, t.delay = now, now + RETRY_MIN, RETRY_MIN
                if t.expires is not None:
                    t.expires = now + HINT_TTL
        p = self.peers.get(conn.peer_id)
        if p:
            p.connected = False
            p.latency_ms = None
            log.info("Desconectado de %s", p.name)
            self._emit(p)

    async def _keepalive_loop(self) -> None:
        while True:
            await asyncio.sleep(PING_INTERVAL)
            now = time.monotonic()
            for conn in list(self.connections.values()):
                if now - conn.last_rx > CONN_TIMEOUT:
                    log.info("Timeout con %s", conn.name)
                    conn.abort()  # el read_loop terminará y hará _drop
                else:
                    self._spawn(self._ping(conn, now))

    async def _ping(self, conn: Connection, now: float) -> None:
        """Cada ping va en su tarea: uno atascado (el otro lado no lee) no debe
        retrasar los pings ni los timeouts de los demás colegas."""
        try:
            await asyncio.wait_for(conn.send({"t": protocol.PING, "ts": now}), PING_INTERVAL)
        except asyncio.TimeoutError:
            pass  # si está muerta, la cortará el timeout de recepción
        except Exception:
            conn.abort()

    def spawn(self, coro) -> None:
        """Lanza una tarea ligada al ciclo de vida del PeerManager."""
        self._spawn(coro)

    def _spawn(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

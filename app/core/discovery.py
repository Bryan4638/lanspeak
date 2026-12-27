"""Descubrimiento automático de clientes en la red local.

Dos mecanismos en paralelo, fusionados en una sola vista:

* mDNS / DNS-SD (zeroconf): estándar, rápido, funciona en la mayoría de redes.
* Broadcast UDP firmado: respaldo para redes donde el multicast está filtrado.

Un peer se considera visible mientras mDNS lo anuncie o mientras su último
broadcast tenga menos de PEER_TIMEOUT segundos.

La red del equipo puede cambiar con LanSpeak abierto (se arrancó sin wifi, se
cambia de red, el portátil vuelve de suspensión). mDNS se queda atado a las
interfaces que había al arrancar, así que se vigilan las direcciones locales y,
cuando cambian, se rehace mDNS, se vuelve a anunciar y se avisa para reintentar
las conexiones.

Además del broadcast, el anuncio se envía directamente (unicast) a quien acaba
de aparecer y a las últimas direcciones conocidas de los colegas: sirve en
redes que filtran broadcast y multicast pero dejan pasar el tráfico directo.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import msgpack
from zeroconf import IPVersion, ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

from app import config
from app.core import netutil, protocol
from app.core.identity import Identity, verify

log = logging.getLogger(__name__)

NET_CHECK_INTERVAL = 3.0   # cada cuánto se mira si cambiaron las direcciones locales
SLEEP_GAP = 10.0           # si el reloj salta más que esto, el equipo estuvo suspendido
MDNS_RETRY = 15.0          # si mDNS no arrancó, volver a intentarlo
BURST = (0.0, 1.0, 2.0)    # anuncios seguidos al arrancar y al cambiar la red
KNOWN_EVERY = 10           # anuncio directo a colegas conocidos: 1 de cada N anuncios
MAX_KNOWN = 32


@dataclass
class DiscoveredPeer:
    peer_id: str
    name: str
    port: int
    status: str
    addresses: list[str]
    # Fuentes que lo ven: "mdns" y/o "bcast" (con su timestamp de último anuncio)
    mdns: bool = False
    bcast_seen: float = 0.0
    extra: dict = field(default_factory=dict)

    def alive(self, now: float) -> bool:
        return self.mdns or (now - self.bcast_seen) < config.PEER_TIMEOUT


OnPeer = Callable[[DiscoveredPeer], None]
OnGone = Callable[[str], None]


class Discovery:
    def __init__(
        self,
        identity: Identity,
        name: str,
        port: int,
        on_peer: OnPeer,
        on_gone: OnGone,
        *,
        use_mdns: bool = True,
        use_broadcast: bool = True,
        broadcast_port: int = config.BROADCAST_PORT,
    ) -> None:
        self.identity = identity
        self.name = name
        self.port = port
        self.status = "online"
        self._on_peer = on_peer
        self._on_gone = on_gone
        self._use_mdns = use_mdns
        self._use_bcast = use_broadcast
        self._bcast_port = broadcast_port

        self.peers: dict[str, DiscoveredPeer] = {}
        self._mdns_names: dict[str, str] = {}  # nombre de servicio -> peer_id
        self._azc: AsyncZeroconf | None = None
        self._browser: AsyncServiceBrowser | None = None
        self._info: AsyncServiceInfo | None = None
        self._sock: socket.socket | None = None
        self._tasks: set[asyncio.Task] = set()
        self._running = False
        self._addrs: list[str] = []
        # Lo conecta el nodo: reintentar conexiones / últimas IP conocidas de los colegas
        self.on_network_change: Callable[[], None] | None = None
        self.known_hosts: Callable[[], list[str]] | None = None

    # ------------------------------------------------------------------ API
    async def start(self) -> None:
        self._running = True
        self._addrs = self._local_addrs()
        if self._use_mdns:
            await self._start_mdns()
        if self._use_bcast:
            try:
                self._sock = netutil.make_broadcast_socket(self._bcast_port)
                self._spawn(self._bcast_recv_loop())
                self._spawn(self._bcast_send_loop())
                self._spawn(self._announce_burst())
            except OSError:
                log.exception("Broadcast UDP no disponible")
        self._spawn(self._reaper_loop())
        self._spawn(self._net_watch_loop())

    async def stop(self) -> None:
        self._running = False
        if self._sock:
            self._send_bcast({"t": protocol.BYE})
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self._stop_mdns()
        if self._sock:
            self._sock.close()
            self._sock = None

    async def update(self, *, name: str | None = None, status: str | None = None) -> None:
        if name is not None:
            self.name = name
        if status is not None:
            self.status = status
        self._send_announce()
        if self._azc and self._info:
            try:
                self._info = self._build_service_info()
                await self._azc.async_update_service(self._info)
            except Exception:
                log.exception("No se pudo actualizar el anuncio mDNS")

    # ----------------------------------------------------------------- mDNS
    def _service_name(self) -> str:
        return f"{self.identity.fingerprint}.{config.SERVICE_TYPE}"

    def _build_service_info(self) -> AsyncServiceInfo:
        # Al actualizar hay que reutilizar el nombre registrado (zeroconf puede
        # haberlo cambiado si hubo colisión) y siempre indicar un "server".
        name = self._info.name if self._info else self._service_name()
        return AsyncServiceInfo(
            config.SERVICE_TYPE,
            name,
            server=f"lanspeak-{self.identity.fingerprint.lower()}.local.",
            port=self.port,
            parsed_addresses=netutil.local_ipv4_addresses(),
            properties={
                "id": self.identity.peer_id,
                "name": self.name[:60],
                "status": self.status,
                "v": str(config.PROTOCOL_VERSION),
            },
        )

    async def _start_mdns(self) -> bool:
        try:
            self._azc = AsyncZeroconf(ip_version=IPVersion.V4Only)
            self._info = self._build_service_info()
            await self._azc.async_register_service(self._info, allow_name_change=True)
            self._browser = AsyncServiceBrowser(
                self._azc.zeroconf, config.SERVICE_TYPE, handlers=[self._on_mdns_change]
            )
            return True
        except Exception:
            log.exception("mDNS no disponible por ahora; queda el broadcast y se reintentará")
            await self._stop_mdns()
            return False

    async def _stop_mdns(self) -> None:
        azc, browser, info = self._azc, self._browser, self._info
        self._azc = self._browser = self._info = None
        if not azc:
            return
        try:  # con la red caída despedirse puede atascarse: no esperar de más
            if browser:
                await asyncio.wait_for(browser.async_cancel(), 2.0)
            if info:
                await asyncio.wait_for(azc.async_unregister_service(info), 2.0)
        except Exception:
            pass
        try:
            await asyncio.wait_for(azc.async_close(), 3.0)
        except Exception:
            pass

    async def _restart_mdns(self) -> None:
        """zeroconf solo escucha en las interfaces que había al crearlo: tras un
        cambio de red hay que rehacerlo (y anunciar las direcciones nuevas)."""
        await self._stop_mdns()
        self._mdns_names.clear()
        for pid, p in list(self.peers.items()):  # se volverán a ver si siguen ahí
            if p.mdns:
                p.mdns = False
                self._check_gone(pid)
        if self._running:
            await self._start_mdns()

    def _on_mdns_change(self, zeroconf, service_type: str, name: str, state_change: ServiceStateChange) -> None:
        if name == self._service_name():
            return
        if state_change is ServiceStateChange.Removed:
            pid = self._mdns_names.pop(name, None)
            if pid and pid in self.peers:
                self.peers[pid].mdns = False
                self._check_gone(pid)
        else:
            self._spawn(self._resolve_mdns(service_type, name))

    async def _resolve_mdns(self, service_type: str, name: str) -> None:
        azc = self._azc
        if not azc:
            return
        info = AsyncServiceInfo(service_type, name)
        if not await info.async_request(azc.zeroconf, 3000) or azc is not self._azc:
            return
        props = {k.decode(): (v.decode() if v else "") for k, v in (info.properties or {}).items()}
        pid = props.get("id", "")
        if not pid or pid == self.identity.peer_id:
            return
        self._mdns_names[name] = pid
        addrs = info.parsed_addresses(IPVersion.V4Only)
        self._upsert(pid, props.get("name", "?"), info.port or 0, props.get("status", "online"), addrs, mdns=True)

    # ------------------------------------------------------------ broadcast
    def _announce_payload(self) -> dict:
        body = {
            "t": "announce",
            "v": config.PROTOCOL_VERSION,
            "id": self.identity.peer_id,
            "name": self.name[:60],
            "port": self.port,
            "status": self.status,
            "ts": int(time.time()),
        }
        return body

    def _send_announce(self) -> None:
        if self._sock:
            self._send_bcast(self._announce_payload())

    def _packet(self, body: dict) -> bytes:
        raw = protocol.pack(dict(body, id=self.identity.peer_id))
        return protocol.pack({"b": raw, "s": self.identity.sign(raw)})

    def _sendto(self, packet: bytes, hosts: list[str]) -> None:
        for host in hosts:
            try:
                self._sock.sendto(packet, (host, self._bcast_port))  # type: ignore[union-attr]
            except OSError:
                pass  # interfaz caída, red sin broadcast, etc.

    def _send_bcast(self, body: dict) -> None:
        self._sendto(self._packet(body), netutil.broadcast_addresses())

    def _send_known(self) -> None:
        """Anuncio directo a las últimas direcciones conocidas de los colegas que ahora
        mismo no vemos (redes que filtran el broadcast)."""
        if not self._sock or not self.known_hosts:
            return
        mine = set(netutil.local_ipv4_addresses())
        seen = {a for p in self.peers.values() for a in p.addresses}
        hosts = []
        for host in self.known_hosts()[:MAX_KNOWN]:
            try:
                if ipaddress.ip_address(host).is_private and host not in mine and host not in seen:
                    hosts.append(host)
            except ValueError:
                pass
        if hosts:
            self._sendto(self._packet(self._announce_payload()), hosts)

    async def _bcast_send_loop(self) -> None:
        n = 0
        while self._running:
            self._send_announce()
            if n % KNOWN_EVERY == 0:
                self._send_known()
            n += 1
            await asyncio.sleep(config.BROADCAST_INTERVAL)

    async def _announce_burst(self) -> None:
        """Varios anuncios seguidos: que nos vean ya, sin esperar al siguiente turno
        (y aunque se pierda alguno, cosa normal justo al conectarse a una wifi)."""
        for delay in BURST:
            await asyncio.sleep(delay)
            self._send_announce()
            self._send_known()

    async def _bcast_recv_loop(self) -> None:
        loop = asyncio.get_running_loop()
        assert self._sock
        while self._running:
            try:
                data, (host, _) = await loop.sock_recvfrom(self._sock, 2048)
            except ConnectionResetError:
                # Windows: un envío directo anterior rebotó (allí no hay nadie escuchando).
                # No es un fallo del socket: seguir leyendo.
                await asyncio.sleep(0)
                continue
            except (OSError, asyncio.CancelledError):
                if not self._running:
                    return
                await asyncio.sleep(0.5)
                continue
            self._handle_bcast(data, host)

    def _handle_bcast(self, data: bytes, host: str) -> None:
        try:
            outer = msgpack.unpackb(data, raw=False)
            raw, sig = outer["b"], outer["s"]
            msg = protocol.unpack(raw)
        except Exception:
            return
        pid = msg.get("id")
        if not isinstance(pid, str) or pid == self.identity.peer_id:
            return
        if not verify(pid, raw, sig):
            log.debug("broadcast con firma inválida desde %s", host)
            return
        if msg["t"] == protocol.BYE:
            if pid in self.peers:
                self.peers[pid].bcast_seen = 0.0
                self.peers[pid].mdns = False  # se despidió explícitamente
                self._check_gone(pid)
        elif msg["t"] == "announce":
            p = self.peers.get(pid)
            new = p is None or not p.alive(time.monotonic())
            self._upsert(pid, str(msg.get("name", "?")), int(msg.get("port", 0)),
                         str(msg.get("status", "online")), [host], bcast=True)
            if new and self._sock and self._running:
                # Recién aparecido: contestarle directamente para que nos vea ya, y aunque
                # nuestro broadcast no le llegue. (No hace eco: al recibirlo ya nos conoce.)
                self._sendto(self._packet(self._announce_payload()), [host])

    # ------------------------------------------------------- cambios de red
    @staticmethod
    def _local_addrs() -> list[str]:
        return sorted(netutil.local_ipv4_addresses())

    async def _net_watch_loop(self) -> None:
        last_wall, last_try = time.time(), time.monotonic()
        while self._running:
            await asyncio.sleep(NET_CHECK_INTERVAL)
            wall, addrs = time.time(), self._local_addrs()
            woke = wall - last_wall > NET_CHECK_INTERVAL + SLEEP_GAP
            last_wall = wall
            if addrs != self._addrs or woke:
                log.info("Cambio de red (%s): %s -> %s", "vuelta de suspensión" if woke else "direcciones",
                         ",".join(self._addrs), ",".join(addrs))
                self._addrs = addrs
                last_try = time.monotonic()
                await self._network_changed()
            elif self._use_mdns and not self._azc and time.monotonic() - last_try > MDNS_RETRY:
                last_try = time.monotonic()
                await self._start_mdns()

    async def _network_changed(self) -> None:
        if self._use_mdns:
            await self._restart_mdns()
        if self._sock:
            self._spawn(self._announce_burst())
        if self.on_network_change:
            self.on_network_change()

    # -------------------------------------------------------------- común
    def _upsert(self, pid: str, name: str, port: int, status: str, addrs: list[str],
                *, mdns: bool = False, bcast: bool = False) -> None:
        p = self.peers.get(pid)
        changed = p is None
        if p is None:
            p = DiscoveredPeer(pid, name, port, status, list(addrs))
            self.peers[pid] = p
        else:
            changed = (p.name, p.port, p.status) != (name, port, status) or not p.alive(time.monotonic())
            p.name, p.port, p.status = name, port, status
            for a in addrs:
                if a not in p.addresses:
                    p.addresses.insert(0, a)
                    changed = True
        if mdns:
            p.mdns = True
        if bcast:
            p.bcast_seen = time.monotonic()
        if changed:
            self._on_peer(p)

    def _check_gone(self, pid: str) -> None:
        p = self.peers.get(pid)
        if p and not p.alive(time.monotonic()):
            del self.peers[pid]
            self._on_gone(pid)

    async def _reaper_loop(self) -> None:
        while self._running:
            await asyncio.sleep(2.0)
            for pid in list(self.peers):
                self._check_gone(pid)

    def _spawn(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

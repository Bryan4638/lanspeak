"""Dos PeerManager reales hablando por TCP en localhost."""

import asyncio

import pytest

from app.core import peers as peers_mod
from app.core.discovery import DiscoveredPeer
from app.core.identity import Identity
from app.core.peers import PeerManager


async def wait_for(cond, timeout=5.0):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("timeout esperando condición")
        await asyncio.sleep(0.02)


@pytest.fixture
async def pair():
    a = PeerManager(Identity.generate(), "Ana", host="127.0.0.1")
    b = PeerManager(Identity.generate(), "Beto", host="127.0.0.1")
    await a.start()
    await b.start()
    yield a, b
    await a.stop()
    await b.stop()


def announce(target: PeerManager, other: PeerManager) -> None:
    target.peer_discovered(DiscoveredPeer(other.identity.peer_id, other.name, other.port,
                                          other.status, ["127.0.0.1"], mdns=True))


async def test_discovery_leads_to_authenticated_connection(pair):
    a, b = pair
    announce(a, b)
    announce(b, a)
    await wait_for(lambda: a.identity.peer_id in b.connections and b.identity.peer_id in a.connections)
    # Solo una conexión TCP (la abre el id menor)
    outgoing = [c.outgoing for c in (a.connections[b.identity.peer_id], b.connections[a.identity.peer_id])]
    assert sorted(outgoing) == [False, True]
    assert a.peers[b.identity.peer_id].name == "Beto"
    assert b.peers[a.identity.peer_id].connected


async def test_status_propagates(pair):
    a, b = pair
    announce(a, b)
    announce(b, a)
    await wait_for(lambda: a.identity.peer_id in b.connections and b.identity.peer_id in a.connections)
    await a.set_profile(name="Ana María", status="busy")
    await wait_for(lambda: b.peers[a.identity.peer_id].status == "busy")
    assert b.peers[a.identity.peer_id].name == "Ana María"


async def test_manual_connect(pair):
    a, b = pair
    a.connect_manual("127.0.0.1", b.port)
    await wait_for(lambda: b.identity.peer_id in a.connections)
    await wait_for(lambda: a.identity.peer_id in b.connections)


async def test_disconnect_detected(pair):
    a, b = pair
    removed = []
    b.on_remove(removed.append)
    a.connect_manual("127.0.0.1", b.port)
    await wait_for(lambda: a.identity.peer_id in b.connections)
    await a.stop()
    await wait_for(lambda: a.identity.peer_id not in b.connections)
    assert removed == [a.identity.peer_id]  # no descubierto y no manual en b => se quita


async def test_impostor_rejected(pair):
    """Un cliente que anuncia un id ajeno no supera el handshake."""
    a, b = pair
    impostor = PeerManager(b.identity.__class__.generate(), "Falso", host="127.0.0.1")
    await impostor.start()
    try:
        # a cree que en el puerto del impostor está b
        a.peer_discovered(DiscoveredPeer(b.identity.peer_id if a.identity.peer_id < b.identity.peer_id
                                         else "f" * 64, "Beto", impostor.port, "online", ["127.0.0.1"], mdns=True))
        await asyncio.sleep(0.5)
        assert not a.connections
    finally:
        await impostor.stop()


# ------------------------------------------------- reconexión y respaldo
@pytest.fixture
def fast(monkeypatch):
    """Los mismos mecanismos, con esperas cortas."""
    for name, value in (("RETRY_MIN", 0.1), ("SUPERVISE_INTERVAL", 0.05), ("FALLBACK_GRACE", 0.5),
                        ("PROBE_TIMEOUT", 0.3), ("DIAL_TIMEOUT", 0.5)):
        monkeypatch.setattr(peers_mod, name, value)


@pytest.fixture
async def lo_hi(fast):
    """Dos gestores ordenados por id: `lo` (menor) es a quien le toca conectar."""
    ids = sorted((Identity.generate(), Identity.generate()), key=lambda i: i.peer_id)
    lo = PeerManager(ids[0], "Menor", host="127.0.0.1")
    hi = PeerManager(ids[1], "Mayor", host="127.0.0.1")
    await lo.start()
    await hi.start()
    yield lo, hi
    await lo.stop()
    await hi.stop()


def linked(a: PeerManager, b: PeerManager) -> bool:
    return b.identity.peer_id in a.connections and a.identity.peer_id in b.connections


async def outage(pm: PeerManager, seconds: float) -> None:
    """El equipo deja de ser alcanzable un rato (wifi caída, portátil suspendido)."""
    pm._server.close()
    for c in list(pm.connections.values()):
        c.abort()
    await asyncio.sleep(seconds)
    pm._server = await asyncio.start_server(pm._handle_incoming, "127.0.0.1", pm.port)


async def test_reconnects_after_a_long_outage(lo_hi):
    """Regresión: tras la caída solo se reintentaba una vez; si ese intento fallaba,
    la conexión no volvía hasta reiniciar (el descubrimiento seguía viendo al otro)."""
    lo, hi = lo_hi
    announce(lo, hi)
    announce(hi, lo)
    await wait_for(lambda: linked(lo, hi))
    await outage(hi, 1.0)                       # varios reintentos fallan entretanto
    await wait_for(lambda: linked(lo, hi))
    await outage(lo, 1.0)                       # y también si quien se cae es el que conecta
    await wait_for(lambda: linked(lo, hi))


async def test_retries_back_off(lo_hi):
    lo, hi = lo_hi
    hi._server.close()
    announce(lo, hi)
    t = lo._targets[hi.identity.peer_id]
    await wait_for(lambda: t.delay >= 0.8, timeout=15)   # 0.1 → 0.2 → 0.4 → 0.8...: cada vez más espaciado
    assert t.delay <= peers_mod.RETRY_MAX
    lo.network_changed()                             # un cambio de red vuelve a intentarlo ya
    assert t.delay <= 0.2


async def test_higher_id_connects_if_the_other_side_never_does(lo_hi):
    """Descubrimiento en un solo sentido: `hi` ve a `lo`, pero `lo` no ve a `hi`."""
    lo, hi = lo_hi
    announce(hi, lo)
    await asyncio.sleep(0.2)
    assert not linked(lo, hi)                   # de entrada espera a que conecte `lo`
    await wait_for(lambda: linked(lo, hi))
    assert hi.connections[lo.identity.peer_id].outgoing


async def test_both_sides_dialing_at_once_keep_the_same_connection(lo_hi):
    lo, hi = lo_hi
    drops = []
    for pm in (lo, hi):
        pm.on_update(lambda p: drops.append(p.name) if not p.connected else None)
    await asyncio.gather(lo._connect(["127.0.0.1"], hi.port, hi.identity.peer_id),
                         hi._connect(["127.0.0.1"], lo.port, lo.identity.peer_id))
    await wait_for(lambda: linked(lo, hi))
    await asyncio.sleep(0.3)
    assert linked(lo, hi) and drops == []
    assert lo.connections[hi.identity.peer_id].outgoing and not hi.connections[lo.identity.peer_id].outgoing


async def test_network_change_drops_dead_connections(lo_hi):
    lo, hi = lo_hi
    announce(lo, hi)
    announce(hi, lo)
    await wait_for(lambda: linked(lo, hi))
    old = lo.connections[hi.identity.peer_id]

    async def deaf(conn, msg):                  # `hi` deja de contestar (su conexión murió en silencio)
        pass
    hi._dispatch = deaf
    lo.network_changed()
    await asyncio.sleep(0.15)
    assert lo.connections.get(hi.identity.peer_id) is old   # aún dentro del plazo
    await wait_for(lambda: lo.connections.get(hi.identity.peer_id) is not old)


async def test_healthy_connections_survive_a_network_change(lo_hi, monkeypatch):
    monkeypatch.setattr(peers_mod, "PROBE_TIMEOUT", 1.0)
    lo, hi = lo_hi
    announce(lo, hi)
    announce(hi, lo)
    await wait_for(lambda: linked(lo, hi))
    old = lo.connections[hi.identity.peer_id]
    lo.network_changed()
    hi.network_changed()
    await asyncio.sleep(1.4)
    assert lo.connections.get(hi.identity.peer_id) is old


async def test_peers_meet_through_a_common_peer(fast):
    """Ana y Beto no se descubren entre sí, pero los dos conectan con Carla."""
    pms = [PeerManager(Identity.generate(), n, host="127.0.0.1") for n in ("Ana", "Beto", "Carla")]
    a, b, c = pms
    for pm in pms:
        await pm.start()
    try:
        a.connect_manual("127.0.0.1", c.port)
        await wait_for(lambda: linked(a, c))
        assert not linked(a, b)
        b.connect_manual("127.0.0.1", c.port)
        await wait_for(lambda: linked(a, b) and linked(b, c))
    finally:
        for pm in pms:
            await pm.stop()


async def test_peer_hints_are_validated(lo_hi):
    lo, hi = lo_hi
    other = Identity.generate().peer_id
    lo._rx_peers({"list": [
        {"id": other, "port": 5000, "addrs": ["8.8.8.8"]},               # fuera de la red local
        {"id": other, "port": 0, "addrs": ["10.0.0.5"]},                 # sin puerto
        {"id": lo.identity.peer_id, "port": 5000, "addrs": ["10.0.0.5"]},  # yo mismo
        {"id": other, "port": 5000, "addrs": ["no-es-una-ip"]},
        {"id": 7, "port": 5000, "addrs": ["10.0.0.5"]},
        "basura",
    ]})
    lo._rx_peers({"list": "basura"})
    assert lo._targets == {}
    lo._rx_peers({"list": [{"id": other, "port": 5000, "addrs": ["10.0.0.5"]}]})
    assert lo._targets[other].addrs == ["10.0.0.5"] and lo._targets[other].expires is not None


async def test_unreachable_address_does_not_delay_the_good_one(lo_hi, monkeypatch):
    """Un colega con varias redes anuncia direcciones a las que no llegamos: se
    prueban a la vez en lugar de esperar el timeout de cada una."""
    lo, hi = lo_hi
    real = PeerManager._open

    async def slow_open(host, port):
        if host == "10.9.9.9":                  # no contesta nunca
            await asyncio.sleep(5)
            return None
        return await real(host, port)
    monkeypatch.setattr(PeerManager, "_open", staticmethod(slow_open))
    t0 = asyncio.get_running_loop().time()
    lo.peer_discovered(DiscoveredPeer(hi.identity.peer_id, hi.name, hi.port, hi.status,
                                      ["10.9.9.9", "127.0.0.1"], mdns=True))
    await wait_for(lambda: linked(lo, hi), timeout=3)
    assert asyncio.get_running_loop().time() - t0 < 1.5
    assert lo._targets[hi.identity.peer_id].addrs[0] == "127.0.0.1"    # la buena, primera la próxima vez


async def test_replaced_connection_counts_as_a_reconnection(lo_hi):
    """`lo` perdió la conexión y vuelve a conectar antes de que `hi` note la caída:
    `hi` debe avisar de caída + conexión para que salas, llamadas, etc. se resincronicen."""
    lo, hi = lo_hi
    announce(lo, hi)
    announce(hi, lo)
    await wait_for(lambda: linked(lo, hi))
    old = hi.connections[lo.identity.peer_id]
    seen = []
    hi.on_update(lambda p: seen.append(p.connected))
    link = await PeerManager._open("127.0.0.1", hi.port)
    assert await lo._shake(link, "127.0.0.1", hi.port, hi.identity.peer_id)
    await wait_for(lambda: hi.connections.get(lo.identity.peer_id) not in (None, old))
    assert seen[:2] == [False, True]
    await asyncio.sleep(0.3)
    assert linked(lo, hi)
    assert hi.peers[lo.identity.peer_id].connected and lo.peers[hi.identity.peer_id].connected


async def test_stop_does_not_wait_for_late_or_half_open_connections(fast, monkeypatch):
    """Regresión: una conexión que entra mientras se cierra (o un TCP que nunca manda
    nada) dejaba el cierre esperando; en la app, LanSpeak no terminaba de salir."""
    monkeypatch.setattr(peers_mod, "STOP_TIMEOUT", 0.5)
    a = PeerManager(Identity.generate(), "Ana", host="127.0.0.1")
    b = PeerManager(Identity.generate(), "Beto", host="127.0.0.1")
    await a.start()
    await b.start()
    try:
        _, idle = await asyncio.open_connection("127.0.0.1", a.port)     # TCP abierto y mudo
        a._stopping = True                      # Ana empieza a cerrar...
        b.connect_manual("127.0.0.1", a.port)   # ...y justo entonces conecta Beto
        await asyncio.sleep(0.3)
        assert a.connections == {}              # no se registra a nadie durante el cierre
        t0 = asyncio.get_running_loop().time()
        await a.stop()
        assert asyncio.get_running_loop().time() - t0 < 3
        idle.close()
        await wait_for(lambda: a.identity.peer_id not in b.connections)
    finally:
        await b.stop()

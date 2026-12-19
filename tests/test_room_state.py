"""Estado replicado de salas: permisos y convergencia (sin red)."""

import random

from app.core.identity import Identity
from app.core.rooms import LOBBY_ID, Op, RoomState


class Clock:
    def __init__(self):
        self.lc = 0

    def op(self, who, kind, data):
        self.lc += 1
        return Op.make(who, self.lc, kind, data)


ana, beto, carla = Identity.generate(), Identity.generate(), Identity.generate()


def test_lobby_always_exists_and_is_immutable():
    c = Clock()
    st = RoomState.build([c.op(ana, "room.delete", {"room": LOBBY_ID}),
                          c.op(ana, "room.update", {"room": LOBBY_ID, "name": "X"})])
    assert st.alive(LOBBY_ID).name == "Sala general"


def test_create_and_owner_permissions():
    c = Clock()
    create = c.op(ana, "room.create", {"name": "  Juegos  ", "parent": None})
    rid = create.id
    ops = [create,
           c.op(beto, "room.update", {"room": rid, "name": "Hackeada"}),  # sin permiso
           c.op(ana, "room.update", {"room": rid, "topic": "Partidas de los viernes"})]
    st = RoomState.build(ops)
    r = st.alive(rid)
    assert (r.name, r.owner, r.topic) == ("Juegos", ana.peer_id, "Partidas de los viernes")


def test_admin_rights_and_subrooms():
    c = Clock()
    create = c.op(ana, "room.create", {"name": "Juegos", "parent": None})
    rid = create.id
    sub_denied = c.op(beto, "room.create", {"name": "Sub", "parent": rid})
    grant = c.op(ana, "room.role", {"room": rid, "target": beto.peer_id, "role": "admin"})
    sub_ok = c.op(beto, "room.create", {"name": "Sub", "parent": rid})
    beto_grants = c.op(beto, "room.role", {"room": rid, "target": carla.peer_id, "role": "admin"})
    st = RoomState.build([create, sub_denied, grant, sub_ok, beto_grants])
    assert st.alive(sub_denied.id) is None
    assert st.alive(sub_ok.id).parent == rid
    assert st.role(sub_ok.id, beto.peer_id) == "owner"  # creó la subsala
    assert st.role(sub_ok.id, ana.peer_id) == "owner"  # heredado del padre
    assert st.role(rid, carla.peer_id) == "none"  # un admin no puede nombrar admins


def test_ban_hierarchy():
    c = Clock()
    create = c.op(ana, "room.create", {"name": "R", "parent": None})
    rid = create.id
    ops = [create,
           c.op(ana, "room.role", {"room": rid, "target": beto.peer_id, "role": "admin"}),
           c.op(beto, "room.ban", {"room": rid, "target": ana.peer_id}),  # admin no veta al dueño
           c.op(beto, "room.ban", {"room": rid, "target": carla.peer_id})]
    st = RoomState.build(ops)
    assert not st.is_banned(rid, ana.peer_id)
    assert st.is_banned(rid, carla.peer_id)


def test_delete_cascades_and_cycles_rejected():
    c = Clock()
    a = c.op(ana, "room.create", {"name": "A", "parent": None})
    b = c.op(ana, "room.create", {"name": "B", "parent": a.id})
    cycle = c.op(ana, "room.update", {"room": a.id, "parent": b.id})
    st = RoomState.build([a, b, cycle])
    assert st.alive(a.id).parent is None
    st = RoomState.build([a, b, cycle, c.op(ana, "room.delete", {"room": a.id})])
    assert st.alive(a.id) is None and st.alive(b.id) is None


def test_order_independence():
    """Todos los clientes convergen aunque reciban las operaciones en otro orden."""
    c = Clock()
    create = c.op(ana, "room.create", {"name": "R", "parent": None})
    ops = [create,
           c.op(ana, "room.role", {"room": create.id, "target": beto.peer_id, "role": "admin"}),
           c.op(beto, "room.update", {"room": create.id, "name": "Renombrada"}),
           c.op(ana, "room.update", {"room": create.id, "topic": "t"}),
           c.op(beto, "room.ban", {"room": create.id, "target": carla.peer_id})]
    ref = RoomState.build(ops).rooms[create.id]
    for seed in range(20):
        shuffled = ops[:]
        random.Random(seed).shuffle(shuffled)
        r = RoomState.build(shuffled).rooms[create.id]
        assert (r.name, r.topic, r.admins, r.banned) == (ref.name, ref.topic, ref.admins, ref.banned)
    assert ref.name == "Renombrada"


def test_forged_op_rejected():
    op = Op.make(ana, 1, "room.create", {"name": "R", "parent": None})
    assert Op.parse(op.wire()) == op
    forged = dict(op.wire(), sig=beto.sign(op.raw))  # firma de otro
    assert Op.parse(forged) is None
    assert Op.parse({"raw": b"basura", "sig": b"x"}) is None

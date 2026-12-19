"""Sonidos de la app y colegas silenciados.

Decide cuándo suena cada cosa:
- Llamada entrante: tono en bucle hasta contestar/colgar. Llamando: tono de espera.
  Al conectar y al colgar, un aviso corto.
- Mensajes, toques, colegas que entran o salen de mi sala, entrar/salir yo,
  silenciar/activar el micro.

Colegas silenciados: sus llamadas no suenan (sale el aviso para contestar, pero
sin tono ni notificación), sus mensajes no suenan ni notifican y sus toques
quedan en el chat sin saltar en pantalla. Ensordecido: solo suena el tono de
llamada.
"""

from __future__ import annotations

import json
import time

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from app.core.audio import sounds as S
from app.core.node import Node
from app.core.voice import Call

# Tras entrar en una sala, la presencia de los demás va llegando poco a poco:
# durante este tiempo no se suena por cada uno que «aparece».
JOIN_GRACE = 2.0

CATEGORIES = {  # sonido -> ajuste que lo controla
    "ring": "calls", "ringback": "calls", "connected": "calls", "hangup": "calls",
    "message": "messages", "poke": "messages",
    "join": "room", "leave": "room", "room_in": "room", "room_out": "room",
    "mute": "room", "unmute": "room", "error": "calls",
}


class SoundsBridge(QObject):
    settingsChanged = Signal()
    mutedChanged = Signal()

    def __init__(self, node: Node, parent=None) -> None:
        super().__init__(parent)
        self._node = node
        db = node.db
        self.player = S.SoundPlayer()
        self._enabled = db.get("sounds.enabled", "1") == "1"
        self._cats = {c: db.get(f"sounds.{c}", "1") == "1" for c in ("calls", "messages", "room")}
        try:
            self.player.volume = min(1.0, max(0.0, float(db.get("sounds.volume", "0.8") or 0.8)))
        except ValueError:
            pass
        try:
            self._muted: set[str] = set(json.loads(db.get("muted_peers", "[]") or "[]"))
        except ValueError:
            self._muted = set()
        self._muted_rev = 0
        node.pokes.is_muted = self.is_muted

        # Llamadas
        self._loop: S._Handle | None = None
        self._call_state: tuple[str, str, bool] | None = None  # (id, estado, saliente)
        node.voice.on_call.append(self._call_changed)

        # Sala: quién entra y sale
        self._room: str | None = node.rooms.my_room
        self._members: set[str] = set()
        self._grace_until = 0.0
        self._room_timer = QTimer(self, singleShot=True, interval=120)  # agrupa ráfagas
        self._room_timer.timeout.connect(self._check_room)
        node.rooms.on_changed.append(self._room_timer.start)

    # --------------------------------------------------------- reproducción
    def _allowed(self, name: str) -> bool:
        if not self._enabled or not self._cats.get(CATEGORIES.get(name, ""), True):
            return False
        return name == "ring" or not self._node.voice.deafened

    def _play(self, name: str) -> None:
        if self._allowed(name):
            self.player.device = self._node.voice.settings.output_device
            key = {"room_in": "connected", "room_out": "hangup"}.get(name, name)
            self.player.play(S.SOUNDS[key]())

    @Slot(str)
    def play(self, name: str) -> None:
        if name in S.SOUNDS or name in ("room_in", "room_out"):
            self._play(name)

    @Slot(str)
    def message(self, peer_id: str) -> None:
        """Mensaje nuevo de un colega (o de la sala, con su id)."""
        if not self.is_muted(peer_id):
            self._play("message")

    @Slot(str)
    def poke(self, peer_id: str) -> None:
        if not self.is_muted(peer_id):
            self._play("poke")

    @Slot()
    def preview(self) -> None:
        """Botón «Probar» de Ajustes (suena aunque una categoría esté apagada)."""
        self.player.device = self._node.voice.settings.output_device
        self.player.play(S.message_sound())

    def self_toggle(self, muted: bool) -> None:
        self._play("mute" if muted else "unmute")

    # -------------------------------------------------------------- llamadas
    def _stop_loop(self) -> None:
        if self._loop:
            self._loop.stop()
            self._loop = None

    def _call_changed(self, call: Call | None) -> None:
        new = (call.cid, call.state, call.outgoing) if call else None
        old, self._call_state = self._call_state, new
        if new == old:
            return
        self._stop_loop()
        if call and call.state == "ringing":
            if call.outgoing:
                if self._allowed("ringback"):
                    self.player.device = self._node.voice.settings.output_device
                    self._loop = self.player.loop(S.ringback_sound())
            elif not self.is_muted(call.peer_id) and self._allowed("ring"):
                self.player.device = self._node.voice.settings.output_device
                self._loop = self.player.loop(S.ring_sound())
        elif call and call.state == "active":
            self._play("connected")
        elif call is None and old is not None and old[1] == "active":
            self._play("hangup")

    # ------------------------------------------------------------------ sala
    def _check_room(self) -> None:
        r = self._node.rooms
        me = self._node.identity.peer_id
        room = r.my_room
        members = set(r.members(room)) - {me} if room else set()
        if room != self._room:
            if room and not self._room:
                self._play("room_in")
            elif not room and self._room:
                self._play("room_out")
            else:  # cambio de sala
                self._play("room_in")
            self._room, self._members = room, members
            self._grace_until = time.monotonic() + JOIN_GRACE
            return
        joined, left = members - self._members, self._members - members
        self._members = members
        if time.monotonic() < self._grace_until:
            return
        if joined:
            self._play("join")
        elif left:
            self._play("leave")

    # ------------------------------------------------------------- silenciar
    def is_muted(self, peer_id: str) -> bool:
        return peer_id in self._muted

    @Slot(str, result=bool)
    def isMuted(self, peer_id: str) -> bool:
        return peer_id in self._muted

    @Slot(str, bool)
    def setMuted(self, peer_id: str, muted: bool) -> None:
        (self._muted.add if muted else self._muted.discard)(peer_id)
        self._node.db.set("muted_peers", json.dumps(sorted(self._muted)))
        self._muted_rev += 1
        # Si está sonando su llamada, cortar el tono ya
        c = self._node.voice.call
        if muted and c and c.peer_id == peer_id and c.state == "ringing" and not c.outgoing:
            self._stop_loop()
        self.mutedChanged.emit()

    @Property(int, notify=mutedChanged)
    def mutedRevision(self) -> int:
        """Para que QML reevalúe isMuted() en sus bindings."""
        return self._muted_rev

    # --------------------------------------------------------------- ajustes
    @Property(bool, notify=settingsChanged)
    def enabled(self) -> bool:
        return self._enabled

    @Slot(bool)
    def setEnabled(self, on: bool) -> None:
        self._enabled = on
        self._node.db.set("sounds.enabled", "1" if on else "0")
        if not on:
            self._stop_loop()
        self.settingsChanged.emit()

    @Property(float, notify=settingsChanged)
    def volume(self) -> float:
        return self.player.volume

    @Slot(float)
    def setVolume(self, v: float) -> None:
        self.player.volume = min(1.0, max(0.0, v))
        self._node.db.set("sounds.volume", f"{self.player.volume:.2f}")
        self.settingsChanged.emit()

    @Slot(str, result=bool)
    def category(self, name: str) -> bool:
        return self._cats.get(name, True)

    @Slot(str, bool)
    def setCategory(self, name: str, on: bool) -> None:
        if name in self._cats:
            self._cats[name] = on
            self._node.db.set(f"sounds.{name}", "1" if on else "0")
            if name == "calls" and not on:
                self._stop_loop()
            self.settingsChanged.emit()

    def close(self) -> None:
        self._stop_loop()

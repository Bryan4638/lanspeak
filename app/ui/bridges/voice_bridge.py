"""Puente QML para las llamadas de voz (expuesto como `voice`)."""

from __future__ import annotations

import asyncio
import time

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

import subprocess
import sys

from app.core.audio import devices
from app.core.audio import processing
from app.core.node import Node
from app.core.voice import Call
from app.ui.bridges.peers_model import PeersModel, avatar_color

END_REASONS = {
    "hangup": "Llamada finalizada",
    "ended_by_peer": "{name} colgó",
    "rejected": "{name} rechazó la llamada",
    "busy": "{name} está en otra llamada",
    "no_answer": "{name} no contestó",
    "cancelled": "{name} canceló la llamada",
    "missed": "Llamada perdida de {name}",
    "peer_lost": "Se perdió la conexión con {name}",
    "error": "Error en la llamada",
}


LEVEL_INTERVAL = 0.08  # s entre avisos de nivel a la interfaz


def _db_to_unit(db: float) -> float:
    """-60 dB..0 dB -> 0..1 para los medidores."""
    return max(0.0, min(1.0, (db + 60.0) / 60.0))


class VoiceBridge(QObject):
    callChanged = Signal()
    durationChanged = Signal()
    levelChanged = Signal()
    transmittingChanged = Signal()
    meterVisibleChanged = Signal()
    settingsChanged = Signal()
    devicesChanged = Signal()
    remoteSpeakingChanged = Signal()
    hotkeysChanged = Signal()
    incomingCall = Signal(str)  # nombre de quien llama
    callEnded = Signal(str)  # texto para mostrar
    error = Signal(str)

    def __init__(self, node: Node, peers_model: PeersModel, parent=None) -> None:
        super().__init__(parent)
        self._node = node
        self._v = node.voice
        self._peers = peers_model
        self._tasks: set[asyncio.Task] = set()
        self._level = 0.0
        self._tx = False
        self._meter_visible = False
        self._level_at = 0.0
        self._remote_speaking = False
        self._inputs: list[dict] = []
        self._outputs: list[dict] = []

        self._timer = QTimer(self, interval=1000)
        self._timer.timeout.connect(self.durationChanged)

        self._v.on_call.append(self._call_changed)
        self._v.on_level.append(self._level_changed)
        self._v.on_remote_speaking.append(self._speaking_changed)
        self._v.on_error.append(self.error.emit)
        self._v.on_ended.append(self._ended)
        h = node.hotkeys
        h.on_changed.append(self.hotkeysChanged.emit)
        h.on_ptt.append(self.setPtt)
        self.on_self_toggle: list = []  # (silenciado) -> sonido de micro on/off
        h.on_action.append(lambda a: self.toggleMute() if a == "mute" else self.toggleDeafen())
        self.refreshDevices()

    def _run(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def _name(self, peer_id: str) -> str:
        p = self._peers.get(peer_id)
        return p.name if p else "Tu colega"

    # --------------------------------------------------------- eventos
    def _call_changed(self, call: Call | None) -> None:
        if call and call.state == "active":
            self._timer.start()
        else:
            self._timer.stop()
        if call and not call.outgoing and call.state == "ringing":
            self.incomingCall.emit(self._name(call.peer_id))
        if not call and self._remote_speaking:
            self._remote_speaking = False
            self.remoteSpeakingChanged.emit()
        self.callChanged.emit()
        self.durationChanged.emit()

    def _level_changed(self, db: float, tx: bool) -> None:
        """Llega 50 veces por segundo. «Transmitiendo» se avisa al momento, pero solo
        cuando cambia; el nivel, solo si el medidor está a la vista y sin pasar de
        unas 12 veces por segundo (cada aviso hace recalcular lo que dependa de él)."""
        if tx != self._tx:
            self._tx = tx
            self.transmittingChanged.emit()
        if not self._meter_visible:
            return
        now = time.monotonic()
        if now - self._level_at < LEVEL_INTERVAL:
            return
        lvl = _db_to_unit(db)
        if abs(lvl - self._level) > 0.015:
            self._level, self._level_at = lvl, now
            self.levelChanged.emit()

    def _speaking_changed(self, peer_id: str, v: bool) -> None:
        self._remote_speaking = v
        self.remoteSpeakingChanged.emit()

    def _ended(self, peer_id: str, reason: str) -> None:
        text = END_REASONS.get(reason)
        if text:
            self.callEnded.emit(text.format(name=self._name(peer_id)))

    # ------------------------------------------------------ propiedades
    @Property(bool, constant=True)
    def available(self) -> bool:
        return devices.available()[0]

    @Property(str, constant=True)
    def unavailableReason(self) -> str:
        return devices.available()[1]

    @Property(str, notify=callChanged)
    def callState(self) -> str:
        c = self._v.call
        if not c:
            return ""
        if c.state == "active":
            return "active"
        return "outgoing" if c.outgoing else "incoming"

    @Property(str, notify=callChanged)
    def callPeerId(self) -> str:
        return self._v.call.peer_id if self._v.call else ""

    @Property(str, notify=callChanged)
    def callPeerName(self) -> str:
        return self._name(self._v.call.peer_id) if self._v.call else ""

    @Property(str, notify=callChanged)
    def callPeerColor(self) -> str:
        return avatar_color(self._v.call.peer_id) if self._v.call else "#7C5CFF"

    @Property(str, notify=durationChanged)
    def callDuration(self) -> str:
        c = self._v.call
        if not c or c.state != "active":
            return "00:00"
        s = int(time.time() - c.started_at)
        return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"

    @Property(bool, notify=callChanged)
    def muted(self) -> bool:
        return self._v.muted

    @Property(bool, notify=callChanged)
    def deafened(self) -> bool:
        return self._v.deafened

    @Property(bool, notify=callChanged)
    def peerMuted(self) -> bool:
        return bool(self._v.call and self._v.call.peer_muted)

    @Property(bool, notify=callChanged)
    def peerDeafened(self) -> bool:
        return bool(self._v.call and self._v.call.peer_deafened)

    @Property(float, notify=levelChanged)
    def micLevel(self) -> float:
        return self._level

    @Property(bool, notify=transmittingChanged)
    def transmitting(self) -> bool:
        return self._tx

    def _get_meter_visible(self) -> bool:
        return self._meter_visible

    def _set_meter_visible(self, v: bool) -> None:
        if v != self._meter_visible:
            self._meter_visible = v
            if not v and self._level:
                self._level = 0.0
                self.levelChanged.emit()
            self.meterVisibleChanged.emit()

    # Lo pone la interfaz mientras muestra el medidor de nivel (ajustes de voz)
    meterVisible = Property(bool, _get_meter_visible, _set_meter_visible, notify=meterVisibleChanged)

    @Property(bool, notify=remoteSpeakingChanged)
    def remoteSpeaking(self) -> bool:
        return self._remote_speaking

    @Property(str, notify=settingsChanged)
    def mode(self) -> str:
        return self._v.settings.mode

    @Property(float, notify=settingsChanged)
    def vadThreshold(self) -> float:
        """Umbral en escala 0..1 (igual que micLevel)."""
        return _db_to_unit(self._v.settings.vad_threshold_db)

    @Property(int, notify=callChanged)
    def peerVolume(self) -> int:
        c = self._v.call
        return int(round(self._v.peer_volume.get(c.peer_id, 1.0) * 100)) if c else 100

    @Property(list, notify=devicesChanged)
    def inputDevices(self) -> list:
        return ["Predeterminado del sistema"] + [d["name"] for d in self._inputs]

    @Property(list, notify=devicesChanged)
    def outputDevices(self) -> list:
        return ["Predeterminado del sistema"] + [d["name"] for d in self._outputs]

    def _pos(self, devs: list[dict], index: int | None) -> int:
        for i, d in enumerate(devs):
            if d["index"] == index:
                return i + 1
        return 0

    @Property(int, notify=settingsChanged)
    def inputIndex(self) -> int:
        return self._pos(self._inputs, self._v.settings.input_device)

    @Property(int, notify=settingsChanged)
    def outputIndex(self) -> int:
        return self._pos(self._outputs, self._v.settings.output_device)

    # ------------------------------------------------- procesado de audio
    @Property(bool, constant=True)
    def processingAvailable(self) -> bool:
        return processing.available()[0]

    @Property(bool, notify=settingsChanged)
    def noiseSuppression(self) -> bool:
        return self._v.settings.noise_suppression

    @Property(bool, notify=settingsChanged)
    def echoCancellation(self) -> bool:
        return self._v.settings.echo_cancellation

    @Property(bool, notify=settingsChanged)
    def autoGain(self) -> bool:
        return self._v.settings.auto_gain

    def _processing(self, **kw) -> None:
        self._v.set_processing(**kw)
        self._node.save_voice_settings()
        self.settingsChanged.emit()

    @Slot(bool)
    def setNoiseSuppression(self, on: bool) -> None:
        self._processing(noise=on)

    @Slot(bool)
    def setEchoCancellation(self, on: bool) -> None:
        self._processing(echo=on)

    @Slot(bool)
    def setAutoGain(self, on: bool) -> None:
        self._processing(agc=on)

    # ---------------------------------------------------- atajos globales
    @Property(bool, notify=hotkeysChanged)
    def hotkeysEnabled(self) -> bool:
        return self._node.hotkeys.enabled

    @Property(str, notify=hotkeysChanged)
    def hotkeysStatus(self) -> str:
        return self._node.hotkeys.status

    @Property(str, notify=hotkeysChanged)
    def capturingKey(self) -> str:
        return self._node.hotkeys.capturing or ""

    @Property(str, notify=hotkeysChanged)
    def pttKey(self) -> str:
        return self._node.hotkeys.label("ptt")

    @Property(str, notify=hotkeysChanged)
    def muteKey(self) -> str:
        return self._node.hotkeys.label("mute")

    @Property(str, notify=hotkeysChanged)
    def deafenKey(self) -> str:
        return self._node.hotkeys.label("deafen")

    @Property(bool, notify=hotkeysChanged)
    def globalPtt(self) -> bool:
        """Hay tecla global de PTT funcionando (la de Ctrl en la ventana se desactiva)."""
        h = self._node.hotkeys
        return h.enabled and bool(h.bindings.get("ptt")) and not h.status

    @Slot(bool)
    def setHotkeysEnabled(self, on: bool) -> None:
        self._node.set_hotkeys_enabled(on)

    @Slot(str)
    def captureKey(self, action: str) -> None:
        self._node.hotkeys.capture(action or None)

    @Slot(str)
    def clearKey(self, action: str) -> None:
        self._node.hotkeys.bind(action, None)

    @Slot()
    def openPermissionSettings(self) -> None:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent"])

    # ---------------------------------------------------------- acciones
    @Slot(str)
    def call(self, peer_id: str) -> None:
        if not self.available:
            self.error.emit("Audio no disponible: " + self.unavailableReason)
            return
        self._run(self._v.start_call(peer_id))

    @Slot()
    def accept(self) -> None:
        self._run(self._v.accept())

    @Slot()
    def reject(self) -> None:
        self._run(self._v.reject())

    @Slot()
    def hangup(self) -> None:
        self._run(self._v.hangup())

    async def _sync_room_flags(self) -> None:
        await self._node.rooms.set_voice_flags(self._v.muted, self._v.deafened)

    @Slot()
    def toggleMute(self) -> None:
        async def go():
            await self._v.set_muted(not self._v.muted)
            await self._sync_room_flags()
            for cb in self.on_self_toggle:
                cb(self._v.muted)
        self._run(go())

    @Slot()
    def toggleDeafen(self) -> None:
        async def go():
            await self._v.set_deafened(not self._v.deafened)
            await self._sync_room_flags()
            for cb in self.on_self_toggle:
                cb(self._v.deafened)
        self._run(go())

    @Slot(bool)
    def setPtt(self, pressed: bool) -> None:
        if self._v.ptt_pressed != pressed:
            self._v.set_ptt(pressed)

    @Slot(str)
    def setMode(self, mode: str) -> None:
        self._v.set_mode(mode)
        self._node.save_voice_settings()
        self.settingsChanged.emit()

    @Slot(float)
    def setVadThreshold(self, unit: float) -> None:
        self._v.set_vad_threshold(unit * 60.0 - 60.0)
        self._node.save_voice_settings()
        self.settingsChanged.emit()

    @Slot(int)
    def setPeerVolume(self, percent: int) -> None:
        if self._v.call:
            self._v.set_peer_volume(self._v.call.peer_id, percent / 100.0)
            self.callChanged.emit()

    @Slot(int)
    def setInputIndex(self, pos: int) -> None:
        self._v.settings.input_device = self._inputs[pos - 1]["index"] if 0 < pos <= len(self._inputs) else None
        self._node.save_voice_settings()
        self.settingsChanged.emit()
        if self._v._test_audio:  # reabrir la prueba con el nuevo micro
            self._v.stop_mic_test()
            self._v.start_mic_test()

    @Slot(int)
    def setOutputIndex(self, pos: int) -> None:
        self._v.settings.output_device = self._outputs[pos - 1]["index"] if 0 < pos <= len(self._outputs) else None
        self._node.save_voice_settings()
        self.settingsChanged.emit()

    @Slot()
    def refreshDevices(self) -> None:
        self._inputs, self._outputs = devices.list_devices()
        self.devicesChanged.emit()
        self.settingsChanged.emit()

    @Slot()
    def startMicTest(self) -> None:
        if self.available and not self._v.call:
            self._v.start_mic_test()

    @Slot()
    def stopMicTest(self) -> None:
        self._v.stop_mic_test()
        self._level, self._tx = 0.0, False
        self.levelChanged.emit()
        self.transmittingChanged.emit()

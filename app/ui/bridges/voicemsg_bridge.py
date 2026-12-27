"""Puente QML de los mensajes de voz: grabar en la barra de escritura y reproducir en las burbujas."""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Property, QObject, QTimer, QUrl, Signal, Slot

from app.core.audio import voicemsg as vm
from app.core.node import Node

log = logging.getLogger(__name__)

SPEEDS = [1.0, 1.5, 2.0]
NO_INFO = {"duration": 0.0, "wave": []}
# Leer la duración y la onda de un mensaje de voz lo decodifica entero: en un hilo aparte
# (uno solo, para no acaparar el procesador al abrir un chat con muchos).
_info_pool = ThreadPoolExecutor(1, thread_name_prefix="lanspeak-voiceinfo")


class VoiceMsgBridge(QObject):
    recordingChanged = Signal()
    tick = Signal()                 # elapsed/level/position (10 veces por segundo)
    playbackChanged = Signal()
    recorded = Signal(str)          # url del .ogg listo para enviar
    error = Signal(str)
    infoReady = Signal(str)         # url: ya se conoce su duración y su onda (volver a pedir info)

    def __init__(self, node: Node, parent=None) -> None:
        super().__init__(parent)
        self._node = node
        self._rec: vm.Recorder | None = None
        self._player = vm.Player()
        self._player.on_finished = lambda: QTimer.singleShot(0, self._finished)
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._on_tick)
        self._tasks: set[asyncio.Task] = set()
        self._infos: dict[str, dict] = {}       # ruta -> {duration, wave} ya calculado
        self._info_pending: set[str] = set()

    def _dir(self) -> Path:
        return self._node.settings.data_dir / "voz"

    @staticmethod
    def _path(url: str) -> str:
        u = QUrl(url)
        return u.toLocalFile() if u.isLocalFile() else url

    def _on_tick(self) -> None:
        self.tick.emit()
        if not self._rec and not self._player.playing:
            self._timer.stop()

    # ---------------------------------------------------------------- grabar
    @Property(bool, notify=recordingChanged)
    def recording(self) -> bool:
        return self._rec is not None

    @Property(float, notify=tick)
    def elapsed(self) -> float:
        return self._rec.elapsed if self._rec else 0.0

    @Property(float, notify=tick)
    def level(self) -> float:
        return self._rec.level if self._rec else 0.0

    @Property(int, constant=True)
    def maxSeconds(self) -> int:
        return vm.MAX_SECONDS

    @Slot(result=bool)
    def startRecording(self) -> bool:
        if self._rec:
            return True
        self.pause()
        s = self._node.voice.settings
        proc = None
        if s.noise_suppression:
            try:
                from app.core.audio.processing import AudioProcessor
                proc = AudioProcessor(noise=True, echo=False, agc=False)
            except Exception:
                proc = None
        rec = vm.Recorder(s.input_device, proc)
        rec.on_limit = lambda: QTimer.singleShot(0, lambda: self.finishRecording(True))
        try:
            rec.start()
        except Exception as e:
            log.warning("No se pudo grabar: %s", e)
            self.error.emit("No se pudo usar el micrófono. Revisa el permiso y el dispositivo en Ajustes.")
            return False
        self._rec = rec
        self._timer.start()
        self.recordingChanged.emit()
        return True

    @Slot(bool)
    def finishRecording(self, send: bool) -> None:
        rec, self._rec = self._rec, None
        if not rec:
            return
        pcm = rec.stop()
        self.recordingChanged.emit()
        self.tick.emit()
        if not send:
            return
        if len(pcm) < vm.MIN_SECONDS * 48_000:
            self.error.emit("Mantén pulsado el micrófono para grabar (mensaje demasiado corto)")
            return
        if float((abs(pcm.astype("float32"))).max()) < 30:
            self.error.emit("El micrófono no captó nada. Revisa el permiso de micrófono.")
            return
        path = self._dir() / f"Mensaje de voz {datetime.now():%Y-%m-%d %H.%M.%S}.ogg"

        async def encode() -> None:
            try:
                await asyncio.get_running_loop().run_in_executor(None, vm.encode_ogg, pcm, path)
                self.recorded.emit(QUrl.fromLocalFile(str(path)).toString())
            except Exception as e:
                log.exception("No se pudo codificar el mensaje de voz")
                self.error.emit(f"No se pudo guardar el mensaje de voz: {e}")
        t = asyncio.ensure_future(encode())
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------ reproducir
    @Slot(str, result="QVariantMap")
    def info(self, url: str) -> dict:
        """Duración y onda de un mensaje de voz. No bloquea la interfaz: si aún no se
        conocen devuelve vacío, las calcula en segundo plano y avisa con infoReady(url)."""
        p = self._path(url)
        if not p:
            return NO_INFO
        known = self._infos.get(p)
        if known is not None:
            return known
        if p not in self._info_pending:
            self._info_pending.add(p)
            t = asyncio.ensure_future(self._load_info(url, p))
            self._tasks.add(t)
            t.add_done_callback(self._tasks.discard)
        return NO_INFO

    async def _load_info(self, url: str, p: str) -> None:
        try:
            got = await asyncio.get_running_loop().run_in_executor(_info_pool, self._read_info, p)
        except Exception:
            log.exception("Mensaje de voz: no se pudo leer %s", p)
            got = None
        self._info_pending.discard(p)
        if got is None:
            return  # el archivo aún no existe: se volverá a pedir
        self._infos[p] = got
        if got["duration"] > 0:
            self.infoReady.emit(url)

    @staticmethod
    def _read_info(p: str) -> dict | None:
        return vm.info(p) if Path(p).exists() else None

    @Property(str, notify=playbackChanged)
    def current(self) -> str:
        return QUrl.fromLocalFile(self._player.current).toString() if self._player.current else ""

    @Property(bool, notify=playbackChanged)
    def playing(self) -> bool:
        return self._player.playing

    @Property(float, notify=playbackChanged)
    def speed(self) -> float:
        return self._player.speed

    @Property(float, notify=tick)
    def position(self) -> float:
        return self._player.position

    @Slot(str)
    def toggle(self, url: str) -> None:
        p = self._path(url)
        if self._player.playing and self._player.current == p:
            self.pause()
            return
        self._play(p, None)

    def _play(self, p: str, start: float | None, speed: float | None = None) -> None:
        if self._rec:
            return
        s = self._node.voice.settings
        self._player.device = s.output_device
        try:
            self._player.play(p, speed or self._player.speed, start)
        except Exception as e:
            log.warning("No se pudo reproducir %s: %s", p, e)
            self.error.emit("No se pudo reproducir el mensaje de voz")
            return
        self._timer.start()
        self.playbackChanged.emit()

    @Slot()
    def pause(self) -> None:
        if self._player.playing:
            self._player.pause()
            self.playbackChanged.emit()
            self.tick.emit()

    @Slot(str, float)
    def seek(self, url: str, frac: float) -> None:
        p = self._path(url)
        dur = (self._infos.get(p) or vm.info(p))["duration"]
        self._play(p, max(0.0, min(1.0, frac)) * dur)

    @Slot()
    def cycleSpeed(self) -> None:
        i = (SPEEDS.index(self._player.speed) + 1) % len(SPEEDS) if self._player.speed in SPEEDS else 0
        speed = SPEEDS[i]
        if self._player.playing:
            self._play(self._player.current, self._player.position, speed)
        else:
            self._player.speed = speed
        self.playbackChanged.emit()

    def _finished(self) -> None:
        self.playbackChanged.emit()
        self.tick.emit()

    def close(self) -> None:
        if self._rec:
            self._rec.stop()
            self._rec = None
        self._player.close()

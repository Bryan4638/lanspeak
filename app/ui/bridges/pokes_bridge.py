"""Puente QML ↔ toques: enviar uno y mostrar los que llegan (ventana centrada + sonido)."""

from __future__ import annotations

import asyncio
import time

from PySide6.QtCore import QObject, Signal, Slot

from app.core.audio.sounds import play, poke_sound
from app.core.node import Node
from app.ui.bridges.peers_model import avatar_color


class PokesBridge(QObject):
    received = Signal(str, str, str, str, str)  # peerId, nombre, color, texto, hora
    result = Signal(bool, str)                  # ok, mensaje para el toast

    def __init__(self, node: Node) -> None:
        super().__init__()
        self._node = node
        self._tasks: set[asyncio.Task] = set()
        node.pokes.on_poke.append(self._on_poke)

    def _on_poke(self, peer_id: str, name: str, text: str) -> None:
        if not self._node.voice.deafened:  # ensordecido = sin sonidos
            play(poke_sound(), self._node.voice.settings.output_device)
        self.received.emit(peer_id, name, avatar_color(peer_id), text, time.strftime("%H:%M"))

    @Slot(str, str)
    def send(self, peer_id: str, text: str) -> None:
        p = self._node.peers.peers.get(peer_id)
        name = p.name if p else "el colega"

        async def go() -> None:
            r = await self._node.pokes.send(peer_id, text)
            msgs = {
                "ok": f"Toque enviado a {name}",
                "offline": f"{name} no está conectado",
                "ignored": f"Espera unos segundos antes de volver a dar un toque a {name}",
                "timeout": f"{name} no respondió al toque",
            }
            self.result.emit(r == "ok", msgs[r])

        t = asyncio.ensure_future(go())
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

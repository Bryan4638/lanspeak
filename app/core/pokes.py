"""Toques: un mensaje corto que al colega le salta en medio de la pantalla con sonido.

Van por el canal de control cifrado, como el chat. El receptor confirma con un
acuse para que quien lo envía sepa si llegó. Para que nadie pueda inundar la
pantalla de otro, se ignoran los toques de un mismo colega que llegan más
seguidos que MIN_INTERVAL.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable

from app.core.peers import PeerManager

if False:  # solo para el tipado
    from app.core.chat import ChatService

log = logging.getLogger(__name__)

POKE = "poke"          # {t, id, text}
POKE_ACK = "poke_ack"  # {t, id, shown}
MAX_TEXT = 200
MIN_INTERVAL = 3.0     # segundos entre toques del mismo colega
ACK_TIMEOUT = 4.0


class PokeService:
    def __init__(self, peers: PeerManager, chat: ChatService | None = None) -> None:
        self.peers = peers
        self.chat = chat  # si está, los toques quedan en el historial del chat
        # Filtro opcional: (peer_id) -> True si ese colega está silenciado. El toque
        # se acepta y queda en el chat, pero no salta en pantalla ni suena.
        self.is_muted: Callable[[str], bool] = lambda pid: False
        self.on_poke: list[Callable[[str, str, str], None]] = []  # (peer_id, nombre, texto)
        self._last_rx: dict[str, float] = {}
        self._waiting: dict[str, asyncio.Future] = {}
        peers.on_message(POKE, self._rx_poke)
        peers.on_message(POKE_ACK, self._rx_ack)

    async def send(self, peer_id: str, text: str) -> str:
        """Envía un toque. Devuelve "ok", "offline", "ignored" (demasiado seguido) o "timeout"."""
        text = " ".join(text.split())[:MAX_TEXT]
        pid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        self._waiting[pid] = fut
        try:
            if not await self.peers.send(peer_id, {"t": POKE, "id": pid, "text": text}):
                return "offline"
            shown = await asyncio.wait_for(fut, ACK_TIMEOUT)
            if shown and self.chat:
                self.chat.add_poke_message(peer_id, pid, text, outgoing=True)
            return "ok" if shown else "ignored"
        except asyncio.TimeoutError:
            return "timeout"
        finally:
            self._waiting.pop(pid, None)

    def _rx_poke(self, peer_id: str, m: dict) -> None:
        pid = m.get("id")
        text = m.get("text")
        if not isinstance(pid, str) or not isinstance(text, str):
            return
        now = time.monotonic()
        shown = now - self._last_rx.get(peer_id, -1e9) >= MIN_INTERVAL
        if shown and len(pid) <= 64:
            self._last_rx[peer_id] = now
            text = " ".join(text.split())[:MAX_TEXT]
            if self.chat:
                self.chat.add_poke_message(peer_id, pid, text, outgoing=False)
            if not self.is_muted(peer_id):
                p = self.peers.peers.get(peer_id)
                name = p.name if p else peer_id[:8]
                for cb in list(self.on_poke):
                    try:
                        cb(peer_id, name, text)
                    except Exception:
                        log.exception("Error mostrando toque")
        self.peers.spawn(self.peers.send(peer_id, {"t": POKE_ACK, "id": pid, "shown": shown}))

    def _rx_ack(self, peer_id: str, m: dict) -> None:
        fut = self._waiting.get(m.get("id"))
        if fut and not fut.done():
            fut.set_result(bool(m.get("shown")))

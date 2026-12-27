"""Chat privado 1:1.

* Los mensajes viajan por la conexión cifrada del peer (session.py).
* Estados de un mensaje saliente: pending (sin conexión) → sent → delivered
  (el otro lo guardó) → read (el otro abrió la conversación).
* Si el colega está desconectado, el mensaje queda "pending" y se envía solo
  en cuanto vuelva a conectarse.
* Los mensajes tienen ID único: si llegan duplicados (reintentos) se ignoran.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from app.core import protocol
from app.core.peers import PeerManager, PeerState
from app.storage.db import Database

log = logging.getLogger(__name__)

MAX_TEXT = 4000
TYPING_THROTTLE = 2.5  # segundos entre avisos de "escribiendo"
REPLY_EXCERPT = 140   # caracteres del mensaje citado que viajan con la respuesta
MAX_EMOJI = 16        # longitud máxima (caracteres) de una reacción


# ---- Respuestas y reacciones (compartido con el chat de salas)
def make_reply(mid: str, by: str, text: str, fid: str | None = None) -> dict:
    """Cita de un mensaje: id, autor (peer_id) y un extracto del texto."""
    excerpt = " ".join(text.split())
    if len(excerpt) > REPLY_EXCERPT:
        excerpt = excerpt[: REPLY_EXCERPT - 1] + "…"
    return {"mid": mid, "by": by, "text": excerpt, "file": bool(fid)}


def parse_reply(obj) -> dict | None:
    """Valida una cita recibida por la red o leída de la base de datos."""
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except ValueError:
            return None
    if not isinstance(obj, dict):
        return None
    mid, by, text = obj.get("mid"), obj.get("by"), obj.get("text")
    if not (isinstance(mid, str) and 0 < len(mid) <= 64 and isinstance(by, str) and len(by) <= 128
            and isinstance(text, str)):
        return None
    return {"mid": mid, "by": by, "text": text[: REPLY_EXCERPT + 1], "file": bool(obj.get("file"))}


def valid_emoji(e) -> bool:
    return isinstance(e, str) and 0 < len(e) <= MAX_EMOJI and not any(c.isspace() for c in e) and not e.isascii()


@dataclass
class ChatMessage:
    mid: str
    peer_id: str
    outgoing: bool
    text: str
    ts: float
    status: str
    fid: str | None = None  # mensaje que representa un archivo
    kind: str = ""          # "" normal · "poke" = enviado con un toque
    reply: dict | None = None  # cita del mensaje al que responde

    @classmethod
    def from_row(cls, row: tuple) -> ChatMessage:
        mid, peer_id, outgoing, text, ts, status, *rest = row
        return cls(mid, peer_id, bool(outgoing), text, ts, status,
                   rest[0] if rest else None, (rest[1] if len(rest) > 1 else "") or "",
                   parse_reply(rest[2]) if len(rest) > 2 and rest[2] else None)


class ChatService:
    def __init__(self, peers: PeerManager, db: Database) -> None:
        self.peers = peers
        self.db = db
        self._last_typing_sent: dict[str, float] = {}
        self._was_connected: set[str] = set()

        self.on_message: list[Callable[[ChatMessage], None]] = []
        self.on_status: list[Callable[[str, str, str], None]] = []  # (peer_id, mid, status)
        self.on_typing: list[Callable[[str], None]] = []
        self.on_reaction: list[Callable[[str, str], None]] = []  # (peer_id, mid)
        self.on_cleared: list[Callable[[str], None]] = []  # (peer_id) se vació la conversación
        self.send_read_receipts = True  # privacidad: avisar al otro de que lo he leído

        peers.on_message(protocol.CHAT, self._rx_chat)
        peers.on_message(protocol.CHAT_ACK, self._rx_ack)
        peers.on_message(protocol.CHAT_READ, self._rx_read)
        peers.on_message(protocol.TYPING, self._rx_typing)
        peers.on_message(protocol.REACT, self._rx_react)
        peers.on_update(self._peer_updated)

    # ------------------------------------------------------------------ API
    def history(self, peer_id: str, limit: int = 200) -> list[ChatMessage]:
        return [ChatMessage.from_row(r) for r in self.db.messages(peer_id, limit)]

    def unread_counts(self) -> dict[str, int]:
        return self.db.unread_counts()

    def clear(self, peer_id: str) -> tuple[int, list[str]]:
        """Vacía mi copia de la conversación con ese colega: él conserva la suya y no se le
        avisa. Los mensajes que aún no le habían llegado ya no se enviarán. Devuelve
        (mensajes borrados, fids de los archivos que había), para que se olviden también."""
        n, fids = self.db.clear_chat(peer_id)
        for cb in self.on_cleared:
            cb(peer_id)
        return n, fids

    def _reply_for(self, peer_id: str, mid: str | None) -> dict | None:
        row = self.db.message(mid) if mid else None
        if not row or row[1] != peer_id:
            return None
        quoted = ChatMessage.from_row(row)
        by = self.peers.identity.peer_id if quoted.outgoing else peer_id
        return make_reply(quoted.mid, by, quoted.text, quoted.fid)

    async def send_text(self, peer_id: str, text: str, reply_to: str | None = None) -> ChatMessage | None:
        text = text.strip()
        if not text:
            return None
        text = text[:MAX_TEXT]
        reply = self._reply_for(peer_id, reply_to)
        msg = ChatMessage(uuid.uuid4().hex, peer_id, True, text, time.time(), "pending", reply=reply)
        self.db.add_message(msg.mid, peer_id, True, text, msg.ts, "pending", reply=reply)
        self._emit_message(msg)
        await self._deliver(msg)
        return msg

    async def mark_read(self, peer_id: str) -> int:
        """Marca como leídos los mensajes recibidos de ese peer y avisa al emisor."""
        mids = self.db.unread_incoming(peer_id)
        if not mids:
            return 0
        for mid in mids:
            self.db.set_message_status(mid, "read")
        if self.send_read_receipts:
            await self.peers.send(peer_id, {"t": protocol.CHAT_READ, "mids": mids})
        return len(mids)

    async def react(self, peer_id: str, mid: str, emoji: str) -> bool:
        """Pone o quita (si ya estaba) mi reacción a un mensaje. Devuelve si quedó puesta."""
        row = self.db.message(mid)
        if not row or row[1] != peer_id or not valid_emoji(emoji):
            return False
        me = self.peers.identity.peer_id
        on = (emoji, me) not in self.db.reactions(mid)
        self.db.set_reaction(mid, me, emoji, on)
        self._emit_reaction(peer_id, mid)
        await self.peers.send(peer_id, {"t": protocol.REACT, "mid": mid, "emoji": emoji, "on": on})
        return on

    async def notify_typing(self, peer_id: str) -> None:
        now = time.monotonic()
        if now - self._last_typing_sent.get(peer_id, 0) < TYPING_THROTTLE:
            return
        self._last_typing_sent[peer_id] = now
        await self.peers.send(peer_id, {"t": protocol.TYPING})

    # -------------------------------------------------------------- envío
    async def _deliver(self, msg: ChatMessage) -> None:
        wire = {"t": protocol.CHAT, "mid": msg.mid, "ts": msg.ts, "text": msg.text}
        if msg.reply:
            wire["reply"] = msg.reply
        ok = await self.peers.send(msg.peer_id, wire)
        if ok and self.db.set_message_status(msg.mid, "sent"):
            msg.status = "sent"
            self._emit_status(msg.peer_id, msg.mid, "sent")

    def _peer_updated(self, p: PeerState) -> None:
        # Al (re)conectarse: enviar lo pendiente y confirmar lecturas que no llegaron.
        if p.connected and p.peer_id not in self._was_connected:
            self._was_connected.add(p.peer_id)
            self.peers.spawn(self._flush(p.peer_id))
        elif not p.connected:
            self._was_connected.discard(p.peer_id)

    async def _flush(self, peer_id: str) -> None:
        for row in self.db.pending_messages(peer_id):
            await self._deliver(ChatMessage.from_row(row))

    # ----------------------------------------------------------- recepción
    async def _rx_chat(self, peer_id: str, m: dict) -> None:
        mid, text = m.get("mid"), m.get("text")
        if not isinstance(mid, str) or not isinstance(text, str) or len(mid) > 64:
            return
        text = text[:MAX_TEXT]
        reply = parse_reply(m.get("reply"))
        # Se ordena por hora local de recepción: los relojes de cada PC pueden diferir.
        now = time.time()
        if self.db.add_message(mid, peer_id, False, text, now, "received", reply=reply):
            self._emit_message(ChatMessage(mid, peer_id, False, text, now, "received", reply=reply))
        # Confirmar siempre (aunque sea duplicado: el ack anterior pudo perderse)
        await self.peers.send(peer_id, {"t": protocol.CHAT_ACK, "mid": mid})

    def _rx_ack(self, peer_id: str, m: dict) -> None:
        mid = m.get("mid")
        if not isinstance(mid, str):
            return
        if self.db.set_message_status(mid, "delivered", peer_id):
            self._emit_status(peer_id, mid, "delivered")
        if self._is_mine_to(mid, peer_id):
            self.db.set_receipt(mid, peer_id, "delivered", time.time())

    def _rx_read(self, peer_id: str, m: dict) -> None:
        mids = m.get("mids")
        if not isinstance(mids, list):
            return
        for mid in mids[:1000]:
            if not isinstance(mid, str):
                continue
            if self.db.set_message_status(mid, "read", peer_id):
                self._emit_status(peer_id, mid, "read")
            if self._is_mine_to(mid, peer_id):
                self.db.set_receipt(mid, peer_id, "read", time.time())

    def _rx_react(self, peer_id: str, m: dict) -> None:
        mid, emoji = m.get("mid"), m.get("emoji")
        if not isinstance(mid, str) or not valid_emoji(emoji):
            return
        row = self.db.message(mid)
        if not row or row[1] != peer_id:  # solo mensajes de nuestra conversación
            return
        if self.db.set_reaction(mid, peer_id, emoji, bool(m.get("on"))):
            self._emit_reaction(peer_id, mid)

    def _emit_reaction(self, peer_id: str, mid: str) -> None:
        for cb in self.on_reaction:
            cb(peer_id, mid)

    def _rx_typing(self, peer_id: str, m: dict) -> None:
        for cb in self.on_typing:
            cb(peer_id)

    # -------------------------------------------------------------- eventos
    def add_file_message(self, peer_id: str, fid: str, name: str, outgoing: bool) -> ChatMessage:
        """Inserta en el historial un mensaje que representa un archivo."""
        status = "delivered" if outgoing else "read"
        msg = ChatMessage(fid, peer_id, outgoing, name, time.time(), status, fid)
        if self.db.add_message(fid, peer_id, outgoing, name, msg.ts, status, fid):
            self._emit_message(msg)
        return msg

    def add_poke_message(self, peer_id: str, mid: str, text: str, outgoing: bool) -> ChatMessage | None:
        """Deja constancia en el chat de un toque (enviado o recibido)."""
        status = "delivered" if outgoing else "received"
        msg = ChatMessage(mid, peer_id, outgoing, text, time.time(), status, None, "poke")
        if self.db.add_message(mid, peer_id, outgoing, text, msg.ts, status, None, "poke"):
            self._emit_message(msg)
            return msg
        return None

    def _emit_message(self, msg: ChatMessage) -> None:
        for cb in self.on_message:
            cb(msg)

    def _is_mine_to(self, mid: str, peer_id: str) -> bool:
        row = self.db.message(mid)
        return bool(row and row[1] == peer_id and row[2])

    def _emit_status(self, peer_id: str, mid: str, status: str) -> None:
        for cb in self.on_status:
            cb(peer_id, mid, status)

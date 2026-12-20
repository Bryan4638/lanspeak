"""Modelo Qt de los mensajes de la conversación abierta."""

from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import QAbstractListModel, QByteArray, QModelIndex, Qt, Slot

from app.core.chat import ChatMessage
from app.ui.bridges.files_bridge import FILE_ROLES, file_role

MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def day_label(ts: float) -> str:
    d = datetime.fromtimestamp(ts).date()
    delta = (date.today() - d).days
    if delta == 0:
        return "Hoy"
    if delta == 1:
        return "Ayer"
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}" if d.year != date.today().year else f"{d.day} {MONTHS[d.month - 1]}"


def last_seen_label(ts: float | None, now: float | None = None) -> str:
    """«últ. vez hace 5 min», «últ. vez ayer a las 18:20», «últ. vez el 3 dic»."""
    if not ts:
        return ""
    now = now or datetime.now().timestamp()
    secs = max(0, now - ts)
    if secs < 60:
        return "últ. vez hace un momento"
    if secs < 3600:
        return f"últ. vez hace {int(secs // 60)} min"
    when = datetime.fromtimestamp(ts)
    day = (datetime.fromtimestamp(now).date() - when.date()).days
    hhmm = when.strftime("%H:%M")
    if day == 0:
        return f"últ. vez hoy a las {hhmm}"
    if day == 1:
        return f"últ. vez ayer a las {hhmm}"
    return f"últ. vez el {when.day} {MONTHS[when.month - 1]}" + (f" {when.year}" if when.year != datetime.fromtimestamp(now).year else "")


def when_label(ts: float | None, now: float | None = None) -> str:
    """Hora de una confirmación: «18:20», «ayer 18:20», «3 dic 18:20»."""
    if not ts:
        return ""
    when, today = datetime.fromtimestamp(ts), datetime.fromtimestamp(now or datetime.now().timestamp()).date()
    hhmm = when.strftime("%H:%M")
    days = (today - when.date()).days
    if days == 0:
        return hhmm
    if days == 1:
        return f"ayer {hhmm}"
    return f"{when.day} {MONTHS[when.month - 1]}" + (f" {when.year}" if when.year != today.year else "") + f" {hhmm}"


def receipt_state(counts: tuple[int, int, int]) -> str:
    """(destinatarios, entregados, vistos) → sent | delivered | read (para los ticks de sala)."""
    n, d, r = counts
    if n == 0 or d < n:
        return "sent"
    return "read" if r >= n else "delivered"


def group_reactions(rows: list[tuple[str, str]], me: str, name) -> list[dict]:
    """[(emoji, peer_id)] → chips: [{emoji, count, mine, names}] en orden de primera aparición."""
    out: dict[str, dict] = {}
    for emoji, pid in rows:
        chip = out.setdefault(emoji, {"emoji": emoji, "count": 0, "mine": False, "names": []})
        chip["count"] += 1
        chip["mine"] = chip["mine"] or pid == me
        chip["names"].append("Tú" if pid == me else name(pid))
    for chip in out.values():
        chip["names"] = ", ".join(chip["names"])
    return list(out.values())


def reply_view(reply: dict | None, me: str, name) -> dict:
    """Cita lista para QML: autor legible («Tú» si soy yo)."""
    if not reply:
        return {}
    by = reply.get("by", "")
    return {"mid": reply["mid"], "author": "Tú" if by == me else name(by),
            "text": reply.get("text", ""), "file": bool(reply.get("file"))}


class MessagesModel(QAbstractListModel):
    MidRole = Qt.UserRole + 1
    TextRole = Qt.UserRole + 2
    OutgoingRole = Qt.UserRole + 3
    TimeRole = Qt.UserRole + 4
    StatusRole = Qt.UserRole + 5
    DayRole = Qt.UserRole + 6  # etiqueta de día si es el primer mensaje de ese día, si no ""
    GroupedRole = Qt.UserRole + 7  # mismo autor que el anterior y < 2 min => burbuja pegada
    KindRole = Qt.UserRole + 8     # "" normal · "poke" toque
    ReplyRole = Qt.UserRole + 9    # cita {mid, author, text, file} o {}
    ReactionsRole = Qt.UserRole + 10  # [{emoji, count, mine, names}]

    FILE_BASE = Qt.UserRole + 50

    def __init__(self, parent=None, file_lookup=lambda fid: None, me: str = "",
                 reactions_lookup=lambda mid: [], name_lookup=lambda pid: pid[:6]) -> None:
        super().__init__(parent)
        self._items: list[ChatMessage] = []
        self.peer_id: str | None = None
        self._file_lookup = file_lookup
        self._me = me
        self._reactions = reactions_lookup
        self._name = name_lookup

    def roleNames(self):
        files = {self.FILE_BASE + i: QByteArray(n.encode()) for i, n in enumerate(FILE_ROLES)}
        return files | {
            self.MidRole: QByteArray(b"mid"),
            self.TextRole: QByteArray(b"text"),
            self.OutgoingRole: QByteArray(b"outgoing"),
            self.TimeRole: QByteArray(b"time"),
            self.StatusRole: QByteArray(b"status"),
            self.DayRole: QByteArray(b"day"),
            self.GroupedRole: QByteArray(b"grouped"),
            self.KindRole: QByteArray(b"kind"),
            self.ReplyRole: QByteArray(b"reply"),
            self.ReactionsRole: QByteArray(b"reactions"),
        }

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        i = index.row()
        if not index.isValid() or not 0 <= i < len(self._items):
            return None
        m = self._items[i]
        prev = self._items[i - 1] if i > 0 else None
        if self.FILE_BASE <= role < self.FILE_BASE + len(FILE_ROLES):
            return file_role(self._file_lookup(m.fid) if m.fid else None, m.fid, FILE_ROLES[role - self.FILE_BASE])
        if role == self.MidRole:
            return m.mid
        if role in (self.TextRole, Qt.DisplayRole):
            return m.text
        if role == self.OutgoingRole:
            return m.outgoing
        if role == self.TimeRole:
            return datetime.fromtimestamp(m.ts).strftime("%H:%M")
        if role == self.StatusRole:
            return m.status
        if role == self.DayRole:
            label = day_label(m.ts)
            return label if prev is None or day_label(prev.ts) != label else ""
        if role == self.KindRole:
            return m.kind
        if role == self.ReplyRole:
            return reply_view(m.reply, self._me, self._name)
        if role == self.ReactionsRole:
            return group_reactions(self._reactions(m.mid), self._me, self._name)
        if role == self.GroupedRole:
            return bool(prev and prev.outgoing == m.outgoing and m.ts - prev.ts < 120
                        and day_label(prev.ts) == day_label(m.ts) and not m.kind and not prev.kind)
        return None

    def load(self, peer_id: str | None, messages: list[ChatMessage]) -> None:
        self.beginResetModel()
        self.peer_id = peer_id
        self._items = list(messages)
        self.endResetModel()

    def append(self, m: ChatMessage) -> None:
        if m.peer_id != self.peer_id or any(x.mid == m.mid for x in self._items[-50:]):
            return
        n = len(self._items)
        self.beginInsertRows(QModelIndex(), n, n)
        self._items.append(m)
        self.endInsertRows()

    def refresh_file(self, fid: str) -> None:
        for i in range(len(self._items) - 1, -1, -1):
            if self._items[i].fid == fid:
                idx = self.index(i)
                self.dataChanged.emit(idx, idx)
                return

    @Slot(str, result=int)
    def indexOfMid(self, mid: str) -> int:
        return next((i for i in range(len(self._items) - 1, -1, -1) if self._items[i].mid == mid), -1)

    def refresh_reactions(self, mid: str) -> None:
        i = self.indexOfMid(mid)
        if i >= 0:
            idx = self.index(i)
            self.dataChanged.emit(idx, idx, [self.ReactionsRole])

    def update_status(self, mid: str, status: str) -> None:
        for i in range(len(self._items) - 1, -1, -1):
            if self._items[i].mid == mid:
                self._items[i].status = status
                idx = self.index(i)
                self.dataChanged.emit(idx, idx, [self.StatusRole])
                return

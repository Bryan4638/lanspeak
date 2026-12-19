"""Modelo Qt de la lista de peers, consumido por el ListView de QML.

Orden: primero los conectados/visibles, luego los desconectados con historial;
dentro de cada grupo, alfabético.
"""

from __future__ import annotations

import hashlib

from PySide6.QtCore import QAbstractListModel, QByteArray, QModelIndex, Qt, Signal, Property

from app.core.peers import PeerState

# Paleta para avatares: color estable derivado del ID del peer.
AVATAR_COLORS = ["#7C5CFF", "#00B8D9", "#36B37E", "#FF8B00", "#FF5630", "#E040FB", "#2684FF", "#00C7B7"]


def avatar_color(peer_id: str) -> str:
    return AVATAR_COLORS[hashlib.sha1(peer_id.encode()).digest()[0] % len(AVATAR_COLORS)]


def display_status(p: PeerState) -> str:
    return p.status if p.visible else "offline"


def _sort_key(p: PeerState) -> tuple:
    return (not p.visible, p.name.lower(), p.peer_id)


class PeersModel(QAbstractListModel):
    IdRole = Qt.UserRole + 1
    NameRole = Qt.UserRole + 2
    StatusRole = Qt.UserRole + 3
    AddressRole = Qt.UserRole + 4
    FingerprintRole = Qt.UserRole + 5
    ConnectedRole = Qt.UserRole + 6
    LatencyRole = Qt.UserRole + 7
    ColorRole = Qt.UserRole + 8
    UnreadRole = Qt.UserRole + 9

    countChanged = Signal()
    onlineCountChanged = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._items: list[PeerState] = []
        self._unread: dict[str, int] = {}

    def roleNames(self):
        return {
            self.IdRole: QByteArray(b"peerId"),
            self.NameRole: QByteArray(b"name"),
            self.StatusRole: QByteArray(b"status"),
            self.AddressRole: QByteArray(b"address"),
            self.FingerprintRole: QByteArray(b"fingerprint"),
            self.ConnectedRole: QByteArray(b"connected"),
            self.LatencyRole: QByteArray(b"latency"),
            self.ColorRole: QByteArray(b"avatarColor"),
            self.UnreadRole: QByteArray(b"unread"),
        }

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        p = self._items[index.row()]
        if role in (self.NameRole, Qt.DisplayRole):
            return p.name
        return {
            self.IdRole: p.peer_id,
            self.StatusRole: display_status(p),
            self.AddressRole: f"{p.address}:{p.port}" if p.port else p.address,
            self.FingerprintRole: p.fingerprint,
            self.ConnectedRole: p.connected,
            self.LatencyRole: -1 if p.latency_ms is None else p.latency_ms,
            self.ColorRole: avatar_color(p.peer_id),
            self.UnreadRole: self._unread.get(p.peer_id, 0),
        }.get(role)

    count = Property(int, lambda self: len(self._items), notify=countChanged)
    onlineCount = Property(int, lambda self: sum(p.visible for p in self._items), notify=onlineCountChanged)

    # ----------------------------------------------------------- consultas
    def _row_of(self, peer_id: str) -> int:
        for i, p in enumerate(self._items):
            if p.peer_id == peer_id:
                return i
        return -1

    def get(self, peer_id: str) -> PeerState | None:
        row = self._row_of(peer_id)
        return self._items[row] if row >= 0 else None

    # --------------------------------------------------------- mutaciones
    def upsert(self, p: PeerState) -> None:
        old = self._row_of(p.peer_id)
        if old >= 0:
            self._items.pop(old)
        target = next((i for i, q in enumerate(self._items) if _sort_key(q) > _sort_key(p)), len(self._items))
        if old < 0:
            self.beginInsertRows(QModelIndex(), target, target)
            self._items.insert(target, p)
            self.endInsertRows()
            self.countChanged.emit()
        elif target == old:
            self._items.insert(target, p)
            idx = self.index(target)
            self.dataChanged.emit(idx, idx)
        else:
            # beginMoveRows usa la fila destino *antes* de quitar la de origen
            dest = target + 1 if target > old else target
            self.beginMoveRows(QModelIndex(), old, old, QModelIndex(), dest)
            self._items.insert(target, p)
            self.endMoveRows()
            idx = self.index(target)
            self.dataChanged.emit(idx, idx)
        self.onlineCountChanged.emit()

    def remove(self, peer_id: str) -> None:
        row = self._row_of(peer_id)
        if row < 0:
            return
        self.beginRemoveRows(QModelIndex(), row, row)
        del self._items[row]
        self.endRemoveRows()
        self.countChanged.emit()
        self.onlineCountChanged.emit()

    def set_unread(self, peer_id: str, n: int) -> None:
        if self._unread.get(peer_id, 0) == n:
            return
        self._unread[peer_id] = n
        row = self._row_of(peer_id)
        if row >= 0:
            idx = self.index(row)
            self.dataChanged.emit(idx, idx, [self.UnreadRole])

    def unread(self, peer_id: str) -> int:
        return self._unread.get(peer_id, 0)

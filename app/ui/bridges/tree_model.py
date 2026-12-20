"""Árbol estilo TeamSpeak: salas anidadas con sus usuarios + secciones de gente.

Es una lista plana con profundidad (indentación), más simple y rápida para
QML que un modelo jerárquico. Se recalcula entera en cada cambio (decenas de
filas) pero solo se notifica a la vista lo que cambió de verdad.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from PySide6.QtCore import QAbstractListModel, QByteArray, QModelIndex, Qt, Signal, Property


@dataclass
class Row:
    key: str
    kind: str  # room | user | section
    depth: int = 0
    roomId: str = ""
    peerId: str = ""
    name: str = ""
    subtitle: str = ""
    color: str = "#7C5CFF"
    status: str = "online"
    connected: bool = True
    speaking: bool = False
    muted: bool = False
    deafened: bool = False
    locked: bool = False
    mine: bool = False  # mi sala / soy yo
    count: int = 0
    role: str = ""  # owner | admin | ""
    unread: int = 0
    latency: int = -1  # ms (media de las últimas medidas) · -1 = desconocida


ROLES = list(Row.__dataclass_fields__)


class TreeModel(QAbstractListModel):
    countChanged = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[Row] = []
        self._roles = {Qt.UserRole + 1 + i: name for i, name in enumerate(ROLES)}

    def roleNames(self):
        return {k: QByteArray(v.encode()) for k, v in self._roles.items()}

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        name = self._roles.get(role)
        return getattr(self._rows[index.row()], name) if name else None

    count = Property(int, lambda self: len(self._rows), notify=countChanged)

    def set_rows(self, rows: list[Row]) -> None:
        if [r.key for r in rows] != [r.key for r in self._rows]:
            self.beginResetModel()
            self._rows = rows
            self.endResetModel()
            self.countChanged.emit()
            return
        for i, (old, new) in enumerate(zip(self._rows, rows)):
            if asdict(old) != asdict(new):
                self._rows[i] = new
                idx = self.index(i)
                self.dataChanged.emit(idx, idx)

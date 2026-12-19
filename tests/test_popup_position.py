"""Posición de las ventanas emergentes (toque / llamada): centro o una esquina."""

from PySide6.QtWidgets import QApplication

from app.ui.notifier import Notifier


class MemDB(dict):
    def get(self, k, d=None):
        return super().get(k, d)

    def set(self, k, v):
        self[k] = v


def test_popup_positions_stay_inside_available_area():
    app = QApplication.instance() or QApplication([])
    db = MemDB()
    n = Notifier(db)
    try:
        g = app.primaryScreen().availableGeometry()
        name = app.primaryScreen().name()
        w, h = 300, 200
        assert n.popupPosition == "center"
        places = {}
        for pos in (*Notifier.POSITIONS[1:], "center"):
            n.setPopupPosition(pos)
            p = places[pos] = n.popupPlace(name, w, h)
            assert g.x() <= p["x"] and p["x"] + w <= g.x() + g.width()
            assert g.y() <= p["y"] and p["y"] + h <= g.y() + g.height()
        assert places["top-left"]["x"] < places["center"]["x"] < places["top-right"]["x"]
        assert places["top-left"]["y"] < places["center"]["y"] < places["bottom-left"]["y"]
        assert places["bottom-right"]["x"] + w == g.x() + g.width() - 16
        # Se guarda y se ignoran valores raros
        assert db["popup.position"] == "center"  # la última de POSITIONS recorrida
        n.setPopupPosition("arriba-del-todo")
        assert n.popupPosition == "center"
        n.setPopupPosition("top-right")
        assert Notifier(db).popupPosition == "top-right"
    finally:
        n.close()

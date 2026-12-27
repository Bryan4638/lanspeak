"""macOS: activar LanSpeak con la ventana principal oculta la vuelve a mostrar (pulsar el
Dock), pero no si lo que se pulsó fue una de sus ventanitas (llamada entrante, toque,
modo compacto): la ventanita desaparecería a mitad del clic y no se podría contestar."""

from PySide6.QtCore import QPoint, QRect, Qt

from app import main as app_main


class FakeWindow:
    def __init__(self, visible: bool, rect: QRect = QRect(0, 0, 0, 0)) -> None:
        self._visible, self._rect = visible, rect

    def isVisible(self) -> bool:
        return self._visible

    def frameGeometry(self) -> QRect:
        return self._rect


class FakeUI:
    def __init__(self, window) -> None:
        self.window, self.shown = window, 0

    def show_window(self) -> None:
        self.shown += 1


def activate(monkeypatch, main_window, others, cursor, state=Qt.ApplicationState.ApplicationActive) -> int:
    ui = FakeUI(main_window)

    class Gui:
        @staticmethod
        def topLevelWindows():
            return [main_window, *others] if main_window else list(others)

    class Cursor:
        @staticmethod
        def pos():
            return QPoint(*cursor)
    monkeypatch.setattr(app_main, "QGuiApplication", Gui)
    monkeypatch.setattr(app_main, "QCursor", Cursor)
    app_main.UI._app_state(ui, state)
    return ui.shown


POPUP = QRect(700, 300, 400, 400)


def test_dock_click_shows_hidden_window(monkeypatch):
    assert activate(monkeypatch, FakeWindow(False), [], (30, 1000)) == 1
    # también con una emergente a la vista, si el ratón no está sobre ella
    assert activate(monkeypatch, FakeWindow(False), [FakeWindow(True, POPUP)], (30, 1000)) == 1


def test_click_on_popup_keeps_main_window_hidden(monkeypatch):
    assert activate(monkeypatch, FakeWindow(False), [FakeWindow(True, POPUP)], (900, 500)) == 0
    # una emergente que ya no se ve no cuenta, aunque el ratón siga donde estaba
    assert activate(monkeypatch, FakeWindow(False), [FakeWindow(False, POPUP)], (900, 500)) == 1


def test_nothing_to_do_when_visible_or_not_activating(monkeypatch):
    assert activate(monkeypatch, FakeWindow(True), [], (30, 1000)) == 0
    assert activate(monkeypatch, FakeWindow(False), [], (30, 1000), Qt.ApplicationState.ApplicationInactive) == 0
    assert activate(monkeypatch, None, [], (30, 1000)) == 0

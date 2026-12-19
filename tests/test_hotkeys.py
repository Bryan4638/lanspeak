"""Atajos globales con un backend simulado (sin tocar el teclado real)."""

from app.core.hotkeys import HotkeyManager, MacBackend


class FakeBackend:
    def __init__(self, allowed=True):
        self.allowed, self.cb, self.running = allowed, None, False

    def permission(self):
        return (True, "") if self.allowed else (False, "Falta permiso de Monitorización de entrada")

    def request_permission(self):
        self.requested = True

    def label(self, kid):
        return kid.upper()

    def start(self, cb):
        self.cb, self.running = cb, True

    def stop(self):
        self.running = False

    def key(self, kid, down):
        self.cb(kid, down)


def make(allowed=True):
    b = FakeBackend(allowed)
    h = HotkeyManager(b)
    log = []
    h.on_ptt.append(lambda v: log.append(("ptt", v)))
    h.on_action.append(lambda a: log.append(a))
    return h, b, log


def test_capture_then_actions():
    h, b, log = make()
    h.set_enabled(True)
    assert not b.running  # sin teclas asignadas no se escucha el teclado
    h.capture("ptt")
    assert b.running
    b.key("f8", True)
    b.key("f8", False)
    assert h.bindings["ptt"] == "f8" and h.label("ptt") == "F8" and h.capturing is None
    assert log == []  # la tecla de captura no dispara la acción

    h.bind("mute", "f9")
    b.key("f8", True)
    b.key("f8", True)  # repetición automática: se ignora
    b.key("f9", True)
    b.key("f9", False)
    b.key("f8", False)
    assert log == [("ptt", True), "mute", ("ptt", False)]


def test_one_key_one_action_and_escape_cancels():
    h, b, log = make()
    h.set_enabled(True)
    h.bind("mute", "f9")
    h.bind("deafen", "f9")  # reasignar quita la anterior
    assert h.bindings["mute"] is None and h.bindings["deafen"] == "f9"
    h.capture("ptt")
    b.key("key:esc", True)
    assert h.bindings["ptt"] is None and h.capturing is None


def test_disable_releases_ptt_and_stops_listening():
    h, b, log = make()
    h.set_enabled(True)
    h.bind("ptt", "ctrl_r")
    b.key("ctrl_r", True)
    h.set_enabled(False)
    assert log == [("ptt", True), ("ptt", False)]  # no se queda transmitiendo
    assert not b.running


def test_missing_permission_is_reported():
    h, b, log = make(allowed=False)
    h.bind("ptt", "f8")
    h.set_enabled(True)
    assert "Monitorización" in h.status and not b.running and b.requested


def test_mac_labels():
    assert MacBackend.label("mac:100") == "F8"
    assert MacBackend.label("mac:62") == "Ctrl derecho"
    assert MacBackend.label("mac:999") == "Tecla 999"

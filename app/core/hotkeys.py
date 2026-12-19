"""Atajos de teclado globales: funcionan aunque LanSpeak no esté en primer plano.

  * Pulsar para hablar (mantener)      * Silenciar micro (pulsar)      * Ensordecer (pulsar)

Cada acción se asigna a UNA tecla cualquiera (como en TeamSpeak): F8, Ctrl
derecho, un botón extra del ratón-teclado, etc.

Backends:
  * macOS: event tap de Quartz en modo solo-escucha, propio (sin pynput: en
    macOS reciente pynput puede cerrarse al traducir teclas fuera del hilo
    principal). Necesita el permiso "Monitorización de entrada".
  * Windows / Linux (X11): pynput. En Wayland el sistema no permite atajos globales.

Las teclas se identifican por código físico, así no dependen de mayúsculas ni
de la distribución del teclado.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)

KeyCallback = Callable[[str, bool], None]  # (id_tecla, pulsada) — desde el hilo del backend
ACTIONS = ("ptt", "mute", "deafen")

# ------------------------------------------------------------------ macOS
_MAC_NAMES = {
    0: "A", 1: "S", 2: "D", 3: "F", 4: "H", 5: "G", 6: "Z", 7: "X", 8: "C", 9: "V", 11: "B", 12: "Q",
    13: "W", 14: "E", 15: "R", 16: "Y", 17: "T", 18: "1", 19: "2", 20: "3", 21: "4", 22: "6", 23: "5",
    24: "=", 25: "9", 26: "7", 27: "-", 28: "8", 29: "0", 30: "]", 31: "O", 32: "U", 33: "[", 34: "I",
    35: "P", 36: "Intro", 37: "L", 38: "J", 39: "'", 40: "K", 41: ";", 42: "\\", 43: ",", 44: "/",
    45: "N", 46: "M", 47: ".", 48: "Tab", 49: "Espacio", 50: "`", 51: "Borrar", 53: "Esc",
    54: "Cmd derecho", 55: "Cmd", 56: "Shift", 57: "Bloq Mayús", 58: "Option", 59: "Ctrl",
    60: "Shift derecho", 61: "Option derecho", 62: "Ctrl derecho", 63: "Fn",
    64: "F17", 79: "F18", 80: "F19", 90: "F20", 96: "F5", 97: "F6", 98: "F7", 99: "F3", 100: "F8",
    101: "F9", 103: "F11", 105: "F13", 106: "F16", 107: "F14", 109: "F10", 111: "F12", 113: "F15",
    118: "F4", 120: "F2", 122: "F1", 123: "←", 124: "→", 125: "↓", 126: "↑",
    82: "Num 0", 83: "Num 1", 84: "Num 2", 85: "Num 3", 86: "Num 4", 87: "Num 5", 88: "Num 6",
    89: "Num 7", 91: "Num 8", 92: "Num 9", 65: "Num .", 67: "Num *", 69: "Num +", 75: "Num /",
    76: "Num Intro", 78: "Num -",
}
# Modificadores: llegan como "flags changed"; el bit dependiente del dispositivo
# distingue izquierda/derecha.
_MAC_MOD_MASK = {59: 0x1, 62: 0x2000, 56: 0x2, 60: 0x4, 55: 0x8, 54: 0x10, 58: 0x20, 61: 0x40,
                 63: 0x800000}


class MacBackend:
    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._runloop = None
        self._tap = None

    @staticmethod
    def permission() -> tuple[bool, str]:
        try:
            import Quartz
            if Quartz.CGPreflightListenEventAccess():
                return True, ""
        except Exception as e:
            return False, f"No disponible: {e}"
        return False, ("macOS necesita el permiso de Monitorización de entrada: Ajustes del Sistema › "
                       "Privacidad y seguridad › Monitorización de entrada (y reinicia LanSpeak).")

    @staticmethod
    def request_permission() -> None:
        try:
            import Quartz
            Quartz.CGRequestListenEventAccess()
        except Exception:
            pass

    @staticmethod
    def label(key_id: str) -> str:
        try:
            code = int(key_id.split(":", 1)[1])
        except (IndexError, ValueError):
            return key_id
        return _MAC_NAMES.get(code, f"Tecla {code}")

    def start(self, cb: KeyCallback) -> None:
        import Quartz
        ready = threading.Event()
        err: list[str] = []

        def handler(proxy, etype, event, refcon):
            if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                if self._tap:
                    Quartz.CGEventTapEnable(self._tap, True)
                return event
            code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            if etype == Quartz.kCGEventKeyDown:
                if not Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat):
                    cb(f"mac:{code}", True)
            elif etype == Quartz.kCGEventKeyUp:
                cb(f"mac:{code}", False)
            elif etype == Quartz.kCGEventFlagsChanged:
                mask = _MAC_MOD_MASK.get(code)
                if mask:
                    cb(f"mac:{code}", bool(Quartz.CGEventGetFlags(event) & mask))
            return event

        def run() -> None:
            mask = (Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown) | Quartz.CGEventMaskBit(Quartz.kCGEventKeyUp)
                    | Quartz.CGEventMaskBit(Quartz.kCGEventFlagsChanged))
            self._tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                                Quartz.kCGEventTapOptionListenOnly, mask, handler, None)
            if not self._tap:
                err.append(self.permission()[1] or "No se pudo escuchar el teclado")
                ready.set()
                return
            src = Quartz.CFMachPortCreateRunLoopSource(None, self._tap, 0)
            self._runloop = Quartz.CFRunLoopGetCurrent()
            Quartz.CFRunLoopAddSource(self._runloop, src, Quartz.kCFRunLoopCommonModes)
            Quartz.CGEventTapEnable(self._tap, True)
            ready.set()
            Quartz.CFRunLoopRun()

        self._thread = threading.Thread(target=run, daemon=True, name="lanspeak-hotkeys")
        self._thread.start()
        ready.wait(3)
        if err:
            raise PermissionError(err[0])

    def stop(self) -> None:
        if self._runloop is not None:
            import Quartz
            if self._tap:
                Quartz.CGEventTapEnable(self._tap, False)
            Quartz.CFRunLoopStop(self._runloop)
        self._runloop = self._tap = None


# --------------------------------------------------------- Windows / Linux
_PYNPUT_NAMES = {
    "ctrl_l": "Ctrl", "ctrl_r": "Ctrl derecho", "alt_l": "Alt", "alt_r": "Alt Gr", "alt_gr": "Alt Gr",
    "shift": "Shift", "shift_r": "Shift derecho", "cmd": "Win", "cmd_r": "Win derecho", "space": "Espacio",
    "caps_lock": "Bloq Mayús", "tab": "Tab", "enter": "Intro", "esc": "Esc", "backspace": "Borrar",
    "insert": "Insert", "delete": "Supr", "home": "Inicio", "end": "Fin", "page_up": "Re Pág",
    "page_down": "Av Pág", "up": "↑", "down": "↓", "left": "←", "right": "→", "menu": "Menú",
    "pause": "Pausa", "scroll_lock": "Bloq Despl", "num_lock": "Bloq Num", "print_screen": "Impr Pant",
}


class PynputBackend:
    def __init__(self) -> None:
        self._listener = None
        self._labels: dict[str, str] = {}

    @staticmethod
    def permission() -> tuple[bool, str]:
        try:
            import pynput.keyboard  # noqa: F401
        except Exception as e:
            return False, f"Atajos globales no disponibles: {e}"
        if sys.platform.startswith("linux"):
            import os
            if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY"):
                return False, "En Wayland el sistema no permite atajos globales (usa una sesión X11)."
        return True, ""

    @staticmethod
    def request_permission() -> None:
        pass

    def label(self, key_id: str) -> str:
        if key_id in self._labels:
            return self._labels[key_id]
        kind, _, val = key_id.partition(":")
        if kind == "key":
            return _PYNPUT_NAMES.get(val, val.upper() if val.startswith("f") else val)
        return f"Tecla {val}"

    def start(self, cb: KeyCallback) -> None:
        from pynput import keyboard

        def ident(key) -> str | None:
            if isinstance(key, keyboard.Key):
                return f"key:{key.name}"
            vk = getattr(key, "vk", None)
            if vk is None:
                return None
            kid = f"vk:{vk}"
            ch = getattr(key, "char", None)
            if ch and ch.isprintable() and kid not in self._labels:
                self._labels[kid] = ch.upper()
            return kid

        def press(key):
            kid = ident(key)
            if kid:
                cb(kid, True)

        def release(key):
            kid = ident(key)
            if kid:
                cb(kid, False)

        self._listener = keyboard.Listener(on_press=press, on_release=release)
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener:
            self._listener.stop()
            self._listener = None


def default_backend():
    return MacBackend() if sys.platform == "darwin" else PynputBackend()


# ------------------------------------------------------------------ gestor
class HotkeyManager:
    """Traduce teclas en acciones. Los eventos llegan al bucle asyncio."""

    def __init__(self, backend=None) -> None:
        self.backend = backend or default_backend()
        self.enabled = False
        self.bindings: dict[str, str | None] = {a: None for a in ACTIONS}
        self.labels: dict[str, str] = {}  # id -> nombre legible guardado
        self.status = ""  # "" = funcionando; si no, el motivo
        self.capturing: str | None = None  # acción esperando tecla
        self._running = False
        self._down: set[str] = set()
        self._swallow: str | None = None  # tecla recién asignada: ignorar su liberación
        self._loop: asyncio.AbstractEventLoop | None = None

        self.on_ptt: list[Callable[[bool], None]] = []
        self.on_action: list[Callable[[str], None]] = []  # "mute" | "deafen"
        self.on_changed: list[Callable[[], None]] = []

    def label(self, action: str) -> str:
        kid = self.bindings.get(action)
        if not kid:
            return ""
        return self.labels.get(kid) or self.backend.label(kid)

    # ---------------------------------------------------------- control
    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        self._apply()

    def bind(self, action: str, key_id: str | None, label: str | None = None) -> None:
        if action not in ACTIONS:
            return
        if key_id:  # una tecla, una acción
            for a, k in self.bindings.items():
                if k == key_id and a != action:
                    self.bindings[a] = None
            self.labels[key_id] = label or self.backend.label(key_id)
        self.bindings[action] = key_id
        self._apply()
        self._emit()

    def capture(self, action: str | None) -> None:
        """La próxima tecla pulsada se asigna a `action` (None cancela)."""
        self.capturing = action if action in ACTIONS else None
        self._apply()
        self._emit()

    def _needed(self) -> bool:
        return self.capturing is not None or (self.enabled and any(self.bindings.values()))

    def _apply(self) -> None:
        want = self._needed()
        if want and not self._running:
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                self._loop = None
            ok, why = self.backend.permission()
            if not ok:
                self.status = why
                self.backend.request_permission()
                self._emit()
                return
            try:
                self.backend.start(self._from_thread)
                self._running = True
                self.status = ""
                log.info("Atajos globales activos")
            except Exception as e:
                self.status = str(e)
            self._emit()
        elif not want and self._running:
            self.backend.stop()
            self._running = False
            self._release_all()
            self._emit()

    def _release_all(self) -> None:
        if self.bindings.get("ptt") in self._down:
            for cb in self.on_ptt:
                cb(False)
        self._down.clear()

    def stop(self) -> None:
        self.capturing = None
        self.enabled = False
        self._apply()

    # ----------------------------------------------------------- eventos
    def _from_thread(self, key_id: str, down: bool) -> None:
        if self._loop is None:
            self.handle(key_id, down)
            return
        try:
            self._loop.call_soon_threadsafe(self.handle, key_id, down)
        except RuntimeError:
            pass

    def handle(self, key_id: str, down: bool) -> None:
        was_down = key_id in self._down
        if down:
            self._down.add(key_id)
        else:
            self._down.discard(key_id)
        if down == was_down:
            return  # repetición automática
        if not down and key_id == self._swallow:
            self._swallow = None
            return
        if self.capturing and down:
            action, self.capturing = self.capturing, None
            if key_id == "mac:53" or key_id == "key:esc":  # Esc cancela
                self._apply()
                self._emit()
                return
            self._swallow = key_id
            self.bind(action, key_id)
            return
        if not self.enabled:
            return
        if key_id == self.bindings.get("ptt"):
            for cb in self.on_ptt:
                cb(down)
        elif down:
            for action in ("mute", "deafen"):
                if key_id == self.bindings.get(action):
                    for cb in self.on_action:
                        cb(action)

    def _emit(self) -> None:
        for cb in self.on_changed:
            cb()

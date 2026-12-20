"""Notificaciones del sistema (llamadas y mensajes con la app en segundo plano).

- macOS: Centro de notificaciones (UNUserNotificationCenter). Necesita que la
  app sea un .app con identificador; desde el código fuente se usa osascript.
- Windows: icono en la bandeja + notificación (QSystemTrayIcon, sale como
  notificación de Windows 10/11).
- Linux: notify-send / gdbus (estándar org.freedesktop.Notifications).

Al pulsar una notificación se trae la ventana al frente y se abre el chat
correspondiente (señal `activated(target)`).
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

from app import config

log = logging.getLogger(__name__)
ICON = Path(__file__).parent / "assets" / "icon.png"


# --------------------------------------------------------------------- macOS
class _MacBackend:
    """UNUserNotificationCenter vía PyObjC."""

    def __init__(self, on_click, on_status=lambda s: None) -> None:
        import objc
        import UserNotifications as UN
        from Foundation import NSBundle, NSObject

        if not NSBundle.mainBundle().bundleIdentifier():
            raise RuntimeError("sin bundle (ejecutando desde el código fuente)")
        self.UN = UN
        self.center = UN.UNUserNotificationCenter.currentNotificationCenter()
        self.authorized: bool | None = None
        self._on_click = on_click

        class Delegate(NSObject, protocols=[objc.protocolNamed("UNUserNotificationCenterDelegate")]):
            def userNotificationCenter_willPresentNotification_withCompletionHandler_(self_, center, notif, handler):
                # Con la app delante también se muestra (banner + sonido)
                handler(UN.UNNotificationPresentationOptionBanner | UN.UNNotificationPresentationOptionSound
                        | UN.UNNotificationPresentationOptionList)

            def userNotificationCenter_didReceiveNotificationResponse_withCompletionHandler_(self_, center, resp, handler):
                target = resp.notification().request().content().userInfo().get("target") or ""
                QTimer.singleShot(0, lambda: on_click(str(target)))
                handler()

        self._delegate = Delegate.alloc().init()
        self.center.setDelegate_(self._delegate)
        opts = UN.UNAuthorizationOptionAlert | UN.UNAuthorizationOptionSound | UN.UNAuthorizationOptionBadge

        self._on_status = on_status

        def done(granted, error):
            self.authorized = bool(granted)
            if error:
                log.warning("Notificaciones: %s", error)
            log.info("Notificaciones de macOS %s", "permitidas" if granted else "denegadas")
            self.refresh()

        self.center.requestAuthorizationWithOptions_completionHandler_(opts, done)

    def refresh(self) -> None:
        """Consulta el permiso actual (puede cambiar en Ajustes del Sistema)."""
        names = {0: "unknown", 1: "denied", 2: "granted", 3: "granted", 4: "granted"}

        def got(settings):
            st = names.get(int(settings.authorizationStatus()), "unknown")
            # alertStyle 0 = "Ninguno": permitidas pero sin banner
            if st == "granted" and int(settings.alertStyle()) == 0:
                st = "silent"
            self._on_status(st)  # hilo de macOS → señal Qt (se encola al hilo principal)

        self.center.getNotificationSettingsWithCompletionHandler_(got)

    def show(self, title: str, body: str, target: str, ident: str) -> None:
        UN = self.UN
        content = UN.UNMutableNotificationContent.alloc().init()
        content.setTitle_(title)
        content.setBody_(body)
        content.setSound_(UN.UNNotificationSound.defaultSound())
        content.setUserInfo_({"target": target})
        content.setThreadIdentifier_(target or "lanspeak")  # agrupa por conversación
        req = UN.UNNotificationRequest.requestWithIdentifier_content_trigger_(ident, content, None)

        def done(error):
            if error:
                log.warning("No se pudo mostrar la notificación: %s", error)

        self.center.addNotificationRequest_withCompletionHandler_(req, done)

    def withdraw(self, ident: str) -> None:
        self.center.removeDeliveredNotificationsWithIdentifiers_([ident])


class _OsaScriptBackend:
    """macOS sin bundle (desarrollo): la notificación sale a nombre de «Script Editor»."""

    def show(self, title: str, body: str, target: str, ident: str) -> None:
        esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
        script = f'display notification "{esc(body)}" with title "{esc(title)}" sound name "Glass"'
        subprocess.Popen(["osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def withdraw(self, ident: str) -> None:
        pass


# ------------------------------------------------------------------- Windows
class _TrayBackend:
    """Icono de bandeja + notificación (Windows; también sirve en Linux con bandeja)."""

    def __init__(self, on_click, on_open, on_quit, on_status=None) -> None:
        from PySide6.QtGui import QAction, QIcon
        from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

        # QMenu es un widget: sin QApplication (p. ej. una QGuiApplication) Qt aborta el proceso
        if not isinstance(QApplication.instance(), QApplication):
            raise RuntimeError("la bandeja necesita QApplication")

        self.tray = QSystemTrayIcon(QIcon(str(ICON)))
        self.tray.setToolTip(config.APP_NAME)
        if not QSystemTrayIcon.isSystemTrayAvailable():
            raise RuntimeError("el escritorio no tiene bandeja del sistema")
        self.menu = QMenu()
        act = QAction("Abrir LanSpeak", self.menu)
        act.triggered.connect(on_open)
        self.menu.addAction(act)
        if on_status:
            sub = self.menu.addMenu("Estado")
            for key, text in (("online", "Disponible"), ("away", "Ausente"), ("busy", "Ocupado")):
                a = QAction(text, sub)
                a.triggered.connect(lambda _=False, k=key: on_status(k))
                sub.addAction(a)
        self.menu.addSeparator()
        act = QAction("Salir", self.menu)
        act.triggered.connect(on_quit)
        self.menu.addAction(act)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(
            lambda reason: on_open() if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                                                   QSystemTrayIcon.ActivationReason.DoubleClick) else None)
        self._last_target = ""
        self.tray.messageClicked.connect(lambda: on_click(self._last_target))
        self.tray.show()
        self._icon = QIcon(str(ICON))

    def show(self, title: str, body: str, target: str, ident: str) -> None:
        self._last_target = target
        self.tray.showMessage(title, body, self._icon, 6000)

    def withdraw(self, ident: str) -> None:
        pass

    def close(self) -> None:
        self.tray.hide()


# --------------------------------------------------------------------- Linux
class _FreedesktopBackend:
    def __init__(self) -> None:
        self.notify_send = shutil.which("notify-send")
        self.gdbus = shutil.which("gdbus")
        if not (self.notify_send or self.gdbus):
            raise RuntimeError("no hay notify-send ni gdbus")

    def show(self, title: str, body: str, target: str, ident: str) -> None:
        if self.notify_send:
            cmd = [self.notify_send, "-a", config.APP_NAME, "-i", str(ICON), title, body]
        else:
            q = lambda s: '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
            cmd = [self.gdbus, "call", "--session", "--dest", "org.freedesktop.Notifications",
                   "--object-path", "/org/freedesktop/Notifications",
                   "--method", "org.freedesktop.Notifications.Notify",
                   config.APP_NAME, "0", str(ICON), q(title), q(body), "[]", "{}", "6000"]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def withdraw(self, ident: str) -> None:
        pass


# ------------------------------------------------------------------- puente
class Notifier(QObject):
    """QML: notifier.notify(titulo, cuerpo, destino, id) · señal activated(destino)."""

    activated = Signal(str)
    openRequested = Signal()
    quitRequested = Signal()
    statusRequested = Signal(str)
    enabledChanged = Signal()
    permissionChanged = Signal()
    popupPositionChanged = Signal()
    _statusFromThread = Signal(str)

    POSITIONS = ("center", "top-left", "top-right", "bottom-left", "bottom-right")

    def __init__(self, db) -> None:
        super().__init__()
        self._db = db
        self._enabled = (db.get("notify.enabled", "1") or "1") == "1"
        pos = db.get("popup.position", "center") or "center"
        self._popup_pos = pos if pos in self.POSITIONS else "center"
        self._backend = None
        self._tray: _TrayBackend | None = None  # icono de bandeja (Windows/Linux)
        self.kind = "none"
        self._permission = "granted"  # granted · denied · silent · unknown
        self._statusFromThread.connect(self._set_permission)
        click = self.activated.emit
        try:
            if sys.platform == "darwin":
                try:
                    self._permission = "unknown"
                    self._backend, self.kind = _MacBackend(click, self._statusFromThread.emit), "macos"
                except Exception as e:
                    log.info("Notificaciones nativas no disponibles (%s): uso osascript", e)
                    self._backend, self.kind = _OsaScriptBackend(), "osascript"
            elif sys.platform == "win32":
                self._tray = self._make_tray()
                self._backend, self.kind = self._tray, "tray"
            else:
                self._backend, self.kind = _FreedesktopBackend(), "freedesktop"
        except Exception as e:
            log.warning("Sin notificaciones del sistema: %s", e)
        if sys.platform.startswith("linux"):
            try:
                self._tray = self._make_tray()
            except Exception as e:
                log.info("Sin icono en la bandeja: %s", e)

    def _make_tray(self) -> _TrayBackend:
        return _TrayBackend(self.activated.emit, self.openRequested.emit, self.quitRequested.emit,
                            self.statusRequested.emit)

    @property
    def has_tray(self) -> bool:
        return self._tray is not None
        log.info("Notificaciones: %s", self.kind)

    @Property(bool, notify=enabledChanged)
    def enabled(self) -> bool:
        return self._enabled

    @Property(bool, constant=True)
    def available(self) -> bool:
        return self._backend is not None

    @Property(str, notify=permissionChanged)
    def permission(self) -> str:
        return self._permission

    def _set_permission(self, st: str) -> None:
        if st != self._permission:
            self._permission = st
            log.info("Permiso de notificaciones: %s", st)
            self.permissionChanged.emit()

    @Slot()
    def refreshPermission(self) -> None:
        if hasattr(self._backend, "refresh"):
            self._backend.refresh()

    @Slot()
    def openSystemSettings(self) -> None:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.notifications?id=app.lanspeak.LanSpeak"])

    # ---- dónde salen las ventanas emergentes (toque, llamada)
    @Property(str, notify=popupPositionChanged)
    def popupPosition(self) -> str:
        return self._popup_pos

    @Slot(str)
    def setPopupPosition(self, pos: str) -> None:
        if pos in self.POSITIONS and pos != self._popup_pos:
            self._popup_pos = pos
            self._db.set("popup.position", pos)
            self.popupPositionChanged.emit()

    @Slot(str, int, int, result="QVariantMap")
    def popupPlace(self, screen_name: str, w: int, h: int) -> dict:
        """Posición (x, y) de una ventana emergente de w×h en esa pantalla, dentro
        del área útil (sin la barra de menús de macOS ni la barra de tareas)."""
        from PySide6.QtGui import QGuiApplication

        screens = QGuiApplication.screens()
        scr = next((s for s in screens if s.name() == screen_name), None) or QGuiApplication.primaryScreen()
        if scr is None:
            return {"x": 0, "y": 0}
        g = scr.availableGeometry()
        m = 16  # separación del borde
        pos = self._popup_pos
        if pos == "center":
            x, y = g.x() + (g.width() - w) // 2, g.y() + int(g.height() * 0.32) - h // 2
        else:
            x = g.x() + m if pos.endswith("left") else g.x() + g.width() - w - m
            y = g.y() + m if pos.startswith("top") else g.y() + g.height() - h - m
        x = max(g.x(), min(x, g.x() + g.width() - w))
        y = max(g.y(), min(y, g.y() + g.height() - h))
        return {"x": x, "y": y}

    @Slot(bool)
    def setEnabled(self, on: bool) -> None:
        self._enabled = on
        self._db.set("notify.enabled", "1" if on else "0")
        self.enabledChanged.emit()

    @Slot(str, str, str, str)
    def notify(self, title: str, body: str, target: str = "", ident: str = "") -> None:
        if not self._enabled or not self._backend:
            return
        if len(body) > 180:
            body = body[:177] + "…"
        try:
            self._backend.show(title, body, target, ident or target or "lanspeak")
        except Exception:
            log.exception("Error mostrando notificación")

    @Slot(str)
    def withdraw(self, ident: str) -> None:
        """Quita una notificación ya mostrada (p. ej. la llamada que ya se contestó)."""
        if self._backend:
            try:
                self._backend.withdraw(ident)
            except Exception:
                pass

    def close(self) -> None:
        for b in {id(x): x for x in (self._backend, self._tray) if x}.values():
            if hasattr(b, "close"):
                b.close()


def run_test() -> int:
    """`LanSpeak --notify-test`: envía una notificación de prueba y cuenta qué pasó."""
    import time

    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    app = QApplication.instance() or QApplication(sys.argv[:1])

    class _Mem:
        def get(self, k, d=None):
            return d

        def set(self, k, v):
            pass

    n = Notifier(_Mem())
    print(f"Backend: {n.kind}")
    backend = n._backend
    if isinstance(backend, _MacBackend):
        end = time.monotonic() + 15
        while backend.authorized is None and time.monotonic() < end:
            QCoreApplication.processEvents()
            time.sleep(0.05)
        print("Permiso:", {True: "concedido", False: "DENEGADO (actívalo en Ajustes del Sistema › Notificaciones)",
                           None: "pendiente: responde al aviso de macOS"}[backend.authorized])
        backend.refresh()
        end = time.monotonic() + 3
        while time.monotonic() < end and n.permission == "unknown":
            QCoreApplication.processEvents()
            time.sleep(0.05)
        print("Estado en Ajustes del Sistema:", n.permission)
    n.notify("LanSpeak", "Las notificaciones funcionan ✓", "", "lanspeak-test")
    end = time.monotonic() + 2
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.05)
    n.close()
    del app
    return 0 if n.available else 1

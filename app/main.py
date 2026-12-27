"""Punto de entrada: Qt + asyncio (qasync) + QML."""

from __future__ import annotations

import asyncio
import locale
import logging
import logging.handlers
import signal
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QMetaObject, QObject, Qt, QUrl
from PySide6.QtGui import QCursor, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication
from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterType
from PySide6.QtQuickControls2 import QQuickStyle
import qasync

from app import config
from app.core.node import Node
from app.ui.bridges.app_bridge import AppBridge
from app.ui.bridges.files_bridge import FilesBridge
from app.ui.bridges.messages_model import MessagesModel
from app.ui.bridges.peers_model import PeersModel
from app.ui.bridges.pokes_bridge import PokesBridge
from app.ui.bridges.sounds_bridge import SoundsBridge
from app.ui.bridges.rooms_bridge import RoomsBridge
from app.ui.bridges.updates_bridge import UpdatesBridge
from app.ui.bridges.video_bridge import VideoBridge, VideoView
from app.ui.bridges.voice_bridge import VoiceBridge
from app.ui.bridges.voicemsg_bridge import VoiceMsgBridge
from app.ui.bridges.avatars_bridge import AvatarsBridge
from app.ui.icons import IconProvider
from app.ui.notifier import Notifier

QML_DIR = Path(__file__).parent / "ui" / "qml"
ICON = Path(__file__).parent / "ui" / "assets" / "icon.png"
FROZEN = getattr(sys, "frozen", False)  # ejecutable empaquetado (PyInstaller)


def setup_logging(settings: config.Settings) -> None:
    """Consola (si la hay) + archivo rotativo en la carpeta de datos del perfil.

    En la app empaquetada no hay terminal, así que el archivo es la única forma
    de ver qué pasó cuando un colega reporta un problema.
    """
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    try:
        handlers.append(logging.handlers.RotatingFileHandler(
            settings.data_dir / "lanspeak.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(
        level=logging.DEBUG if settings.debug else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
    )


def platform_setup() -> None:
    """Detalles de integración con el escritorio que hay que fijar antes de crear la app."""
    if sys.platform == "win32":
        # Icono propio en la barra de tareas (si no, Windows agrupa bajo "python")
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LanSpeak.LanSpeak")
        except Exception:
            pass


class _QuitFilter(QObject):
    """Cmd+Q / «Salir» del Dock en macOS llegan como QEvent.Quit: salir de verdad
    (sin esto, Qt cerraría las ventanas y solo se ocultarían)."""

    def __init__(self, on_quit) -> None:
        super().__init__()
        self._on_quit = on_quit

    def eventFilter(self, obj, ev) -> bool:
        if ev.type() == QEvent.Type.Quit:
            self._on_quit()
            return True
        return False


def _mac_hide_app() -> None:
    """Oculta la app (como Cmd+H): al pulsar el Dock se reactiva y vuelve la ventana."""
    try:
        from AppKit import NSApplication
        NSApplication.sharedApplication().hide_(None)
    except Exception:
        pass


class UI:
    """Puentes Python ↔ QML y el motor QML con la ventana principal cargada."""

    def __init__(self, node: Node) -> None:
        qmlRegisterType(VideoView, "LanSpeak", 1, 0, "VideoView")
        self.model = PeersModel()
        self.messages = MessagesModel(
            file_lookup=node.files.get, me=node.identity.peer_id, reactions_lookup=node.db.reactions,
            name_lookup=lambda pid: node.peers.peers[pid].name if pid in node.peers.peers else "?")
        self.app = AppBridge(node, self.model, self.messages)
        self.voice = VoiceBridge(node, self.model)
        self.rooms = RoomsBridge(node, self.model)
        self.files = FilesBridge(node, lambda fid: (self.messages.refresh_file(fid), self.rooms.messages.refresh_file(fid)))
        self.files.clean_pasted()
        self.video = VideoBridge(node, self.model)
        self.updates = UpdatesBridge(node)
        self.sounds = SoundsBridge(node)
        self.pokes = PokesBridge(node, self.sounds)
        self.voicemsg = VoiceMsgBridge(node)
        self.avatars = AvatarsBridge(node)
        self.voice.on_self_toggle.append(self.sounds.self_toggle)
        self.notifier = Notifier(node.db)
        # Salir de verdad: bandeja, menú, Cmd+Q o al instalar una actualización
        self.notifier.quitRequested.connect(self.app.quitApp)
        self.notifier.statusRequested.connect(self.app.setStatus)
        node.updates.request_quit = self.app.quitApp
        # Cerrar la ventana la oculta si hay forma de volver a ella (Dock en macOS o bandeja)
        self.app.background_supported = sys.platform == "darwin" or self.notifier.has_tray
        self.app.wentToBackground.connect(self._went_background)
        self._node = node

        self.engine = QQmlApplicationEngine()
        self.icons = IconProvider()
        self.engine.addImageProvider("icon", self.icons)
        self.engine.warnings.connect(lambda ws: [logging.warning("QML: %s", w.toString()) for w in ws])
        ctx = self.engine.rootContext()
        for name, obj in (("app", self.app), ("peersModel", self.model), ("messagesModel", self.messages),
                          ("voice", self.voice), ("rooms", self.rooms), ("files", self.files), ("video", self.video), ("updates", self.updates), ("notifier", self.notifier), ("pokes", self.pokes), ("sounds", self.sounds), ("voicemsg", self.voicemsg), ("avatars", self.avatars),
                          ("treeModel", self.rooms.tree), ("roomMessagesModel", self.rooms.messages)):
            ctx.setContextProperty(name, obj)
        self.engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
        self.window = self.engine.rootObjects()[0] if self.engine.rootObjects() else None
        self.app._init_autostart()
        if node.settings.background and self.window:  # abierta al iniciar sesión
            if self.app.background_supported:
                self.window.hide()
                if sys.platform == "darwin":
                    _mac_hide_app()
            else:
                self.window.showMinimized()
        app = QGuiApplication.instance()
        if app and sys.platform == "darwin":  # pulsar el Dock con la ventana oculta: mostrarla
            app.applicationStateChanged.connect(self._app_state)
        if app and self.window:
            app.focusWindowChanged.connect(self._focus_changed)

    def _focus_changed(self, focus) -> None:
        if focus is not None and focus == self.window:
            QMetaObject.invokeMethod(self.window, "mainFocused")

    def show_window(self) -> None:
        if self.window:
            self.window.bringToFront()

    def _app_state(self, state) -> None:
        if state != Qt.ApplicationState.ApplicationActive or not self.window or self.window.isVisible():
            return
        # macOS también activa la app al hacer clic en una de sus ventanitas (llamada
        # entrante, toque, modo compacto). Eso no es pulsar el Dock: la ventana principal
        # sigue oculta, o la ventanita desaparecería a mitad del clic.
        pos = QCursor.pos()
        for w in QGuiApplication.topLevelWindows():
            if w != self.window and w.isVisible() and w.frameGeometry().contains(pos):
                return
        self.show_window()

    def _went_background(self) -> None:
        db = self._node.db
        if db.get("ui.backgroundHintShown") != "1":
            db.set("ui.backgroundHintShown", "1")
            how = ("Púlsalo en el Dock para volver; para salir, Cmd+Q." if sys.platform == "darwin"
                   else "Haz clic en su icono de la bandeja para volver; para salir, clic derecho › Salir.")
            self.notifier.notify("LanSpeak sigue abierto", "Seguirás recibiendo llamadas y mensajes. " + how)
        if sys.platform == "darwin":
            _mac_hide_app()

    def close(self) -> None:
        """Destruye la interfaz antes que los puentes (evita avisos de 'null' al salir)."""
        self.window = None
        self.notifier.close()
        self.sounds.close()
        self.voicemsg.close()
        self.files.close()
        self.engine.deleteLater()
        self.engine = None


async def run(settings: config.Settings, app: QGuiApplication) -> int:
    node = Node(settings)
    ui = UI(node)
    bridge = ui.app
    if not ui.window:
        logging.error("No se pudo cargar la interfaz QML")
        return 1

    await node.start()
    bridge.network_ready()

    # Al cerrar la ventana no salimos de golpe: primero se despide de los
    # colegas y cierra la red ordenadamente, y después termina Qt.
    quit_event = asyncio.Event()
    app.setQuitOnLastWindowClosed(False)
    bridge.quitRequested.connect(quit_event.set)
    quit_filter = _QuitFilter(quit_event.set)
    app.installEventFilter(quit_filter)
    global _quit
    _quit = quit_event.set
    try:
        await quit_event.wait()
    finally:
        try:
            await asyncio.wait_for(node.stop(), 5)
        except Exception:
            logging.exception("Error al cerrar la red")
        ui.close()
        await asyncio.sleep(0.05)
    return 0


_quit = lambda: None  # lo fija run(): salir de verdad (apagado ordenado)


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if "--notify-test" in args:
        from app.ui.notifier import run_test
        sys.exit(run_test())
    if "--selftest" in args:
        from app.selftest import run as selftest
        sys.exit(selftest())
    settings = config.parse_args(argv)
    setup_logging(settings)
    logging.info("%s %s (%s%s)", config.APP_NAME, config.APP_VERSION, sys.platform, ", empaquetado" if FROZEN else "")
    platform_setup()
    # zeroconf avisa en cada envío por interfaces sin multicast (p. ej. VPN); no es un error real.
    logging.getLogger("zeroconf").setLevel(logging.ERROR)

    QQuickStyle.setStyle("Basic")  # estilo base; el look lo da nuestro tema QML
    app = QApplication(sys.argv[:1])  # QApplication (no QGuiApplication): bandeja de Windows
    # En macOS/Linux Qt activa el idioma del sistema también para las funciones de C.
    # Con coma decimal (español), FFmpeg no entiende opciones como "1.500"; los
    # números de la interfaz los da QLocale, que no depende de esto.
    locale.setlocale(locale.LC_NUMERIC, "C")
    app.setApplicationName(config.APP_NAME)
    app.setOrganizationName(config.APP_NAME)
    app.setApplicationVersion(config.APP_VERSION)
    app.setDesktopFileName(config.APP_ID)  # Wayland/X11: enlaza con lanspeak.desktop (icono)
    app.setWindowIcon(QIcon(str(ICON)))
    # Ctrl+C en la terminal: apagado ordenado
    signal.signal(signal.SIGINT, lambda *_: _quit())

    try:
        code = qasync.run(run(settings, app))
    except asyncio.CancelledError:
        code = 0
    sys.exit(code)


if __name__ == "__main__":
    main()

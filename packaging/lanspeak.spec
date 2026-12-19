# -*- mode: python ; coding: utf-8 -*-
"""Receta de PyInstaller para LanSpeak (Windows, macOS y Linux).

    uv run --group build pyinstaller packaging/lanspeak.spec --noconfirm

Genera dist/LanSpeak/ (carpeta con el ejecutable) y, en macOS, dist/LanSpeak.app.
Los instaladores (.dmg, .exe de instalación, AppImage) los arma packaging/build.py.
"""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))
from app import __version__ as VERSION  # noqa: E402

ICONS = ROOT / "packaging" / "icons"

datas = [
    (str(ROOT / "app" / "ui" / "qml"), "app/ui/qml"),
    (str(ROOT / "app" / "ui" / "assets"), "app/ui/assets"),
]
datas += collect_data_files("livekit.rtc.resources")
binaries = collect_dynamic_libs("livekit")
if sys.platform.startswith("linux"):
    # En Linux sounddevice usa la PortAudio del sistema: la metemos dentro para
    # que funcione aunque el equipo del colega no la tenga instalada.
    import glob
    for pattern in ("/usr/lib/x86_64-linux-gnu/libportaudio.so.2*", "/usr/lib/aarch64-linux-gnu/libportaudio.so.2*",
                    "/usr/lib64/libportaudio.so.2*", "/usr/lib/libportaudio.so.2*"):
        found = sorted(glob.glob(pattern))
        if found:
            binaries.append((found[0], "."))
            break

hiddenimports = (
    collect_submodules("zeroconf")          # módulos Cython que se importan entre sí
    + collect_submodules("livekit.rtc")
    + ["livekit.rtc.resources"]
    + collect_submodules("pynput")          # el backend se elige en tiempo de ejecución
)
if sys.platform == "darwin":
    hiddenimports += ["Quartz", "CoreFoundation", "UserNotifications", "Foundation"]

# Cosas que arrastran las dependencias y la app no usa: ahorran ~100 MB.
excludes = [
    "tkinter", "_tkinter", "pytest", "_pytest", "IPython", "matplotlib", "pandas", "PIL",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtPdf",
    "PySide6.QtQuick3D", "PySide6.QtQuickWidgets", "PySide6.QtOpenGLWidgets", "PySide6.QtSvgWidgets",
    "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtUiTools", "PySide6.QtXml", "PySide6.QtConcurrent",
    "PySide6.QtPrintSupport",
    # Ojo: QtWidgets (qasync), QtNetwork, QtOpenGL y QtDBus los necesitan QtQml/QtQuick por dentro; no excluirlos.
]

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    runtime_hooks=[str(ROOT / "packaging" / "rthook_portaudio.py")],
    noarchive=False,
    optimize=1,
)


# Módulos QML que trae PySide6 pero no usamos (estilos de otros sistemas, 3D, etc.).
# Usamos QtQuick, QtQuick.Controls (estilo Basic), QtQuick.Layouts y QtQuick.Dialogs.
QML_DROP = (
    "QtQuick3D", "Qt3D", "QtCharts", "QtDataVisualization", "QtGraphs", "QtLocation", "QtPositioning",
    "QtWebEngine", "QtWebView", "QtWebChannel", "QtWebSockets", "QtSensors", "QtTest", "QtMultimedia",
    "QtRemoteObjects", "QtScxml", "QtTextToSpeech", "QtVirtualKeyboard", "QtQuickUltralite", "QtLottie",
    "QtQuick/VectorImage", "QtQuick/Scene3D", "QtQuick/Scene2D", "QtQuick/Timeline",
    "QtQuick/Controls/Material", "QtQuick/Controls/Universal", "QtQuick/Controls/Imagine",
    "QtQuick/Controls/FluentWinUI3", "QtQuick/Controls/iOS", "QtQuick/Controls/macOS",
    "QtQuick/Controls/Windows", "QtQuick/Controls/Fusion",
    "QtQuick/NativeStyle",
)
# Librerías Qt nativas que tampoco hacen falta.
LIB_DROP = (
    "Qt6Quick3D", "Qt3D", "QtQuick3D", "Qt6Pdf", "QtPdf", "Qt6Charts", "QtCharts", "Qt6Graphs", "QtGraphs",
    "Qt6WebEngine", "QtWebEngine", "Qt6VirtualKeyboard", "QtVirtualKeyboard", "Qt6ShaderTools", "QtShaderTools",
    "Qt6Designer", "QtDesigner", "Qt6Test", "QtTest", "Qt6Sql", "QtSql", "Qt6Help", "QtHelp",
    "QtQuickControls2Material", "QtQuickControls2Universal", "QtQuickControls2Imagine",
    "QtQuickControls2FluentWinUI3", "QtQuickControls2IOSStyle", "QtQuickControls2MacOSStyle",
    "QtQuickControls2WindowsStyle", "QtQuickControls2Fusion",
    "Qt6QuickControls2Material", "Qt6QuickControls2Universal", "Qt6QuickControls2Imagine",
    "Qt6QuickControls2FluentWinUI3", "Qt6QuickControls2IOSStyle", "Qt6QuickControls2MacOSStyle",
    "Qt6QuickControls2WindowsStyle", "Qt6QuickControls2Fusion", "Qt6QuickVectorImage", "QtQuickVectorImage",
    "Qt6QuickTimeline", "QtQuickTimeline", "Qt6Lottie", "QtLottie",
    "QtQuickControls2IOS", "QtQuickControls2Macos", "Qt6QuickControls2IOS", "Qt6QuickControls2Macos",
    "QtLabsStyleKit", "Qt6LabsStyleKit",
)


def _keep(entry) -> bool:
    dest = entry[0].replace("\\", "/")
    if "/qml/" in dest or dest.startswith("PySide6/Qt/qml") or dest.startswith("PySide6/qml"):
        if any(f"/qml/{d}/" in dest or dest.endswith(f"/qml/{d}") for d in QML_DROP):
            return False
    name = dest.rsplit("/", 1)[-1]
    if any(name.startswith(p) or f"{p}.framework" in dest for p in LIB_DROP):
        return False
    if "/translations/" in dest and not any(t in name for t in ("qt_es", "qtbase_es", "qtdeclarative_es")):
        return False
    return True


a.binaries = [b for b in a.binaries if _keep(b)]
a.datas = [d for d in a.datas if _keep(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LanSpeak",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(ICONS / ("lanspeak.ico" if sys.platform == "win32" else "lanspeak.icns")),
    version=None,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="LanSpeak")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="LanSpeak.app",
        icon=str(ICONS / "lanspeak.icns"),
        bundle_identifier="app.lanspeak.LanSpeak",
        version=VERSION,
        info_plist={
            "CFBundleName": "LanSpeak",
            "CFBundleDisplayName": "LanSpeak",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.social-networking",
            # Textos de los avisos de permisos de macOS
            "NSMicrophoneUsageDescription": "LanSpeak usa el micrófono para las llamadas y salas de voz.",
            "NSCameraUsageDescription": "LanSpeak usa la cámara para las videollamadas.",
            "NSLocalNetworkUsageDescription": "LanSpeak busca y conecta con colegas en tu red local.",
            "NSBonjourServices": ["_lanspeak._tcp"],
        },
    )

"""Abrir LanSpeak al iniciar sesión (desactivable en Ajustes).

- Windows: valor en HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run
- macOS:   ~/Library/LaunchAgents/app.lanspeak.LanSpeak.plist (RunAtLoad)
- Linux:   ~/.config/autostart/lanspeak.desktop

Solo para la app instalada (PyInstaller): desde el código fuente no tiene
sentido registrar un intérprete de Python. Al arrancar así se pasa
`--background` y la app empieza minimizada.
"""

from __future__ import annotations

import logging
import os
import plistlib
import sys
from pathlib import Path

log = logging.getLogger(__name__)

LABEL = "app.lanspeak.LanSpeak"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "LanSpeak"
BACKGROUND_ARG = "--background"


def supported() -> bool:
    return bool(getattr(sys, "frozen", False))


def launch_command() -> list[str]:
    """Cómo se relanza la app instalada (sin el argumento --background)."""
    if sys.platform == "darwin":
        exe = Path(sys.executable).resolve()
        app = next((p for p in exe.parents if p.suffix == ".app"), None)
        if app:
            return ["/usr/bin/open", "-a", str(app), "--args"]
        return [str(exe)]
    if sys.platform.startswith("linux") and os.environ.get("APPIMAGE"):
        return [os.environ["APPIMAGE"]]
    return [str(Path(sys.executable).resolve())]


# ------------------------------------------------------------------ macOS
def _plist_path(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _mac_set(on: bool, cmd: list[str], home: Path) -> None:
    path = _plist_path(home)
    if not on:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        plistlib.dump({"Label": LABEL, "ProgramArguments": [*cmd, BACKGROUND_ARG],
                       "RunAtLoad": True, "ProcessType": "Interactive"}, f)


def _mac_get(home: Path) -> bool:
    return _plist_path(home).exists()


# ------------------------------------------------------------------ Linux
def _desktop_path(home: Path) -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return base / "autostart" / "lanspeak.desktop"


def _quote(arg: str) -> str:
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"') + '"' if any(c in arg for c in ' "\\') else arg


def _linux_set(on: bool, cmd: list[str], home: Path) -> None:
    path = _desktop_path(home)
    if not on:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "[Desktop Entry]\nType=Application\nName=LanSpeak\nComment=Chat y voz en la red local\n"
        f"Exec={' '.join(_quote(a) for a in [*cmd, BACKGROUND_ARG])}\nIcon=lanspeak\n"
        "Terminal=false\nX-GNOME-Autostart-enabled=true\n", encoding="utf-8")


def _linux_get(home: Path) -> bool:
    return _desktop_path(home).exists()


# ---------------------------------------------------------------- Windows
def _win_set(on: bool, cmd: list[str]) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ,
                              " ".join(f'"{a}"' for a in cmd) + f" {BACKGROUND_ARG}")
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


def _win_get() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


# ------------------------------------------------------------------ API
def is_enabled(home: Path | None = None) -> bool:
    home = home or Path.home()
    try:
        if sys.platform == "win32":
            return _win_get()
        if sys.platform == "darwin":
            return _mac_get(home)
        return _linux_get(home)
    except Exception:
        log.exception("No se pudo leer el arranque automático")
        return False


def set_enabled(on: bool, cmd: list[str] | None = None, home: Path | None = None) -> bool:
    """Activa o desactiva. Devuelve True si se aplicó."""
    home = home or Path.home()
    cmd = cmd or launch_command()
    try:
        if sys.platform == "win32":
            _win_set(on, cmd)
        elif sys.platform == "darwin":
            _mac_set(on, cmd, home)
        else:
            _linux_set(on, cmd, home)
        log.info("Arranque automático %s", "activado" if on else "desactivado")
        return True
    except Exception:
        log.exception("No se pudo cambiar el arranque automático")
        return False

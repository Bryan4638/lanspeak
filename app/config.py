"""Configuración global y rutas de datos por perfil.

Un "perfil" permite ejecutar varias instancias en la misma máquina (útil para
probar): cada una tiene su propia identidad, base de datos y ajustes.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from app import __version__ as APP_VERSION

APP_NAME = "LanSpeak"
APP_ID = "lanspeak"
PROTOCOL_VERSION = 2

# Tipo de servicio anunciado por mDNS/DNS-SD.
SERVICE_TYPE = "_lanspeak._tcp.local."

# Puerto UDP para el descubrimiento por broadcast (respaldo de mDNS).
BROADCAST_PORT = 45454
BROADCAST_INTERVAL = 3.0  # segundos entre anuncios
PEER_TIMEOUT = 12.0  # sin noticias de un peer durante este tiempo => offline


def _base_data_dir() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return root / APP_NAME


@dataclass(frozen=True)
class Settings:
    profile: str
    data_dir: Path
    tcp_port: int  # 0 = puerto libre aleatorio
    nickname: str | None
    debug: bool
    background: bool = False  # arrancó con el sistema: empezar minimizada

    @property
    def db_path(self) -> Path:
        return self.data_dir / "lanspeak.db"

    @property
    def key_path(self) -> Path:
        return self.data_dir / "identity.key"

    @property
    def download_dir(self) -> Path:
        base = Path.home() / "Downloads"
        if not base.exists():
            base = Path.home()
        sub = "LanSpeak" if self.profile == "default" else f"LanSpeak-{self.profile}"
        return base / sub


def parse_args(argv: list[str] | None = None) -> Settings:
    p = argparse.ArgumentParser(prog=APP_ID, description=f"{APP_NAME} - chat y voz P2P en LAN")
    p.add_argument("--profile", default="default", help="perfil de datos (permite varias instancias)")
    p.add_argument("--port", type=int, default=0, help="puerto TCP (0 = automático)")
    p.add_argument("--nick", default=None, help="nombre visible (sobrescribe el guardado)")
    p.add_argument("--debug", action="store_true", help="logs detallados")
    p.add_argument("--background", action="store_true", help="empezar minimizada (al iniciar sesión)")
    p.add_argument("--version", action="version", version=f"{APP_NAME} {APP_VERSION}")
    a = p.parse_args(argv)

    data_dir = _base_data_dir() / a.profile
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(profile=a.profile, data_dir=data_dir, tcp_port=a.port, nickname=a.nick, debug=a.debug,
                    background=a.background)

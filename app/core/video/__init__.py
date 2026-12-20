"""Video: cámara y compartir pantalla (VP8 sobre UDP cifrado)."""

from dataclasses import dataclass

MAX_ROOM_VIDEOS = 6  # cámaras/pantallas simultáneas por sala (la malla P2P no da para más)


@dataclass(frozen=True)
class Profile:
    max_width: int
    max_height: int
    fps: int
    bitrate: int


CAMERA = Profile(640, 360, 20, 600_000)
# Calidad al compartir pantalla (Ajustes): más resolución = menos fluidez
SCREEN_QUALITIES = {
    "fluid": Profile(960, 540, 15, 1_200_000),      # fluida: movimiento, vídeos, juegos
    "balanced": Profile(1280, 720, 10, 1_500_000),  # equilibrada (por defecto)
    "sharp": Profile(1600, 900, 5, 1_800_000),      # nítida: texto y código
}
SCREEN = SCREEN_QUALITIES["balanced"]
PROFILES = {"camera": CAMERA, "screen": SCREEN}

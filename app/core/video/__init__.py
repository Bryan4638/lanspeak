"""Video: cámara y compartir pantalla (VP8 sobre UDP cifrado)."""

from dataclasses import dataclass

MAX_ROOM_VIDEOS = 6  # cámaras/pantallas simultáneas por sala (la malla P2P no da para más)


@dataclass(frozen=True)
class Profile:
    max_width: int
    max_height: int
    fps: int
    bitrate: int        # tope mientras la imagen cambia; con la pantalla quieta no se envía casi nada
    screen: bool = False  # contenido de pantalla: texto nítido antes que movimiento suave


CAMERA = Profile(640, 360, 20, 600_000)
# Calidad al compartir pantalla (Ajustes). Son topes: si el equipo no puede con ellos, el
# emisor baja solo los fotogramas y la resolución; si la red pierde paquetes, el bitrate.
SCREEN_QUALITIES = {
    "fluid": Profile(1280, 720, 30, 4_000_000, True),      # fluida: movimiento, vídeos, juegos
    "balanced": Profile(1920, 1080, 15, 6_000_000, True),  # equilibrada (por defecto)
    "sharp": Profile(2560, 1440, 8, 8_000_000, True),      # nítida: texto y código, pantallas grandes
}
SCREEN = SCREEN_QUALITIES["balanced"]
PROFILES = {"camera": CAMERA, "screen": SCREEN}

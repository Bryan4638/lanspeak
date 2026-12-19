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
SCREEN = Profile(1280, 720, 8, 1_500_000)
PROFILES = {"camera": CAMERA, "screen": SCREEN}

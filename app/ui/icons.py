"""Iconos de línea (Lucide, licencia ISC) renderizados desde SVG.

QML pide `image://icon/<nombre>/<color>` (color en hex sin '#', RRGGBB o
AARRGGBB) y aquí se pinta el SVG con ese color al tamaño exacto solicitado,
así se ven nítidos a cualquier escala y se pueden teñir como un texto.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtQuick import QQuickImageProvider
from PySide6.QtSvg import QSvgRenderer

ICON_DIR = Path(__file__).parent / "assets" / "icons"
log = logging.getLogger(__name__)


@lru_cache(maxsize=None)
def _svg(name: str) -> str | None:
    path = ICON_DIR / f"{Path(name).name}.svg"
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        log.warning("Icono desconocido: %s", name)
        return None


def _parse_color(hexstr: str) -> tuple[str, float]:
    h = hexstr.lstrip("#")
    if len(h) == 8:  # AARRGGBB (formato de Qt)
        return "#" + h[2:], int(h[:2], 16) / 255
    if len(h) == 6:
        return "#" + h, 1.0
    return "#FFFFFF", 1.0


def render(name: str, color: str, size: QSize) -> QImage:
    w = max(1, size.width()) if size.width() > 0 else 24
    h = max(1, size.height()) if size.height() > 0 else w
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    src = _svg(name)
    if src is None:
        return img
    rgb, alpha = _parse_color(color)
    renderer = QSvgRenderer(QByteArray(src.replace("currentColor", rgb).encode()))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(p)
    p.end()
    if alpha < 1:
        # La transparencia se aplica al icono entero; así los cruces de trazos
        # no salen más opacos que el resto.
        out = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setOpacity(alpha)
        p.drawImage(0, 0, img)
        p.end()
        img = out
    return img


class IconProvider(QQuickImageProvider):
    def __init__(self) -> None:
        super().__init__(QQuickImageProvider.ImageType.Image)

    def requestImage(self, id_: str, size: QSize, requested: QSize) -> QImage:  # noqa: N802
        name, _, color = id_.partition("/")
        img = render(name, color or "FFFFFF", requested)
        if size is not None:
            size.setWidth(img.width())
            size.setHeight(img.height())
        return img

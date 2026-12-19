"""Dibuja el icono de LanSpeak y genera los formatos de cada sistema.

    uv run python packaging/make_icons.py

Salidas:
  app/ui/assets/icon.png      256 px, icono de ventana en tiempo de ejecución
  packaging/icons/lanspeak.png  1024 px (Linux / AppImage)
  packaging/icons/lanspeak.ico  multi-tamaño (Windows)
  packaging/icons/lanspeak.icns (macOS, solo si existe `iconutil`)
"""

from __future__ import annotations

import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "packaging" / "icons"


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 1024.0

    # Fondo: cuadrado redondeado con degradado morado (margen al estilo macOS)
    m = 92 * s
    bg = QRectF(m, m, size - 2 * m, size - 2 * m)
    g = QLinearGradient(bg.topLeft(), bg.bottomRight())
    g.setColorAt(0, QColor("#9A7BFF"))
    g.setColorAt(1, QColor("#4B2FD6"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(g))
    p.drawRoundedRect(bg, 190 * s, 190 * s)

    # Bocadillo blanco
    bubble = QPainterPath()
    bubble.addRoundedRect(QRectF(232 * s, 262 * s, 560 * s, 420 * s), 130 * s, 130 * s)
    tail = QPainterPath()
    tail.moveTo(QPointF(330 * s, 640 * s))
    tail.lineTo(QPointF(300 * s, 790 * s))
    tail.lineTo(QPointF(470 * s, 670 * s))
    tail.closeSubpath()
    p.setBrush(QColor("white"))
    p.drawPath(bubble.united(tail))

    # Barras de audio dentro del bocadillo
    p.setBrush(QColor("#5B3FE0"))
    bars = [(330, 150), (420, 250), (510, 320), (600, 210), (690, 120)]
    for x, h in bars:
        w = 54
        p.drawRoundedRect(QRectF((x - w / 2) * s, (472 - h / 2) * s, w * s, h * s), w / 2 * s, w / 2 * s)
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(data)


def write_ico(path: Path, sizes=(16, 24, 32, 48, 64, 128, 256)) -> None:
    """ICO con entradas PNG (válido desde Windows Vista)."""
    blobs = [png_bytes(draw(n)) for n in sizes]
    head = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = b""
    for n, blob in zip(sizes, blobs):
        entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    path.write_bytes(head + entries + b"".join(blobs))


def write_icns(path: Path) -> bool:
    if not shutil.which("iconutil"):
        return False
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "lanspeak.iconset"
        iconset.mkdir()
        for n in (16, 32, 128, 256, 512):
            draw(n).save(str(iconset / f"icon_{n}x{n}.png"))
            draw(n * 2).save(str(iconset / f"icon_{n}x{n}@2x.png"))
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(path)], check=True)
    return True


def main() -> None:
    QGuiApplication(sys.argv[:1])
    OUT.mkdir(parents=True, exist_ok=True)
    draw(1024).save(str(OUT / "lanspeak.png"))
    draw(256).save(str(ROOT / "app" / "ui" / "assets" / "icon.png"))
    write_ico(OUT / "lanspeak.ico")
    print("icns:", "ok" if write_icns(OUT / "lanspeak.icns") else "omitido (sin iconutil)")
    print("iconos en", OUT)


if __name__ == "__main__":
    main()

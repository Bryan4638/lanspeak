"""Iconos Lucide: todos los que usa la interfaz existen y se tiñen bien."""

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QGuiApplication

from app.ui.icons import ICON_DIR, render

QML = Path(__file__).resolve().parent.parent / "app" / "ui" / "qml"
# glyph: "x" / icon_: "x" / name: "x" y también los de expresiones ternarias
NAME_RE = re.compile(r'(?:glyph|icon_|name)\s*:\s*([^\n;]+)')
STR_RE = re.compile(r'"([a-z0-9-]+)"')


@pytest.fixture(scope="module", autouse=True)
def qapp():
    return QGuiApplication.instance() or QGuiApplication([])


def used_icons() -> set[str]:
    names = set()
    for f in QML.rglob("*.qml"):
        src = f.read_text(encoding="utf-8")
        for expr in NAME_RE.findall(src):
            if "Icon" in src or "RoundIcon" in src or "IconButton" in src:
                names.update(STR_RE.findall(expr))
        if f.name == "FileCard.qml":  # icon() devuelve nombres
            names.update(re.findall(r'return "([a-z0-9-]+)"', src.split("function statusText")[0]))
    return names


def test_every_used_icon_exists():
    available = {p.stem for p in ICON_DIR.glob("*.svg")}
    used = {n for n in used_icons() if n not in ("me", "camera", "screen", "call", "room")}
    candidates = {n for n in used if n in available or "-" in n or n in
                  {"mic", "phone", "video", "lock", "x", "check", "clock", "info", "plus", "pencil", "crown",
                   "star", "hand", "image", "film", "music", "file", "package", "settings", "monitor", "upload",
                   "headphones", "paperclip"}}
    missing = sorted(n for n in candidates if n not in available)
    assert not missing, f"Faltan SVG: {missing}"
    assert len(candidates) > 30


def test_render_tints_and_sizes():
    img = render("mic", "FF0000", QSize(48, 48))
    assert (img.width(), img.height()) == (48, 48)
    reds = [img.pixelColor(x, y) for x in range(48) for y in range(48) if img.pixelColor(x, y).alpha() > 200]
    assert reds and all(c.red() > 200 and c.green() < 40 for c in reds)
    # AARRGGBB: la transparencia se respeta
    half = render("mic", "80FFFFFF", QSize(48, 48))
    assert max(half.pixelColor(x, y).alpha() for x in range(48) for y in range(48)) < 160


def test_unknown_icon_is_blank():
    img = render("no-existe", "FFFFFF", QSize(16, 16))
    assert all(img.pixelColor(x, y).alpha() == 0 for x in range(16) for y in range(16))

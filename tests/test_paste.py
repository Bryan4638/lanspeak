"""Pegar en la barra de escritura: archivos locales, capturas (PNG) o nada."""

from types import SimpleNamespace

from PySide6.QtCore import QMimeData, QUrl
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from app.ui.bridges.files_bridge import FilesBridge


def bridge(tmp_path):
    QApplication.instance() or QApplication([])
    node = SimpleNamespace(settings=SimpleNamespace(data_dir=tmp_path), files=SimpleNamespace(on_update=[]))
    return FilesBridge(node, lambda fid: None)


def test_paste_files_image_and_text(tmp_path):
    fb = bridge(tmp_path)
    doc = tmp_path / "informe.pdf"
    doc.write_bytes(b"x" * 2048)
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(doc)), QUrl.fromLocalFile(str(tmp_path / "no-existe.txt")), QUrl("https://ejemplo.com/a.png")])
    r = fb.pasted(md)
    assert r["kind"] == "files" and r["names"] == ["informe.pdf"] and r["sizes"] == ["2.0 KB"]

    img = QImage(32, 16, QImage.Format_RGB32)
    img.fill(QColor("red"))
    md = QMimeData()
    md.setImageData(img)
    r = fb.pasted(md, img)
    assert r["kind"] == "image" and r["names"][0].startswith("Captura ")
    png = QUrl(r["urls"][0]).toLocalFile()
    assert QImage(png).size() == img.size()
    fb.discardPasted(r["urls"][0])
    assert not (tmp_path / "pegados" / r["names"][0]).exists()

    md = QMimeData()
    md.setText("hola")
    assert fb.pasted(md)["kind"] == "none"
    assert fb.pasted(None)["kind"] == "none"


def test_discard_only_touches_pasted_folder(tmp_path):
    fb = bridge(tmp_path)
    mine = tmp_path / "mio.png"
    mine.write_bytes(b"1")
    fb.discardPasted(QUrl.fromLocalFile(str(mine)).toString())
    assert mine.exists()

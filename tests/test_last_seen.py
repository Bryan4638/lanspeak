"""«Última vez»: texto relativo y hora exacta al desconectarse."""

from datetime import datetime

from app.ui.bridges.messages_model import last_seen_label


def test_last_seen_label():
    now = datetime(2026, 12, 20, 12, 0).timestamp()
    at = lambda *a: datetime(*a).timestamp()
    assert last_seen_label(None, now) == ""
    assert last_seen_label(now - 20, now) == "últ. vez hace un momento"
    assert last_seen_label(now - 600, now) == "últ. vez hace 10 min"
    assert last_seen_label(at(2026, 12, 20, 9, 5), now) == "últ. vez hoy a las 09:05"
    assert last_seen_label(at(2026, 12, 19, 18, 20), now) == "últ. vez ayer a las 18:20"
    assert last_seen_label(at(2026, 12, 3, 10, 0), now) == "últ. vez el 3 dic"
    assert last_seen_label(at(2025, 3, 1, 10, 0), now) == "últ. vez el 1 mar 2025"


def test_touch_peer(tmp_path):
    from app.storage.db import Database
    db = Database(tmp_path / "x.db")
    db.remember_peer("p1", "Beto", "10.0.0.2", 1234)
    db.touch_peer("p1", 1000.0)
    assert db.last_seen("p1") == 1000.0
    assert db.last_seen("nadie") is None
    db.close()

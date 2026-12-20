"""Latencia en la lista: media de las últimas medidas (un pico no pone a nadie en rojo)."""

from types import SimpleNamespace

from app.ui.bridges.rooms_bridge import RoomsBridge


def test_latency_is_smoothed_and_cleared():
    me = SimpleNamespace(_lat={}, LAT_SAMPLES=3)
    lat = lambda ms, connected=True: RoomsBridge._latency(me, "beto", SimpleNamespace(latency_ms=ms, connected=connected))
    assert lat(20) == 20
    assert lat(20) == 20            # misma medida repetida (recalcular el árbol) no cuenta doble
    assert lat(400) == 210          # un pico aislado: media, no 400
    assert lat(30) == 150
    assert lat(30) == 150
    assert lat(25) == 152           # se queda con las 3 últimas: 400, 30, 25
    assert lat(None) == -1 and "beto" not in me._lat
    assert lat(50, connected=False) == -1

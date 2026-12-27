"""AudioIO: abrir y cerrar el micro y los altavoces no bloquea el bucle (la interfaz).

Abrir un dispositivo puede tardar segundos (cascos Bluetooth, un controlador lento):
antes eso dejaba la aplicación sin responder al entrar en una sala."""

import asyncio
import threading
import time

import pytest

from app.core.audio import devices
from app.core.voice import CallManager


class FakeSD:
    """Sustituye a sounddevice: anota el orden y el hilo de cada apertura y cierre."""

    def __init__(self) -> None:
        self.log: list[tuple[str, str]] = []      # (qué, hilo)
        self.open_delay = 0.0
        self.fail_in: set[str] = set()            # "worker" y/o "main": dónde falla abrir
        sd = self

        class Stream:
            kind = "?"
            latency = 0.02

            def __init__(self, **kw) -> None:
                self.kw = kw

            def start(self) -> None:
                where = "main" if threading.current_thread() is threading.main_thread() else "worker"
                if sd.open_delay:
                    time.sleep(sd.open_delay)
                if where in sd.fail_in:
                    raise RuntimeError("dispositivo ocupado")
                sd.log.append((f"abre {self.kind}", where))

            def stop(self) -> None:
                where = "main" if threading.current_thread() is threading.main_thread() else "worker"
                sd.log.append((f"cierra {self.kind}", where))

            def close(self) -> None:
                pass

        class InputStream(Stream):
            kind = "micro"

        class OutputStream(Stream):
            kind = "altavoz"
        self.InputStream, self.OutputStream = InputStream, OutputStream


@pytest.fixture
def sd(monkeypatch):
    fake = FakeSD()
    monkeypatch.setattr(devices, "sd", fake)
    return fake


async def settle(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "timeout"
        await asyncio.sleep(0.01)


def make(events=None):
    io = devices.AudioIO(lambda pcm: None, lambda: None)
    if events is not None:
        io.on_ready = lambda: events.append("listo")
        io.on_error = lambda msg: events.append(f"error: {msg}")
    return io


async def test_start_does_not_block_the_loop(sd):
    sd.open_delay = 0.4                       # cada dispositivo tarda en abrir
    events = []
    io = make(events)
    t0 = time.perf_counter()
    io.start()
    assert time.perf_counter() - t0 < 0.1     # vuelve enseguida
    # mientras se abre, el bucle sigue atendiendo
    ticks = 0
    while not events:
        await asyncio.sleep(0.02)
        ticks += 1
    assert ticks > 15
    assert events == ["listo"]
    assert sd.log == [("abre micro", "worker"), ("abre altavoz", "worker")]
    assert io.latency_ms == pytest.approx(40)  # ya abiertos: se conoce la latencia

    t0 = time.perf_counter()
    io.stop()
    assert time.perf_counter() - t0 < 0.1
    await settle(lambda: len(sd.log) == 4)
    assert sd.log[2:] == [("cierra micro", "worker"), ("cierra altavoz", "worker")]


async def test_stop_while_opening_closes_and_stays_quiet(sd):
    """Entrar y salir enseguida: lo que se llegó a abrir se cierra y no se avisa de nada."""
    sd.open_delay = 0.2
    events = []
    io = make(events)
    io.start()
    await asyncio.sleep(0.05)                 # aún abriendo el micro
    io.stop()
    await settle(lambda: ("cierra altavoz", "worker") in sd.log)
    await asyncio.sleep(0.05)
    assert events == []
    assert [what for what, _ in sd.log] == ["abre micro", "abre altavoz", "cierra micro", "cierra altavoz"]


async def test_stop_before_open_never_opens(sd):
    sd.open_delay = 0.2
    first, second = make(), make()
    first.start()                              # ocupa el hilo de audio
    await asyncio.sleep(0.05)
    second.start()
    second.stop()                              # cancelada antes de que le toque
    await settle(lambda: ("abre altavoz", "worker") in sd.log)
    first.stop()
    await settle(lambda: ("cierra altavoz", "worker") in sd.log)
    await asyncio.sleep(0.1)
    assert [what for what, _ in sd.log] == ["abre micro", "abre altavoz", "cierra micro", "cierra altavoz"]

    # y si se para antes incluso de que el hilo empiece, tampoco se abre
    sd.log.clear()
    third = make()
    third.start()
    third.stop()
    await asyncio.sleep(0.6)
    assert sd.log == []


async def test_close_old_before_opening_new(sd):
    """Cambiar de sala: se cierra el audio de la anterior antes de abrir el de la nueva."""
    sd.open_delay = 0.05
    ready = []
    old, new = make(ready), make()
    old.start()
    await settle(lambda: ready)
    old.stop()
    new.start()
    await settle(lambda: len(sd.log) == 6)
    assert [what for what, _ in sd.log] == ["abre micro", "abre altavoz", "cierra micro", "cierra altavoz",
                                             "abre micro", "abre altavoz"]
    new.stop()
    await settle(lambda: len(sd.log) == 8)


async def test_falls_back_to_main_thread(sd):
    """Si desde el hilo aparte no se puede abrir, se intenta desde el principal."""
    sd.fail_in = {"worker"}
    events = []
    io = make(events)
    io.start()
    await settle(lambda: events)
    assert events == ["listo"]
    opened = [e for e in sd.log if e[0].startswith("abre")]
    assert opened == [("abre micro", "main"), ("abre altavoz", "main")]
    io.stop()
    await settle(lambda: ("cierra altavoz", "worker") in sd.log)


async def test_failure_is_reported_once(sd):
    sd.fail_in = {"worker", "main"}
    events = []
    io = make(events)
    io.start()
    await settle(lambda: events)
    await asyncio.sleep(0.05)
    assert events == ["error: dispositivo ocupado"]
    assert not [e for e in sd.log if e[0].startswith("abre")]   # nada se quedó abierto
    io.stop()


async def test_partial_open_is_closed_on_failure(sd):
    """Se abre el micro pero falla el altavoz: el micro no se queda abierto."""
    real = sd.OutputStream.start

    def boom(self):
        raise RuntimeError("sin altavoces")
    sd.OutputStream.start = boom
    events = []
    io = make(events)
    io.start()
    await settle(lambda: events)
    sd.OutputStream.start = real
    assert events == ["error: sin altavoces"]
    whats = [what for what, _ in sd.log]
    assert whats.count("abre micro") == whats.count("cierra micro") == 2   # en el hilo aparte y en el reintento


async def test_no_sounddevice_fails_at_once(monkeypatch):
    monkeypatch.setattr(devices, "sd", None)
    monkeypatch.setattr(devices, "_IMPORT_ERROR", "falta libportaudio2")
    with pytest.raises(RuntimeError, match="libportaudio2"):
        make().start()


async def test_call_manager_reports_open_errors(sd):
    """El fallo al abrir llega más tarde: se avisa igual al usuario, con el motivo."""
    sd.fail_in = {"worker", "main"}
    errors = []
    cm = CallManager.__new__(CallManager)

    class Proc:
        def capture(self, pcm):
            return pcm

        def render(self, out):
            pass

        def set_delay(self, ms):
            self.delay = ms

    class Settings:
        input_device = output_device = None
    cm.processor, cm.settings = Proc(), Settings()
    cm._audio_factory = devices.AudioIO
    cm._error = errors.append
    audio = cm.open_audio(lambda pcm: None, None, "el micrófono")
    await settle(lambda: errors)
    assert errors == ["No se pudo abrir el micrófono: dispositivo ocupado"]
    audio.stop()

    sd.fail_in = set()
    audio = cm.open_audio(lambda pcm: None, lambda: None)
    await settle(lambda: getattr(cm.processor, "delay", 0))
    assert cm.processor.delay == pytest.approx(50)   # latencia de los dos + 10 ms
    audio.stop()
    await settle(lambda: ("cierra altavoz", "worker") in sd.log)

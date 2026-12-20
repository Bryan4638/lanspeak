"""Mensajes de voz: Opus en .ogg, onda, velocidad y envío como archivo «voice»."""

import numpy as np

from app.core.audio import voicemsg as vm
from app.core.files import AUTO_ACCEPT_VOICE
from tests.test_files import ab, make_file, wait_for  # noqa: F401  (fixture)


def tone(sec, quiet_tail=0.0):
    t = np.arange(int(48000 * (sec + quiet_tail))) / 48000
    return (np.sin(2 * np.pi * 220 * t) * 12000 * (t < sec)).astype(np.int16)


def test_encode_decode_and_wave(tmp_path):
    p = tmp_path / "v.ogg"
    assert vm.encode_ogg(tone(2, 1), p) == 3.0
    assert p.stat().st_size < 20_000            # ~4 KB/s
    info = vm.info(p)
    assert abs(info["duration"] - 3.0) < 0.05
    assert len(info["wave"]) == vm.WAVE_BARS
    assert min(info["wave"][:20]) > 0.8 and max(info["wave"][-10:]) < 0.1  # tono y luego silencio
    for speed, expect in ((1.0, 3.0), (1.5, 2.0), (2.0, 1.5)):
        assert abs(len(vm.decode(p, speed)) / 48000 - expect) < 0.1


def test_bad_file_info(tmp_path):
    bad = tmp_path / "x.ogg"
    bad.write_bytes(b"no es audio")
    assert vm.info(bad) == {"duration": 0.0, "wave": []}


async def test_voice_file_auto_accepted(ab, tmp_path):  # noqa: F811
    a, b = ab
    p = tmp_path / "Mensaje de voz.ogg"
    vm.encode_ogg(tone(1.5), p)
    t = await a.files.send_file(b.id, str(p), kind="voice")
    await wait_for(lambda: t.fid in b.files.transfers and b.files.get(t.fid).status == "completed", timeout=10)
    rt = b.files.get(t.fid)
    assert rt.kind == "voice" and vm.info(rt.path)["duration"] > 1.4
    # se guarda en la base de datos
    assert [r["kind"] for r in b.db.files() if r["fid"] == t.fid] == ["voice"]


async def test_voice_kind_only_for_ogg(ab, tmp_path):  # noqa: F811
    a, b = ab
    src = make_file(tmp_path, "virus.exe", 1000)
    t = await a.files.send_file(b.id, str(src), kind="voice")  # un emisor malicioso
    await wait_for(lambda: t.fid in b.files.transfers)
    rt = b.files.get(t.fid)
    assert rt.kind == "" and rt.status == "offered"  # no se descarga solo
    assert AUTO_ACCEPT_VOICE == 2 * 1024 * 1024

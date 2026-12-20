"""Reproducir mientras se descarga: rangos del emisor y servidor HTTP local."""

import asyncio

import av
import numpy as np
from app.core.files import CHUNK
from app.core.stream import StreamServer, is_video, parse_range
from tests.test_files import ab, make_file, wait_for  # noqa: F401  (fixture)


def make_mp4(path, seconds=3):
    """MP4 normal: el índice (moov) queda al FINAL, como en la mayoría de vídeos."""
    with av.open(str(path), "w") as out:
        st = out.add_stream("mpeg4", rate=25)
        cc = st.codec_context
        cc.width, cc.height, cc.pix_fmt = 320, 240, "yuv420p"
        for i in range(25 * seconds):
            img = np.random.default_rng(i).integers(0, 255, (240, 320, 3), dtype=np.uint8)
            for pkt in st.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
                out.mux(pkt)
        for pkt in st.encode(None):
            out.mux(pkt)


async def http(port, path, headers=None, host=None):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    h = {"Host": host or f"127.0.0.1:{port}", **(headers or {})}
    w.write((f"GET {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()) + "\r\n").encode())
    await w.drain()
    data = await asyncio.wait_for(r.read(), 20)
    w.close()
    head, _, body = data.partition(b"\r\n\r\n")
    return head.decode(), body


def test_parse_range():
    assert parse_range("bytes=0-99", 1000) == (0, 99)
    assert parse_range("bytes=900-", 1000) == (900, 999)
    assert parse_range("bytes=-100", 1000) == (900, 999)
    assert parse_range("bytes=0-5000", 1000) == (0, 999)
    assert parse_range("bytes=2000-", 1000) is None
    assert parse_range("bytes=x-y", 1000) is None and parse_range(None, 1000) is None
    assert is_video("peli.MP4") and not is_video("doc.pdf")


async def _shared_but_not_downloaded(a, b, src):
    t = await a.files.send_file(b.id, str(src))
    await wait_for(lambda: t.fid in b.files.transfers)
    rt = b.files.get(t.fid)
    b.files.download_dir.mkdir(parents=True, exist_ok=True)
    rt.path = str(b.files.download_dir / rt.name)  # aún sin descargar nada
    return t, rt


async def test_ranged_get_does_not_touch_status(ab, tmp_path):  # noqa: F811
    a, b = ab
    src = make_file(tmp_path, "grande.bin", CHUNK * 3 + 500)
    t, rt = await _shared_but_not_downloaded(a, b, src)
    blocks = await b.files.fetch_range(rt, 3, 4)   # solo queda 1 bloque (el último, corto)
    assert blocks == [src.read_bytes()[3 * CHUNK:]]
    assert t.status == "offered" and t.done == 0    # el emisor no lo da por descargado


async def test_stream_mp4_before_download(ab, tmp_path):  # noqa: F811
    a, b = ab
    src = tmp_path / "video.mp4"
    make_mp4(src)
    raw = src.read_bytes()
    assert raw.rfind(b"moov") > raw.find(b"mdat")   # índice al final
    t, rt = await _shared_but_not_downloaded(a, b, src)
    srv = StreamServer(b.files)
    await srv.start()
    path = srv.url(rt).split(str(srv.port), 1)[1]

    head, body = await http(srv.port, path, {"Range": "bytes=-2000"})
    assert head.startswith("HTTP/1.1 206") and body == raw[-2000:]
    assert f"Content-Range: bytes {len(raw) - 2000}-{len(raw) - 1}/{len(raw)}" in head
    head, body = await http(srv.port, path)
    assert head.startswith("HTTP/1.1 200") and "video/mp4" in head and body == raw

    # Un reproductor real (FFmpeg) lo abre y decodifica sin que se haya descargado
    def decode():
        with av.open(srv.url(rt)) as c:
            return sum(1 for _ in c.decode(video=0))
    assert await asyncio.get_running_loop().run_in_executor(None, decode) == 75

    # seguridad: otro Host (DNS rebinding) o sin el secreto → nada
    assert (await http(srv.port, path, host="evil.example:80"))[0].startswith("HTTP/1.1 403")
    assert (await http(srv.port, "/x" + path[33:]))[0].startswith("HTTP/1.1 404")
    assert (await http(srv.port, path, {"Range": "bytes=999999999-"}))[0].startswith("HTTP/1.1 416")
    await srv.close()


async def test_stream_waits_for_download(ab, tmp_path):  # noqa: F811
    """Lo que está justo delante del frente de descarga se espera (no se pide aparte)."""
    a, b = ab
    src = make_file(tmp_path, "peli.mkv", CHUNK * 2)
    t, rt = await _shared_but_not_downloaded(a, b, src)
    rt.status = "transferring"
    srv = StreamServer(b.files)
    calls = []
    orig = b.files.fetch_range
    b.files.fetch_range = lambda *x: calls.append(x) or orig(*x)
    task = asyncio.ensure_future(srv.chunk(rt, 0))
    await asyncio.sleep(0.4)
    assert not task.done() and calls == []
    open(rt.path + ".part", "wb").write(src.read_bytes()[:CHUNK])
    rt.done = CHUNK
    assert await asyncio.wait_for(task, 5) == src.read_bytes()[:CHUNK]
    assert calls == []

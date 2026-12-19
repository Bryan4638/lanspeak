import asyncio
import struct

import pytest

from app.core import protocol


async def _reader_with(data: bytes) -> asyncio.StreamReader:
    r = asyncio.StreamReader()
    r.feed_data(data)
    r.feed_eof()
    return r


async def test_frame_roundtrip():
    msg = {"t": "hello", "id": "abc", "nonce": b"\x00\x01", "n": 3}
    r = await _reader_with(protocol.encode_frame(msg) + protocol.encode_frame({"t": "ping"}))
    assert await protocol.read_frame(r) == msg
    assert (await protocol.read_frame(r))["t"] == "ping"


async def test_rejects_huge_frame():
    r = await _reader_with(struct.pack(">I", protocol.MAX_FRAME + 1))
    with pytest.raises(protocol.ProtocolError):
        await protocol.read_frame(r)


def test_rejects_untyped_message():
    with pytest.raises(protocol.ProtocolError):
        protocol.unpack(protocol.pack({"x": 1}))
    with pytest.raises(protocol.ProtocolError):
        protocol.unpack(b"\xc1garbage")

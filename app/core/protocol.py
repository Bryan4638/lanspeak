"""Formato de mensajes entre clientes.

Mensajes = diccionarios msgpack con un campo "t" (tipo). Sobre TCP se envían
con un prefijo de longitud de 4 bytes (big-endian).
"""

from __future__ import annotations

import asyncio
import struct
from typing import Any

import msgpack

MAX_FRAME = 16 * 1024 * 1024  # 16 MiB, protege contra frames absurdos
_HEADER = struct.Struct(">I")


class ProtocolError(Exception):
    pass


# Tipos de mensaje
HELLO = "hello"  # {t, v, id, name, nonce}
HELLO_ACK = "hello_ack"  # {t, v, id, name, nonce, sig}  firma del nonce recibido
AUTH = "auth"  # {t, sig}  firma del nonce del otro lado
PING = "ping"
PONG = "pong"
STATUS = "status"  # {t, status}
BYE = "bye"
PEERS = "peers"  # {t, list: [{id, port, addrs}]}  otros colegas con los que estoy conectado

# Chat (fase 2)
CHAT = "chat"  # {t, mid, ts, text, reply?: {mid, by, text}}
CHAT_ACK = "chat_ack"  # {t, mid}           entregado
CHAT_READ = "chat_read"  # {t, mids: [..]}  leído
TYPING = "typing"  # {t}
REACT = "react"  # {t, mid, emoji, on}  reacción a un mensaje del chat privado

# Salas (fase 4): ver app/core/rooms.py


def pack(msg: dict[str, Any]) -> bytes:
    return msgpack.packb(msg, use_bin_type=True)


def unpack(data: bytes) -> dict[str, Any]:
    try:
        msg = msgpack.unpackb(data, raw=False)
    except Exception as e:  # msgpack lanza varios tipos distintos
        raise ProtocolError(f"mensaje inválido: {e}") from e
    if not isinstance(msg, dict) or not isinstance(msg.get("t"), str):
        raise ProtocolError("mensaje sin tipo")
    return msg


def unpack_any(data: bytes) -> dict[str, Any]:
    """Como unpack() pero sin exigir campo "t" (cargas internas, operaciones...)."""
    try:
        msg = msgpack.unpackb(data, raw=False)
    except Exception as e:
        raise ProtocolError(f"carga inválida: {e}") from e
    if not isinstance(msg, dict):
        raise ProtocolError("carga no es un diccionario")
    return msg


def encode_frame(msg: dict[str, Any]) -> bytes:
    body = pack(msg)
    return _HEADER.pack(len(body)) + body


async def read_raw(reader: asyncio.StreamReader) -> bytes:
    header = await reader.readexactly(_HEADER.size)
    (length,) = _HEADER.unpack(header)
    if length > MAX_FRAME:
        raise ProtocolError(f"frame demasiado grande: {length}")
    return await reader.readexactly(length)


def write_raw(writer: asyncio.StreamWriter, body: bytes) -> None:
    writer.write(_HEADER.pack(len(body)) + body)


async def read_frame(reader: asyncio.StreamReader) -> dict[str, Any]:
    return unpack(await read_raw(reader))


async def write_frame(writer: asyncio.StreamWriter, msg: dict[str, Any]) -> None:
    writer.write(encode_frame(msg))
    await writer.drain()

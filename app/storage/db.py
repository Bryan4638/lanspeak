"""Almacenamiento local (SQLite): ajustes y peers conocidos."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS known_peers (
    peer_id    TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    address    TEXT,
    port       INTEGER,
    first_seen REAL NOT NULL,
    last_seen  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    mid       TEXT PRIMARY KEY,
    peer_id   TEXT NOT NULL,
    outgoing  INTEGER NOT NULL,      -- 1 = enviado por mí
    text      TEXT NOT NULL,
    ts        REAL NOT NULL,         -- epoch (hora del emisor)
    status    TEXT NOT NULL          -- pending | sent | delivered | read  (entrantes: received | read)
);
CREATE INDEX IF NOT EXISTS idx_messages_peer_ts ON messages(peer_id, ts);
CREATE TABLE IF NOT EXISTS room_ops (
    id  TEXT PRIMARY KEY,
    raw BLOB NOT NULL,
    sig BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS room_messages (
    mid         TEXT PRIMARY KEY,
    room_id     TEXT NOT NULL,
    sender_id   TEXT NOT NULL,
    sender_name TEXT NOT NULL,
    text        TEXT NOT NULL,
    ts          REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_room_messages ON room_messages(room_id, ts);
CREATE TABLE IF NOT EXISTS reactions (
    mid     TEXT NOT NULL,           -- mensaje (privado o de sala)
    peer_id TEXT NOT NULL,           -- quién reaccionó (yo incluido)
    emoji   TEXT NOT NULL,
    ts      REAL NOT NULL,
    PRIMARY KEY (mid, peer_id, emoji)
);
CREATE TABLE IF NOT EXISTS receipts (   -- confirmaciones por persona (privado y salas; archivos por fid)
    mid         TEXT NOT NULL,
    peer_id     TEXT NOT NULL,
    delivered   REAL,
    read        REAL,
    downloaded  REAL,
    PRIMARY KEY (mid, peer_id)
);
CREATE TABLE IF NOT EXISTS files (
    fid       TEXT PRIMARY KEY,
    peer_id   TEXT NOT NULL,     -- el otro extremo (en salas: quien lo envía, o "" si soy yo)
    room_id   TEXT,              -- NULL = chat privado
    outgoing  INTEGER NOT NULL,
    name      TEXT NOT NULL,
    size      INTEGER NOT NULL,
    path      TEXT,              -- origen (saliente) o destino final (entrante)
    status    TEXT NOT NULL,
    done      INTEGER NOT NULL DEFAULT 0,
    token     BLOB NOT NULL,
    key       BLOB NOT NULL,
    port      INTEGER NOT NULL DEFAULT 0,
    sha256    TEXT,
    ts        REAL NOT NULL,
    error     TEXT
);
"""


class Database:
    def __init__(self, path: Path) -> None:
        self.conn = sqlite3.connect(path)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """Columnas añadidas en versiones posteriores (bases de datos antiguas)."""
        for table in ("messages", "room_messages"):
            cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            if "fid" not in cols:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN fid TEXT")
        for table in ("messages", "room_messages"):  # respuesta: JSON {mid, by, text}
            cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            if "reply" not in cols:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN reply TEXT")
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(files)")}
        if "kind" not in cols:  # "" = archivo normal · "voice" = mensaje de voz
            self.conn.execute("ALTER TABLE files ADD COLUMN kind TEXT NOT NULL DEFAULT ''")
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(room_messages)")}
        if "seen" not in cols:  # recibidos: ya confirmé que los vi
            self.conn.execute("ALTER TABLE room_messages ADD COLUMN seen INTEGER NOT NULL DEFAULT 0")
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(messages)")}
        if "kind" not in cols:  # "" = texto/archivo · "poke" = toque
            self.conn.execute("ALTER TABLE messages ADD COLUMN kind TEXT NOT NULL DEFAULT ''")

    def close(self) -> None:
        self.conn.close()

    # settings
    def get(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()

    def items_with_prefix(self, prefix: str) -> list[tuple[str, str]]:
        esc = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return [(r[0], r[1]) for r in self.conn.execute(
            "SELECT key, value FROM settings WHERE key LIKE ? ESCAPE '\\'", (esc + "%",))]

    # peers
    def remember_peer(self, peer_id: str, name: str, address: str, port: int) -> None:
        now = time.time()
        self.conn.execute(
            "INSERT INTO known_peers(peer_id, name, address, port, first_seen, last_seen) "
            "VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(peer_id) DO UPDATE SET "
            "name=excluded.name, address=excluded.address, port=excluded.port, last_seen=excluded.last_seen",
            (peer_id, name, address, port, now, now),
        )
        self.conn.commit()

    # mensajes
    def add_message(self, mid: str, peer_id: str, outgoing: bool, text: str, ts: float, status: str,
                    fid: str | None = None, kind: str = "", reply: dict | None = None) -> bool:
        """Devuelve False si el mensaje ya existía (reenvío duplicado)."""
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO messages(mid, peer_id, outgoing, text, ts, status, fid, kind, reply) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mid, peer_id, int(outgoing), text, ts, status, fid, kind, json.dumps(reply) if reply else None),
        )
        self.conn.commit()
        return cur.rowcount == 1

    def set_message_status(self, mid: str, status: str, peer_id: str | None = None) -> bool:
        """Solo avanza el estado (pending < sent < delivered < read)."""
        order = {"pending": 0, "sent": 1, "received": 1, "delivered": 2, "read": 3}
        row = self.conn.execute("SELECT status, peer_id FROM messages WHERE mid=?", (mid,)).fetchone()
        if not row or (peer_id and row[1] != peer_id) or order.get(row[0], 0) >= order.get(status, 0):
            return False
        self.conn.execute("UPDATE messages SET status=? WHERE mid=?", (status, mid))
        self.conn.commit()
        return True

    def messages(self, peer_id: str, limit: int = 200) -> list[tuple]:
        rows = self.conn.execute(
            "SELECT mid, peer_id, outgoing, text, ts, status, fid, kind, reply FROM messages WHERE peer_id=? "
            "ORDER BY ts DESC, rowid DESC LIMIT ?",
            (peer_id, limit),
        ).fetchall()
        return rows[::-1]

    def pending_messages(self, peer_id: str) -> list[tuple]:
        return self.conn.execute(
            "SELECT mid, peer_id, outgoing, text, ts, status, fid, kind, reply FROM messages "
            "WHERE peer_id=? AND outgoing=1 AND status='pending' AND fid IS NULL AND kind='' ORDER BY ts",
            (peer_id,),
        ).fetchall()

    def message(self, mid: str) -> tuple | None:
        return self.conn.execute(
            "SELECT mid, peer_id, outgoing, text, ts, status, fid, kind, reply FROM messages WHERE mid=?", (mid,)
        ).fetchone()

    def unread_incoming(self, peer_id: str) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT mid FROM messages WHERE peer_id=? AND outgoing=0 AND status='received'", (peer_id,)
        )]

    def unread_counts(self) -> dict[str, int]:
        return dict(self.conn.execute(
            "SELECT peer_id, COUNT(*) FROM messages WHERE outgoing=0 AND status='received' GROUP BY peer_id"
        ).fetchall())

    def chat_peers(self) -> list[tuple[str, str]]:
        """Peers con los que hay historial (para mostrarlos aunque estén desconectados)."""
        return self.conn.execute(
            "SELECT k.peer_id, k.name FROM known_peers k WHERE EXISTS "
            "(SELECT 1 FROM messages m WHERE m.peer_id = k.peer_id)"
        ).fetchall()

    # salas
    def add_room_op(self, op_id: str, raw: bytes, sig: bytes) -> None:
        self.conn.execute("INSERT OR IGNORE INTO room_ops(id, raw, sig) VALUES(?, ?, ?)", (op_id, raw, sig))
        self.conn.commit()

    def room_ops(self) -> list[tuple[bytes, bytes]]:
        return self.conn.execute("SELECT raw, sig FROM room_ops").fetchall()

    def add_room_message(self, mid: str, room_id: str, sender_id: str, sender_name: str,
                         text: str, ts: float, fid: str | None = None, reply: dict | None = None) -> bool:
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO room_messages(mid, room_id, sender_id, sender_name, text, ts, fid, reply) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (mid, room_id, sender_id, sender_name, text, ts, fid, json.dumps(reply) if reply else None))
        self.conn.commit()
        return cur.rowcount == 1

    def room_messages(self, room_id: str, limit: int = 200) -> list[tuple]:
        rows = self.conn.execute(
            "SELECT mid, room_id, sender_id, sender_name, text, ts, fid, reply FROM room_messages WHERE room_id=? "
            "ORDER BY ts DESC, rowid DESC LIMIT ?", (room_id, limit)).fetchall()
        return rows[::-1]

    def room_message(self, mid: str) -> tuple | None:
        return self.conn.execute(
            "SELECT mid, room_id, sender_id, sender_name, text, ts, fid, reply FROM room_messages WHERE mid=?", (mid,)
        ).fetchone()

    def unseen_room_messages(self, room_id: str, me: str) -> list[tuple[str, str]]:
        """[(mid, autor)] recibidos en la sala que aún no he confirmado como vistos."""
        return [(r[0], r[1]) for r in self.conn.execute(
            "SELECT mid, sender_id FROM room_messages WHERE room_id=? AND sender_id!=? AND seen=0", (room_id, me))]

    def mark_room_seen(self, mids: list[str]) -> None:
        self.conn.executemany("UPDATE room_messages SET seen=1 WHERE mid=?", [(m,) for m in mids])
        self.conn.commit()

    # vaciar una conversación: solo mi copia (los demás conservan la suya)
    def clear_chat(self, peer_id: str) -> tuple[int, list[str]]:
        """Borra los mensajes con ese colega. Devuelve (cuántos, fids de los archivos que había)."""
        rows = self.conn.execute("SELECT mid, fid FROM messages WHERE peer_id=?", (peer_id,)).fetchall()
        self._forget_messages(rows)
        self.conn.execute("DELETE FROM messages WHERE peer_id=?", (peer_id,))
        self.conn.commit()
        return len(rows), [fid for _, fid in rows if fid]

    def clear_room_chat(self, room_id: str) -> tuple[int, list[str]]:
        """Borra los mensajes guardados de esa sala. Devuelve (cuántos, fids de sus archivos)."""
        rows = self.conn.execute("SELECT mid, fid FROM room_messages WHERE room_id=?", (room_id,)).fetchall()
        self._forget_messages(rows)
        self.conn.execute("DELETE FROM room_messages WHERE room_id=?", (room_id,))
        self.conn.commit()
        return len(rows), [fid for _, fid in rows if fid]

    def _forget_messages(self, rows: list[tuple]) -> None:
        """Reacciones y confirmaciones de esos mensajes (y de sus archivos)."""
        ids = [(i,) for i in {mid for mid, _ in rows} | {fid for _, fid in rows if fid}]
        self.conn.executemany("DELETE FROM reactions WHERE mid=?", ids)
        self.conn.executemany("DELETE FROM receipts WHERE mid=?", ids)

    def delete_file(self, fid: str) -> None:
        self.conn.execute("DELETE FROM files WHERE fid=?", (fid,))
        self.conn.commit()

    # confirmaciones (entregado / visto / descargado) por persona
    def expect_receipts(self, mid: str, peers: list[str]) -> None:
        """Destinatarios de un mensaje (para listar también a quien aún no lo recibió)."""
        self.conn.executemany("INSERT OR IGNORE INTO receipts(mid, peer_id) VALUES(?, ?)", [(mid, p) for p in peers])
        self.conn.commit()

    def set_receipt(self, mid: str, peer_id: str, what: str, ts: float) -> bool:
        """Anota la hora de delivered/read/downloaded (solo la primera vez). True si cambió."""
        assert what in ("delivered", "read", "downloaded")
        self.conn.execute("INSERT OR IGNORE INTO receipts(mid, peer_id) VALUES(?, ?)", (mid, peer_id))
        cur = self.conn.execute(f"UPDATE receipts SET {what}=? WHERE mid=? AND peer_id=? AND {what} IS NULL",
                                (ts, mid, peer_id))
        if what != "delivered":  # visto o descargado implica entregado
            self.conn.execute("UPDATE receipts SET delivered=? WHERE mid=? AND peer_id=? AND delivered IS NULL",
                              (ts, mid, peer_id))
        self.conn.commit()
        return cur.rowcount == 1

    def receipts(self, mid: str) -> list[dict]:
        return [{"peer_id": r[0], "delivered": r[1], "read": r[2], "downloaded": r[3]} for r in self.conn.execute(
            "SELECT peer_id, delivered, read, downloaded FROM receipts WHERE mid=? ORDER BY rowid", (mid,))]

    def receipt_counts(self, mid: str) -> tuple[int, int, int]:
        """(destinatarios, entregados, vistos)."""
        r = self.conn.execute("SELECT COUNT(*), COUNT(delivered), COUNT(read) FROM receipts WHERE mid=?",
                              (mid,)).fetchone()
        return r[0], r[1], r[2]

    def download_count(self, fid: str) -> int:
        return self.conn.execute("SELECT COUNT(downloaded) FROM receipts WHERE mid=?", (fid,)).fetchone()[0]

    # reacciones
    def set_reaction(self, mid: str, peer_id: str, emoji: str, on: bool, ts: float | None = None) -> bool:
        """Pone o quita una reacción. Devuelve True si cambió algo."""
        if on:
            cur = self.conn.execute("INSERT OR IGNORE INTO reactions(mid, peer_id, emoji, ts) VALUES(?, ?, ?, ?)",
                                    (mid, peer_id, emoji, ts or time.time()))
        else:
            cur = self.conn.execute("DELETE FROM reactions WHERE mid=? AND peer_id=? AND emoji=?", (mid, peer_id, emoji))
        self.conn.commit()
        return cur.rowcount == 1

    def reactions(self, mid: str) -> list[tuple[str, str]]:
        """[(emoji, peer_id)] en orden de llegada."""
        return self.conn.execute("SELECT emoji, peer_id FROM reactions WHERE mid=? ORDER BY ts", (mid,)).fetchall()

    # archivos
    FILE_COLS = ("fid", "peer_id", "room_id", "outgoing", "name", "size", "path", "status", "done",
                 "token", "key", "port", "sha256", "ts", "error", "kind")

    def save_file(self, row: dict) -> None:
        cols = ", ".join(self.FILE_COLS)
        marks = ", ".join("?" for _ in self.FILE_COLS)
        self.conn.execute(f"INSERT OR REPLACE INTO files({cols}) VALUES({marks})",
                          tuple(row.get(c) for c in self.FILE_COLS))
        self.conn.commit()

    def files(self) -> list[dict]:
        cur = self.conn.execute(f"SELECT {', '.join(self.FILE_COLS)} FROM files")
        return [dict(zip(self.FILE_COLS, r)) for r in cur.fetchall()]

    def touch_peer(self, peer_id: str, ts: float | None = None) -> None:
        """Hora de la última vez que se le vio conectado (al desconectarse)."""
        self.conn.execute("UPDATE known_peers SET last_seen=? WHERE peer_id=?", (ts or time.time(), peer_id))
        self.conn.commit()

    def last_seen(self, peer_id: str) -> float | None:
        row = self.conn.execute("SELECT last_seen FROM known_peers WHERE peer_id=?", (peer_id,)).fetchone()
        return row[0] if row else None

    def known_peers(self) -> list[tuple[str, str, str, int]]:
        return self.conn.execute(
            "SELECT peer_id, name, address, port FROM known_peers ORDER BY last_seen DESC"
        ).fetchall()

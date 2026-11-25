# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Utilidades de las pruebas de history: reloj fijo, fábrica de entradas y volcado de bytes crudos.
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from tdb_contracts import HistoryEntry

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)


def clock():
    return NOW


def make(**kw) -> HistoryEntry:
    base = {
        "ts": "2026-05-20T10:00:00Z",
        "connection_id": "local-mysql",
        "environment": "local",
        "text": "SELECT 1",
    }
    base.update(kw)
    return HistoryEntry(**base)


def raw_bytes(path: Path) -> bytes:
    out = b""
    for suffix in ("", "-wal", "-shm"):
        p = path.with_name(path.name + suffix)
        if p.exists():
            out += p.read_bytes()
    return out


def dump_tables(path: Path) -> str:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        parts: list[str] = []
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for row in conn.execute(f'SELECT * FROM "{name}"').fetchall():  # noqa: S608
                parts.append(repr(row))
        return "\n".join(parts)
    finally:
        conn.close()


def fts_terms(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE VIRTUAL TABLE temp.v USING fts5vocab('main', 'entries_fts', 'row')")
        return [r[0] for r in conn.execute("SELECT term FROM temp.v").fetchall()]
    finally:
        conn.close()

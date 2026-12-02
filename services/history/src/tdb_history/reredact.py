# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Vuelve a redactar el historial ya guardado con las reglas actuales y purga los restos en disco.
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from tdb_history.errors import HistoryError
from tdb_history.paths import default_path
from tdb_history.redact import redact_error, redact_text
from tdb_history.schema import SCHEMA_VERSION

TIMEOUT = 5.0


@dataclass(frozen=True)
class Report:
    path: Path
    exists: bool = True
    total: int = 0
    changed: int = 0
    text_changes: int = 0
    error_changes: int = 0
    applied: bool = False
    purged: bool = False
    quarantined: tuple[str, ...] = ()


def _connect(path: Path, mode: str, timeout: float) -> sqlite3.Connection:
    uri = f"{path.resolve().as_uri()}?mode={mode}"
    return sqlite3.connect(uri, uri=True, timeout=timeout, isolation_level=None)


def _pending(conn: sqlite3.Connection) -> tuple[int, list[tuple[str, str | None, int]], int, int]:
    """Total de entradas, filas que cambian y cuántas de ellas cambian en `text` y en `error`."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        raise HistoryError(f"esquema de historial no reconocido (v{version})")
    total, in_text, in_error = 0, 0, 0
    rows: list[tuple[str, str | None, int]] = []
    for entry_id, text, error in conn.execute("SELECT id, text, error FROM entries ORDER BY id"):
        total += 1
        new_text, secrets = redact_text(text)
        new_error, _ = redact_error(error, secrets)
        if new_text == text and new_error == error:
            continue
        in_text += new_text != text
        in_error += new_error != error
        rows.append((new_text, new_error, entry_id))
    return total, rows, in_text, in_error


def _apply(conn: sqlite3.Connection, rows: list[tuple[str, str | None, int]]) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany("UPDATE entries SET text = ?, error = ?, redacted = 1 WHERE id = ?", rows)
        # Los segmentos viejos del índice conservan los términos hasta reconstruirlo.
        conn.execute("INSERT INTO entries_fts(entries_fts) VALUES ('rebuild')")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def reredact(path: Path | None = None, *, apply: bool = False, timeout: float = TIMEOUT) -> Report:
    """Sin `apply` solo cuenta y abre en solo lectura. No poda, no crea ni aparta archivos."""
    path = Path(path) if path is not None else default_path()
    quarantined = tuple(sorted(p.name for p in path.parent.glob(f"{path.name}.corrupt-*")))
    if not path.is_file():
        return Report(path, exists=False, quarantined=quarantined)
    try:
        conn = _connect(path, "rw" if apply else "ro", timeout)
        try:
            if apply:
                # Sin esto el texto viejo queda legible en el espacio liberado de cada página.
                conn.execute("PRAGMA secure_delete = ON")
            total, rows, in_text, in_error = _pending(conn)
            purged = False
            if apply:
                _apply(conn, rows)
                busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
                purged = busy == 0
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise HistoryError(f"no se pudo procesar el historial: {exc}") from exc
    return Report(
        path,
        total=total,
        changed=len(rows),
        text_changes=in_text,
        error_changes=in_error,
        applied=apply,
        purged=purged,
        quarantined=quarantined,
    )

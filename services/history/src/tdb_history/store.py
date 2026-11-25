# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# HistoryStore: historial y auditoría de ejecuciones en SQLite (WAL, FTS5, redacción, retención).
from __future__ import annotations

import json
import os
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from tdb_history import _paths

_paths.setup()

from tdb_contracts import (  # noqa: E402
    Action,
    HistoryEntry,
    HistoryOutcome,
    Risk,
    StatementKind,
)

from tdb_history import query as _query  # noqa: E402
from tdb_history.errors import HistoryError  # noqa: E402
from tdb_history.paths import default_path  # noqa: E402
from tdb_history.redact import redact_error, redact_text  # noqa: E402
from tdb_history.schema import COLUMNS, DDL, SCHEMA_VERSION  # noqa: E402

PRUNE_EVERY = 500
_CORRUPT_CODES = (11, 26)


def _clean(s: str) -> str:
    return s.replace("\x00", "�").encode("utf-8", "replace").decode("utf-8")


def _is_corrupt(exc: sqlite3.Error) -> bool:
    return (getattr(exc, "sqlite_errorcode", 0) or 0) & 0xFF in _CORRUPT_CODES


def _now() -> datetime:
    return datetime.now(UTC)


class _CorruptError(Exception):
    pass


class HistoryStore:
    def __init__(
        self,
        path: Path | None = None,
        *,
        retention_days: int = 90,
        max_entries: int = 100_000,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if retention_days < 0 or max_entries < 0:
            raise ValueError("retention_days y max_entries deben ser >= 0 (0 = sin límite)")
        self._explicit = path is not None
        self._path = Path(path) if path is not None else default_path()
        self._retention_days = retention_days
        self._max_entries = max_entries
        self._clock = clock or _now
        self._wlock = threading.RLock()
        self._reg_lock = threading.Lock()
        self._local = threading.local()
        self._conns: list[sqlite3.Connection] = []
        self._closed = False
        self._since_prune = 0
        self._prepare_dir()
        self._init_db()
        try:
            self.prune()
        except BaseException:
            self.close()
            raise

    @property
    def path(self) -> Path:
        return self._path

    def __enter__(self) -> HistoryStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _prepare_dir(self) -> None:
        d = self._path.parent
        try:
            created = not d.exists()
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
            if created or not self._explicit:
                os.chmod(d, 0o700)
            fd = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o600)
            os.close(fd)
            os.chmod(self._path, 0o600)
        except OSError as exc:
            raise HistoryError(f"no se puede preparar el historial: {exc.strerror}") from exc

    def _secure_files(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            p = self._path.with_name(self._path.name + suffix)
            try:
                if p.exists() and (p.stat().st_mode & 0o777) != 0o600:
                    os.chmod(p, 0o600)
            except OSError:
                pass

    def _new_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self._path, timeout=5.0, isolation_level=None, check_same_thread=False
        )
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA secure_delete = ON")
        except sqlite3.Error:
            conn.close()
            raise
        return conn

    def _init_db(self) -> None:
        try:
            self._migrate()
        except (sqlite3.Error, _CorruptError) as exc:
            if isinstance(exc, sqlite3.Error) and not _is_corrupt(exc):
                raise HistoryError(f"no se puede abrir el historial: {exc}") from exc
            self._quarantine()
            try:
                self._migrate()
            except sqlite3.Error as exc2:
                raise HistoryError(f"no se puede recrear el historial: {exc2}") from exc2
        self._secure_files()

    def _migrate(self) -> None:
        conn = self._new_conn()
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise HistoryError(f"esquema de historial futuro (v{version})")
            if version == 0:
                conn.executescript(DDL)
            conn.execute("SELECT count(*) FROM entries").fetchone()
            check = conn.execute("PRAGMA quick_check(1)").fetchone()
            if check is None or check[0] != "ok":
                raise _CorruptError
        finally:
            conn.close()

    def _quarantine(self) -> None:
        stamp = self._clock().astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        base = self._path.with_name(f"{self._path.name}.corrupt-{stamp}")
        n = 0
        while any(
            base.with_name(base.name + (f"-{n}" if n else "") + s).exists()
            for s in ("", "-wal", "-shm")
        ):
            n += 1
        target = base.with_name(base.name + (f"-{n}" if n else ""))
        try:
            for suffix in ("", "-wal", "-shm"):
                src = self._path.with_name(self._path.name + suffix)
                if src.exists():
                    os.replace(src, target.with_name(target.name + suffix))
            fd = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o600)
            os.close(fd)
        except OSError as exc:
            raise HistoryError(f"historial corrupto y no se pudo apartar: {exc.strerror}") from exc

    def _conn(self) -> sqlite3.Connection:
        if self._closed:
            raise HistoryError("el historial está cerrado")
        conn = getattr(self._local, "conn", None)
        if conn is None:
            try:
                conn = self._new_conn()
            except sqlite3.Error as exc:
                raise HistoryError(f"no se puede abrir el historial: {exc}") from exc
            with self._reg_lock:
                if self._closed:
                    conn.close()
                    raise HistoryError("el historial está cerrado")
                self._conns.append(conn)
            self._local.conn = conn
        return conn

    def close(self) -> None:
        with self._reg_lock:
            if self._closed:
                return
            self._closed = True
            conns, self._conns = self._conns, []
        with self._wlock:
            for c in conns:
                try:
                    c.close()
                except sqlite3.Error:
                    pass

    def record(self, entry: HistoryEntry) -> int:
        if not isinstance(entry, HistoryEntry):
            raise TypeError("se esperaba un HistoryEntry")
        clean_text = _clean(entry.text)
        text, secrets = redact_text(clean_text)
        error, err_changed = redact_error(
            None if entry.error is None else _clean(entry.error), secrets
        )
        redacted = entry.redacted or text != clean_text or err_changed
        row = (
            entry.ts,
            _query.ts_key(entry.ts),
            entry.connection_id,
            entry.environment,
            text,
            StatementKind(entry.kind).value,
            HistoryOutcome(entry.outcome).value,
            Action(entry.action).value,
            json.dumps([Risk(r).value for r in entry.risks]),
            json.dumps(list(entry.tables), ensure_ascii=False),
            int(entry.confirmed),
            int(redacted),
            entry.rows_affected,
            entry.elapsed,
            error,
        )
        with self._wlock:
            conn = self._conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    cur = conn.execute(
                        "INSERT INTO entries (ts, ts_key, connection_id, environment, text, kind,"
                        ' outcome, action, risks, "tables", confirmed, redacted, rows_affected,'
                        " elapsed, error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        row,
                    )
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                new_id = int(cur.lastrowid or 0)
                if self._since_prune % 100 == 0:
                    self._secure_files()
                self._since_prune += 1
                if self._since_prune >= PRUNE_EVERY:
                    self._prune_locked(conn)
            except sqlite3.Error as exc:
                raise HistoryError(f"no se pudo registrar: {exc}") from exc
        return new_id

    def _where(self, query: str | None, filters: dict[str, Any]) -> tuple[str, list[Any]]:
        return _query.build_where(query=query, **filters)

    def search(
        self,
        query: str | None = None,
        *,
        connection_id: str | None = None,
        environment: str | None = None,
        outcome: HistoryOutcome | None = None,
        kind: StatementKind | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[HistoryEntry]:
        if limit < 0 or offset < 0:
            raise ValueError("limit y offset deben ser >= 0")
        where, params = self._where(
            query,
            {
                "connection_id": connection_id,
                "environment": environment,
                "outcome": outcome,
                "kind": kind,
                "since": since,
                "until": until,
            },
        )
        order = " ORDER BY e.ts_key DESC, e.id DESC LIMIT ? OFFSET ?"
        sql = f"SELECT {COLUMNS} FROM entries e{where}{order}"  # noqa: S608
        rows = self._fetch(sql, [*params, limit, offset])
        return [self._entry(r) for r in rows]

    def get(self, entry_id: int) -> HistoryEntry | None:
        rows = self._fetch(f"SELECT {COLUMNS} FROM entries e WHERE e.id = ?", [entry_id])  # noqa: S608
        return self._entry(rows[0]) if rows else None

    def count(
        self,
        query: str | None = None,
        *,
        connection_id: str | None = None,
        environment: str | None = None,
        outcome: HistoryOutcome | None = None,
        kind: StatementKind | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> int:
        where, params = self._where(
            query,
            {
                "connection_id": connection_id,
                "environment": environment,
                "outcome": outcome,
                "kind": kind,
                "since": since,
                "until": until,
            },
        )
        sql = f"SELECT count(*) FROM entries e{where}"  # noqa: S608
        return int(self._fetch(sql, params)[0][0])

    def _fetch(self, sql: str, params: list[Any]) -> list[tuple[Any, ...]]:
        conn = self._conn()
        try:
            return conn.execute(sql, params).fetchall()
        except sqlite3.Error as exc:
            raise HistoryError(f"consulta fallida: {exc}") from exc

    @staticmethod
    def _entry(r: tuple[Any, ...]) -> HistoryEntry:
        try:
            return HistoryEntry(
                id=r[0],
                ts=r[1],
                connection_id=r[2],
                environment=r[3],
                text=r[4],
                kind=StatementKind(r[5]),
                outcome=HistoryOutcome(r[6]),
                action=Action(r[7]),
                risks=tuple(Risk(x) for x in json.loads(r[8])),
                tables=tuple(json.loads(r[9])),
                confirmed=bool(r[10]),
                redacted=bool(r[11]),
                rows_affected=r[12],
                elapsed=r[13],
                error=r[14],
            )
        except (ValueError, TypeError) as exc:
            raise HistoryError("fila de historial inválida") from exc

    def prune(self) -> int:
        with self._wlock:
            try:
                return self._prune_locked(self._conn())
            except sqlite3.Error as exc:
                raise HistoryError(f"no se pudo podar: {exc}") from exc

    def _prune_locked(self, conn: sqlite3.Connection) -> int:
        self._since_prune = 0
        deleted = 0
        conn.execute("BEGIN IMMEDIATE")
        try:
            if self._retention_days:
                clock = self._clock()
                cutoff = _query.dt_key(clock - timedelta(days=self._retention_days))
                deleted += conn.execute("DELETE FROM entries WHERE ts_key < ?", (cutoff,)).rowcount
            if self._max_entries:
                n = conn.execute("SELECT count(*) FROM entries").fetchone()[0]
                if n > self._max_entries:
                    deleted += conn.execute(
                        "DELETE FROM entries WHERE id IN (SELECT id FROM entries "
                        "ORDER BY ts_key ASC, id ASC LIMIT ?)",
                        (n - self._max_entries,),
                    ).rowcount
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return deleted

    def clear(self) -> int:
        with self._wlock:
            conn = self._conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    n = conn.execute("DELETE FROM entries").rowcount
                    conn.execute("INSERT INTO entries_fts(entries_fts) VALUES ('delete-all')")
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
            except sqlite3.Error as exc:
                raise HistoryError(f"no se pudo vaciar: {exc}") from exc
            self._since_prune = 0
            return int(n)

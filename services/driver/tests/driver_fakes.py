# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Dobles de prueba del servicio driver: servidores y conexiones DB-API falsas, sin red.
from __future__ import annotations

import re
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import psycopg
import pymysql
from psycopg import errors as pg_errors
from psycopg.adapt import AdaptersMap
from psycopg.pq import TransactionStatus
from pymysql.constants import FIELD_TYPE
from tdb_contracts import SCHEMA_VERSION, Connection

PASSWORD = "S3cr3t-Pw-XYZ"  # noqa: S105
WAIT = 1.5


def make_conn(engine: str = "mysql", **over: Any) -> Connection:
    data: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id": "demo",
        "name": "Demo",
        "engine": engine,
        "host": "db.internal",
        "port": 5432 if engine == "postgresql" else 3306,
        "user": "app",
        "environment": "develop",
    }
    data.update(over)
    return Connection.from_dict(data)


class Result:
    def __init__(
        self,
        cols: list[tuple[str, int, str]] | None = None,
        rows: list[tuple[Any, ...]] | None = None,
        rowcount: int = -1,
        warnings: list[Any] | None = None,
    ) -> None:
        self.cols = cols or []
        self.rows = rows or []
        self.rowcount = rowcount
        self.warnings = warnings or []


def table(n: int) -> Result:
    cols = [("id", FIELD_TYPE.LONG, "int4"), ("name", FIELD_TYPE.VAR_STRING, "text")]
    return Result(cols, [(i, f"n{i}") for i in range(n)])


class Seq:
    """Resultados consecutivos para un mismo texto: cada ejecución consume el siguiente."""

    def __init__(self, *items: Any) -> None:
        self.items = list(items)


class Hold:
    """Bloquea la ejecución hasta que se libere o se cancele; luego lanza `error`."""

    def __init__(self, error: BaseException | None = None, soft: Result | None = None) -> None:
        self.soft = soft
        self.started = threading.Event()
        self.release = threading.Event()
        self.interrupted = False
        self.error = error


class _Server:
    def __init__(self) -> None:
        self.script: dict[str, Any] = {}
        self.log: list[tuple[int, str, Any]] = []
        self.fetch_sizes: list[int] = []
        self.wire: list[str] = []
        self.flights = 0
        self.connections: list[Any] = []
        self.connect_kwargs: list[dict[str, Any]] = []
        self.connect_error: BaseException | None = None
        self.next_id = 4242
        self.multi: set[str] = set()
        self.piped_log: list[tuple[str, bool]] = []
        self.executed: list[str] = []

    def on(self, text: str, result: Any) -> None:
        self.script[text] = result

    def queries(self) -> list[str]:
        return [q for _, q, _ in self.log]

    def lookup(self, text: str) -> Any:
        res = self.script.get(text, Result())
        if isinstance(res, Seq):
            return res.items.pop(0) if len(res.items) > 1 else res.items[0]
        return res


class FakeMyCursor:
    def __init__(self, conn: FakeMyConn, cls: Any) -> None:
        self.conn = conn
        self.cls = cls
        self.description: Any = None
        self.rowcount = -1
        self._rows: list[tuple[Any, ...]] = []
        self._pos = 0
        self.closed = False

    def execute(self, query: str, args: Any = None) -> int:
        srv = self.conn.server
        srv.log.append((self.conn.id, query, args))
        if query.startswith("KILL QUERY "):
            target = int(query.rsplit(" ", 1)[1])
            for c in srv.connections:
                if c.id == target and c.hold is not None:
                    c.hold.interrupted = c.hold.soft is None
                    c.hold.release.set()
            return 0
        res = srv.lookup(query)
        if isinstance(res, Hold):
            self.conn.hold = res
            res.started.set()
            res.release.wait(WAIT)
            self.conn.hold = None
            if res.interrupted:
                raise pymysql.err.OperationalError(1317, "Query execution was interrupted")
            if res.error is not None:
                raise res.error
            res = res.soft or Result()
        if isinstance(res, BaseException):
            raise res
        self.description = (
            tuple((n, t, None, None, None, None, None) for n, t, _ in res.cols) or None
        )
        self.rowcount = -1 if res.cols else res.rowcount
        self.warning_count = len(res.warnings)
        self.conn.last_warnings = list(res.warnings)
        self._rows, self._pos = list(res.rows), 0
        return self.rowcount

    def fetchmany(self, size: int | None = None) -> list[tuple[Any, ...]]:
        self.conn.server.fetch_sizes.append(size or 1)
        out = self._rows[self._pos : self._pos + (size or 1)]
        self._pos += len(out)
        return out

    def fetchall(self) -> list[tuple[Any, ...]]:
        out = self._rows[self._pos :]
        self._pos = len(self._rows)
        return out

    def close(self) -> None:
        self.closed = True


class FakeMyConn:
    def __init__(self, server: FakeMySqlServer, conn_id: int) -> None:
        self.server = server
        self.id = conn_id
        self.hold: Hold | None = None
        self.server_status = 0
        self.db: str | None = None
        self.closed = False
        self.cursors: list[FakeMyCursor] = []
        self.last_warnings: list[Any] = []

    def show_warnings(self) -> list[Any]:
        self.server.log.append((self.id, "SHOW WARNINGS", None))
        return list(self.last_warnings)

    def thread_id(self) -> int:
        return self.id

    def select_db(self, name: str) -> None:
        self.server.log.append((self.id, "SELECT_DB", name))
        if self.server.select_db_error is not None:
            raise self.server.select_db_error
        self.db = name

    def get_server_info(self) -> str:
        return "8.0.36-fake"

    def cursor(self, cursor: Any = None) -> FakeMyCursor:
        cur = FakeMyCursor(self, cursor)
        self.cursors.append(cur)
        return cur

    def begin(self) -> None:
        self.server.log.append((self.id, "BEGIN", None))
        self.server_status |= 1

    def commit(self) -> None:
        self.server.log.append((self.id, "COMMIT", None))
        self.server_status &= ~1

    def rollback(self) -> None:
        self.server.log.append((self.id, "ROLLBACK", None))
        self.server_status &= ~1

    def ping(self, reconnect: bool = False) -> None:
        self.server.log.append((self.id, "PING", None))
        if self.closed:
            raise pymysql.err.Error("Already closed")

    def close(self) -> None:
        self.closed = True


class FakeMySqlServer(_Server):
    select_db_error: BaseException | None = None

    def connect(self, **kw: Any) -> FakeMyConn:
        self.connect_kwargs.append(kw)
        if self.connect_error is not None:
            raise self.connect_error
        conn = FakeMyConn(self, self.next_id)
        conn.db = kw.get("database")
        self.next_id += 1
        self.connections.append(conn)
        return conn


class FakeColumn:
    def __init__(self, name: str, type_display: str) -> None:
        self.name = name
        self.type_display = type_display


class _Info:
    def __init__(self, dbname: str | None = None) -> None:
        self.dbname = dbname
        self.transaction_status = TransactionStatus.IDLE
        self.server_version = 160002
        self.read_only = False

    def parameter_status(self, name: str) -> str | None:
        return (
            ("on" if self.read_only else "off") if name == "default_transaction_read_only" else None
        )


class FakePgCursor:
    def __init__(self, conn: FakePgConn, name: str | None) -> None:
        self.conn = conn
        self.name = name
        self.description: Any = None
        self.rowcount = -1
        self._rows: list[tuple[Any, ...]] = []
        self._pos = 0
        self.closed = False

    def execute(self, query: str, params: Any = None, **_: Any) -> FakePgCursor:
        conn, srv = self.conn, self.conn.server
        conn._send()
        srv.wire.append(query)
        srv.log.append((conn.id, query, params))
        srv.piped_log.append((query, conn.piped))
        if conn.piped and query in srv.multi:
            self._fail(
                conn,
                pg_errors.SyntaxError("cannot insert multiple commands into a prepared statement"),
            )
        srv.executed.append(query)
        if self.name is not None and conn.info.transaction_status == TransactionStatus.IDLE:
            raise pg_errors.NoActiveSqlTransaction("DECLARE CURSOR can only be used in transaction")
        if conn.info.transaction_status == TransactionStatus.IDLE and not conn.autocommit:
            conn.info.transaction_status = TransactionStatus.INTRANS
        res = srv.lookup(query)
        if isinstance(res, Hold):
            conn.hold = res
            res.started.set()
            res.release.wait(WAIT)
            conn.hold = None
            if res.interrupted:
                self._fail(conn, pg_errors.QueryCanceled("canceling statement due to user request"))
            if res.error is not None:
                self._fail(conn, res.error)
            res = res.soft or Result()
        if isinstance(res, BaseException):
            self._fail(conn, res)
        cols = [FakeColumn(n, d) for n, _, d in res.cols]
        self.description = cols or None
        self.rowcount = -1 if self.name else res.rowcount
        self._rows, self._pos = list(res.rows), 0
        for sev, msg in res.warnings:
            for handler in conn.notice_handlers:
                handler(
                    SimpleNamespace(severity=sev, severity_nonlocalized=sev, message_primary=msg)
                )
        return self

    @staticmethod
    def _fail(conn: FakePgConn, exc: BaseException) -> None:
        if conn.info.transaction_status == TransactionStatus.INTRANS:
            conn.info.transaction_status = TransactionStatus.INERROR
        if isinstance(exc, psycopg.OperationalError) and exc.sqlstate in (None, "57P01"):
            conn.broken = True
        raise exc

    def fetchmany(self, size: int | None = None) -> list[tuple[Any, ...]]:
        if self.description is None:
            raise psycopg.ProgrammingError("no result to fetch")
        self.conn.server.fetch_sizes.append(size or 1)
        out = self._rows[self._pos : self._pos + (size or 1)]
        self._pos += len(out)
        return out

    def fetchall(self) -> list[tuple[Any, ...]]:
        self.conn._flush()
        out = self._rows[self._pos :]
        self._pos = len(self._rows)
        return out

    def close(self) -> None:
        self.closed = True


class FakePgConn:
    def __init__(
        self, server: FakePgServer, conn_id: int, autocommit: bool, dbname: str | None = None
    ) -> None:
        self.server = server
        self.id = conn_id
        self.autocommit = autocommit
        self.info = _Info(dbname)
        self.hold: Hold | None = None
        self.closed = False
        self.broken = False
        self.cancel_calls = 0
        self.portals: dict[str, FakePgCursor] = {}
        self.piped = False
        self.used = False
        self.queued = 0
        self.notice_handlers: list[Any] = []
        self.adapters = AdaptersMap(psycopg.adapters)

    @contextmanager
    def transaction(self) -> Any:
        self.server.log.append((self.id, "SAVEPOINT", None))
        before = self.info.transaction_status
        try:
            yield
        finally:
            self.info.transaction_status = before

    def add_notice_handler(self, handler: Any) -> None:
        self.notice_handlers.append(handler)

    def cursor(self, name: str | None = None) -> FakePgCursor:
        return FakePgCursor(self, name)

    @contextmanager
    def pipeline(self) -> Any:
        self.piped, self.used = True, False
        try:
            yield
        finally:
            self.piped = False
            if self.used:
                self.server.flights += 1
            self.queued = 0

    def _send(self) -> None:
        if self.piped:
            self.queued += 1
            self.used = True
        else:
            self.server.flights += 1

    def _flush(self) -> None:
        if self.piped and self.queued:
            self.server.flights += 1
            self.queued = 0

    def execute(self, query: str, params: Any = None, **_: Any) -> FakePgCursor:
        srv = self.server
        text = query.strip()
        if text.upper() == "BEGIN":
            self._send()
            srv.wire.append(text)
            srv.log.append((self.id, query, params))
            self.info.transaction_status = TransactionStatus.INTRANS
            return FakePgCursor(self, None)
        if text.upper() == "COMMIT":
            self._send()
            self.commit()
            self.portals.clear()
            return FakePgCursor(self, None)
        declare = re.match(r"DECLARE (\S+) NO SCROLL CURSOR WITHOUT HOLD FOR (.*)\Z", text, re.S)
        if declare:
            portal = FakePgCursor(self, declare.group(1))
            portal.execute(declare.group(2), params)
            self.portals[declare.group(1)] = portal
            return portal
        fetch = re.match(r"FETCH FORWARD (\d+) FROM (\S+)\Z", text)
        if fetch:
            self._send()
            srv.wire.append(text)
            srv.fetch_sizes.append(int(fetch.group(1)))
            portal = self.portals[fetch.group(2)]
            out = FakePgCursor(self, None)
            out.description = portal.description
            out._rows = portal._rows[portal._pos : portal._pos + int(fetch.group(1))]
            portal._pos += len(out._rows)
            return out
        close = re.match(r"CLOSE (\S+)\Z", text)
        if close:
            self._send()
            srv.wire.append(text)
            self.portals.pop(close.group(1), None)
            return FakePgCursor(self, None)
        return self.cursor().execute(query, params)

    def commit(self) -> None:
        self.server.log.append((self.id, "COMMIT", None))
        self.info.transaction_status = TransactionStatus.IDLE

    def rollback(self) -> None:
        self.server.log.append((self.id, "ROLLBACK", None))
        self.info.transaction_status = TransactionStatus.IDLE

    def cancel_safe(self, *, timeout: float | None = None) -> None:
        self.cancel_calls += 1
        if self.server.cancel_error is not None:
            raise self.server.cancel_error
        if self.hold is not None:
            self.hold.interrupted = self.hold.soft is None
            self.hold.release.set()

    def close(self) -> None:
        self.closed = True


class FakePgServer(_Server):
    def __init__(self) -> None:
        super().__init__()
        self.cancel_error: BaseException | None = None

    def connect(self, **kw: Any) -> FakePgConn:
        self.connect_kwargs.append(kw)
        if self.connect_error is not None:
            raise self.connect_error
        conn = FakePgConn(self, self.next_id, kw["autocommit"], kw.get("database"))
        conn.info.read_only = bool(kw.get("read_only"))
        self.next_id += 1
        self.connections.append(conn)
        return conn

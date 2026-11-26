# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Driver MySQL/MariaDB sobre PyMySQL: cursor SSCursor y cancelación con KILL QUERY.
from __future__ import annotations

import logging
import re
import ssl
from collections.abc import Sequence
from typing import Any

import pymysql
from pymysql.constants import CLIENT, FIELD_TYPE, SERVER_STATUS
from pymysql.cursors import SSCursor
from tdb_contracts import MAX_WARNINGS, Column, SchemaSnapshot, Statement

from tdb_driver.base import LOST_PREFIX, Driver
from tdb_driver.cursor import DatabaseSwitch
from tdb_driver.errors import (
    CancelFailed,
    ConnectError,
    ConnectionLost,
    DriverError,
    QueryCancelled,
    QueryError,
)
from tdb_driver.identifiers import quote_mysql
from tdb_driver.schema import TableDetail, build_mysql_snapshot, build_mysql_table, text
from tdb_driver.tls import mysql_context

log = logging.getLogger("tdb_driver")

ER_QUERY_INTERRUPTED = 1317
LOST_CODES = frozenset({2006, 2013, 2055})
DRAIN_CHUNK = 1000
TYPE_NAMES = {v: k for k, v in vars(FIELD_TYPE).items() if k.isupper() and isinstance(v, int)}


_BLANK = r"\s+|(?:#|--(?=\s|\Z))[^\n]*"
_USE_WORD = r"use(?![\w$])"
# Dos lecturas de `/*!...*/`: como comentario y como código que el servidor sí ejecuta.
_LEADING_USE = (
    re.compile(rf"(?:{_BLANK}|/\*.*?\*/)*+{_USE_WORD}", re.I | re.S),
    re.compile(rf"(?:{_BLANK}|/\*M?!\d*|\*/|/\*(?!M?!).*?\*/)*+{_USE_WORD}", re.I | re.S),
)


def is_use_statement(sql: str) -> bool:
    """La sentencia puede ser un USE. Ante la duda es True: solo cuesta preguntar la base."""
    return any(pattern.match(sql) for pattern in _LEADING_USE)


def _split(exc: BaseException) -> tuple[int | None, str]:
    args = exc.args
    if len(args) >= 2 and isinstance(args[0], int):
        return args[0], str(args[1])
    return None, str(args[0]) if args else str(exc)


def _t(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def type_name(code: Any) -> str:
    return TYPE_NAMES.get(code, f"TYPE_{code}")


class _MySqlRaw:
    prime = False

    def __init__(self, driver: MySqlDriver, cur: Any, drain_limit: int) -> None:
        self._driver = driver
        self._cur = cur
        self._drain_limit = drain_limit
        self._closed = False
        self._drained = False
        desc = cur.description
        self.columns = tuple(Column(str(d[0]), type_name(d[1])) for d in desc) if desc else ()
        count = cur.rowcount
        known = not self.columns and isinstance(count, int) and count >= 0
        self.rowcount: int | None = count if known else None
        self._drained = not self.columns
        self.warnings: tuple[str, ...] = ()
        self.database_switch: DatabaseSwitch | None = None

    def fetchmany(self, n: int) -> Sequence[Sequence[Any]]:
        rows = self._cur.fetchmany(n)
        if len(rows) < n:
            self._drained = True
        return rows

    def abandon(self) -> None:
        self._closed = True
        result = getattr(self._cur, "_result", None)
        if result is not None:
            result.unbuffered_active = False

    def _drain(self) -> bool:
        budget = self._drain_limit + 1
        chunk = min(self._drain_limit, DRAIN_CHUNK)
        try:
            while budget > 0:
                ask = min(chunk, budget)
                if len(self._cur.fetchmany(ask)) < ask:
                    return True
                budget -= ask
        except Exception:  # noqa: BLE001
            log.debug("fallo al drenar el resultado", exc_info=True)
        return False

    def close(self, *, abort: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        if abort and not self._drained and not self._drain():
            try:
                self._driver._send_cancel()
            except Exception:  # noqa: BLE001
                log.debug("no se pudo cancelar al cerrar el cursor", exc_info=True)
        try:
            self._cur.close()
        except pymysql.err.MySQLError:
            log.debug("el servidor cortó el resultado al cerrar", exc_info=True)


class MySqlDriver(Driver):
    SQL_DATABASES = "SHOW DATABASES"
    SQL_TABLES = (
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = COALESCE(%s, DATABASE()) AND table_type <> 'VIEW' "
        "ORDER BY table_name"
    )
    SQL_VIEWS = (
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = COALESCE(%s, DATABASE()) AND table_type = 'VIEW' "
        "ORDER BY table_name"
    )
    SQL_COLUMNS = (
        "SELECT column_name, column_type FROM information_schema.columns "
        "WHERE table_schema = COALESCE(%s, DATABASE()) AND table_name = %s "
        "ORDER BY ordinal_position"
    )

    SQL_SCHEMA_NAME = (
        "SELECT schema_name FROM information_schema.schemata "
        "WHERE schema_name = COALESCE(%s, DATABASE())"
    )
    SQL_SCHEMA_TABLES = (
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = %s AND table_type IN ('BASE TABLE', 'SYSTEM VERSIONED') "
        "ORDER BY table_name"
    )
    SQL_SCHEMA_COLUMNS = (
        "SELECT table_name, column_name, ordinal_position, column_type, is_nullable, "
        "column_default, extra, generation_expression FROM information_schema.columns "
        "WHERE table_schema = %s ORDER BY table_name, ordinal_position"
    )
    _SQL_STATISTICS = (
        "SELECT table_name, index_name, non_unique, seq_in_index, column_name, {expr} "
        "FROM information_schema.statistics WHERE table_schema = %s "
        "ORDER BY table_name, index_name, seq_in_index"
    )
    SQL_SCHEMA_INDEXES = _SQL_STATISTICS.format(expr="expression")
    SQL_SCHEMA_INDEXES_NO_EXPR = _SQL_STATISTICS.format(expr="NULL")
    SQL_SCHEMA_FKS = (
        "SELECT k.table_name, k.constraint_name, k.ordinal_position, k.column_name, "
        "k.referenced_table_schema, k.referenced_table_name, k.referenced_column_name, "
        "r.delete_rule, r.update_rule FROM information_schema.key_column_usage k "
        "JOIN information_schema.referential_constraints r "
        "ON r.constraint_schema = k.constraint_schema AND r.constraint_name = k.constraint_name "
        "AND r.table_name = k.table_name "
        "WHERE k.table_schema = %s AND k.referenced_table_name IS NOT NULL "
        "ORDER BY k.table_name, k.constraint_name, k.ordinal_position"
    )

    SQL_TABLE_NAME = (
        "SELECT table_schema, table_name, table_type FROM information_schema.tables "
        "WHERE table_schema = COALESCE(%s, DATABASE()) AND table_name = %s"
    )
    SQL_TABLE_COLUMNS = (
        "SELECT table_name, column_name, ordinal_position, column_type, is_nullable, "
        "column_default, extra, generation_expression FROM information_schema.columns "
        "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position"
    )
    _SQL_TABLE_STATISTICS = (
        "SELECT table_name, index_name, non_unique, seq_in_index, column_name, {expr} "
        "FROM information_schema.statistics WHERE table_schema = %s AND table_name = %s "
        "ORDER BY index_name, seq_in_index"
    )
    SQL_TABLE_INDEXES = _SQL_TABLE_STATISTICS.format(expr="expression")
    SQL_TABLE_INDEXES_NO_EXPR = _SQL_TABLE_STATISTICS.format(expr="NULL")
    SQL_TABLE_FKS = SQL_SCHEMA_FKS.replace(
        "WHERE k.table_schema = %s AND", "WHERE k.table_schema = %s AND k.table_name = %s AND"
    )

    _thread_id: int
    _ZERO_ROWS_NEEDS_COUNT = True

    def _default_factory(self, **kw: Any) -> Any:
        spec = kw.get("tls")
        tls_kw = {"ssl": mysql_context(spec)} if spec is not None else {}
        raw = pymysql.connect(
            host=kw["host"],
            port=kw["port"],
            user=kw["user"],
            password=kw["password"] or "",
            database=kw["database"],
            connect_timeout=kw["connect_timeout"],
            autocommit=kw["autocommit"],
            charset="utf8mb4",
            defer_connect=True,
            **tls_kw,
        )
        raw.client_flag &= ~CLIENT.MULTI_STATEMENTS
        raw.connect()
        return raw

    def _after_connect(self, raw: Any) -> None:
        self._thread_id = int(raw.thread_id())
        if self._read_only:
            try:
                cur = raw.cursor()
                try:
                    cur.execute("SET SESSION TRANSACTION READ ONLY")
                finally:
                    cur.close()
            except BaseException as exc:
                try:
                    raw.close()
                except Exception:  # noqa: BLE001
                    log.debug("fallo al cerrar tras SET READ ONLY", exc_info=True)
                err = self._translate_connect(exc)
                if err is None:
                    raise
                raise err from None

    def _negotiated_tls(self, raw: Any) -> str | None:
        sock = getattr(raw, "_sock", None)
        if not isinstance(sock, ssl.SSLSocket):
            return None
        return self._tls_label(sock.version() or "TLS")

    def _translate_connect(self, exc: BaseException) -> ConnectError | None:
        tls_err = self._tls_error(exc)
        if tls_err is not None:
            return tls_err
        if isinstance(exc, pymysql.err.MySQLError):
            code, msg = _split(exc)
            where = f"{self._host}:{self._port}"
            return ConnectError(
                self._scrub(f"no se pudo conectar a {where}: {msg}"),
                code=code,
                sqlstate=getattr(exc, "sqlstate", None),
            )
        if isinstance(exc, OSError):
            where = f"{self._host}:{self._port}"
            return ConnectError(self._scrub(f"no se pudo conectar a {where}: {exc}"))
        return None

    def _translate_impl(self, exc: BaseException) -> DriverError | None:
        if not isinstance(exc, pymysql.err.MySQLError):
            return None
        code, msg = _split(exc)
        msg = self._scrub(msg)
        if code == ER_QUERY_INTERRUPTED:
            return QueryCancelled(
                msg, code=code, sqlstate=getattr(exc, "sqlstate", None) or "70100"
            )
        closed_text = isinstance(exc, pymysql.err.Error) and msg == "Already closed"
        if code in LOST_CODES or isinstance(exc, pymysql.err.InterfaceError) or closed_text:
            return ConnectionLost(f"{LOST_PREFIX}{msg}")
        return QueryError(msg, code=code, sqlstate=getattr(exc, "sqlstate", None))

    def _open_raw(
        self, stmt: Statement, params: Sequence[Any] | None, fetch_size: int
    ) -> _MySqlRaw:
        cur = self._raw.cursor(SSCursor)
        try:
            cur.execute(stmt.text, params)
        except BaseException:
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                log.debug("fallo al cerrar el cursor tras error", exc_info=True)
            raise
        raw = _MySqlRaw(self, cur, fetch_size)
        if not raw.columns and getattr(cur, "warning_count", 0):
            raw.warnings = self._show_warnings(cur.warning_count)
        if not raw.columns and is_use_statement(stmt.text):
            raw.database_switch = self._read_switch()
        return raw

    def _read_switch(self) -> DatabaseSwitch:
        """Tras un USE exitoso pregunta la base al servidor; si no puede, queda desconocida.

        No lanza: el USE ya se aplicó. Una conexión caída va marcada en `lost`.
        """
        name: str | None = None
        lost = False
        try:
            rows = self._fetch_all("SELECT DATABASE()", None)
            if rows and rows[0][0]:
                name = text(rows[0][0])
        except Exception as exc:  # noqa: BLE001
            lost = isinstance(self._translate(exc), ConnectionLost)
            log.debug("no se pudo leer la base activa tras USE", exc_info=True)
        self._database = name
        return DatabaseSwitch(name, lost)

    def _show_warnings(self, count: Any) -> tuple[str, ...]:
        """SHOW WARNINGS solo si el contador es > 0 y no hay un resultado sin leer."""
        if not isinstance(count, int) or count < 1:
            return ()
        try:
            rows = self._raw.show_warnings()
        except Exception:  # noqa: BLE001
            log.debug("no se pudieron leer las advertencias", exc_info=True)
            return (f"el servidor reportó {count} advertencias (no se pudo leer el detalle)",)
        out = []
        for row in list(rows or ())[:MAX_WARNINGS]:
            if isinstance(row, (tuple, list)) and len(row) >= 3:
                out.append(f"{_t(row[0])} {_t(row[1])}: {_t(row[2])}")
        return tuple(out)

    def _server_info(self) -> str:
        return str(self._raw.get_server_info())

    def _probe_version(self) -> str:
        cur = self._raw.cursor()
        try:
            cur.execute("SELECT VERSION()")
            row = cur.fetchone()
        finally:
            cur.close()
        return str(row[0])

    def _snapshot(self, database: str | None) -> SchemaSnapshot:
        found = self._meta(self.SQL_SCHEMA_NAME, (database,))
        if not found or found[0][0] is None:
            what = f"la base {database!r}" if database is not None else "la base actual"
            raise QueryError(f"{what} no existe, no está seleccionada o no es visible")
        name = text(found[0][0])
        mariadb = "mariadb" in self._server_info().lower()
        index_sql = self.SQL_SCHEMA_INDEXES_NO_EXPR if mariadb else self.SQL_SCHEMA_INDEXES
        args = (name,)
        return build_mysql_snapshot(
            self._info.engine,
            name,
            self._meta(self.SQL_SCHEMA_TABLES, args),
            self._meta(self.SQL_SCHEMA_COLUMNS, args),
            self._meta(index_sql, args),
            self._meta(self.SQL_SCHEMA_FKS, args),
            mariadb=mariadb,
        )

    def _table_detail(self, table: str, database: str | None) -> tuple[str, TableDetail]:
        found = self._meta(self.SQL_TABLE_NAME, (database, table))
        if not found:
            raise QueryError(f"la tabla {table!r} no existe o no es visible")
        schema, name, kind = text(found[0][0]), text(found[0][1]), text(found[0][2])
        mariadb = "mariadb" in self._server_info().lower()
        index_sql = self.SQL_TABLE_INDEXES_NO_EXPR if mariadb else self.SQL_TABLE_INDEXES
        args = (schema, name)
        detail = build_mysql_table(
            self._info.engine,
            schema,
            name,
            kind,
            self._meta(self.SQL_TABLE_COLUMNS, args),
            self._meta(index_sql, args),
            self._meta(self.SQL_TABLE_FKS, args),
            mariadb=mariadb,
        )
        return schema, detail

    def _table_ddl(self, table: str, database: str | None) -> str:
        target = quote_mysql(table)
        if database is not None:
            target = f"{quote_mysql(database)}.{target}"
        rows = self._meta(f"SHOW CREATE TABLE {target}", None)
        if not rows or len(rows[0]) < 2:
            raise QueryError(f"la tabla {table!r} no existe o no es visible")
        return text(rows[0][1])

    def _send_cancel(self) -> None:
        try:
            killer = self._factory(**{**self._connect_kwargs(None), "autocommit": True})
        except BaseException as exc:
            err = self._translate_connect(exc)
            if err is None:
                raise
            raise CancelFailed(f"no se pudo abrir la conexión de cancelación: {err}") from None
        try:
            cur = killer.cursor()
            try:
                cur.execute(f"KILL QUERY {int(self._thread_id)}")
            finally:
                cur.close()
        finally:
            try:
                killer.close()
            except Exception:  # noqa: BLE001
                log.debug("fallo al cerrar la conexión de cancelación", exc_info=True)

    def _begin(self) -> None:
        self._raw.begin()

    def _ping(self) -> None:
        self._raw.ping(reconnect=False)

    @property
    def _raw_in_transaction(self) -> bool:
        status = getattr(self._raw, "server_status", 0)
        return bool(status & SERVER_STATUS.SERVER_STATUS_IN_TRANS)

    def _switch_database(self, name: str) -> None:
        self._raw.select_db(name)

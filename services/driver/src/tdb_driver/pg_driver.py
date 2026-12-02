# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Driver PostgreSQL sobre psycopg 3: DECLARE/FETCH en pipeline y cancelación con cancel_safe.
from __future__ import annotations

import logging
import math
import re
import uuid
from collections.abc import Sequence
from contextlib import nullcontext
from typing import Any

import psycopg
from psycopg import errors as pg_errors
from psycopg.pq import TransactionStatus
from tdb_contracts import MAX_WARNINGS, Column, SchemaSnapshot, Statement, StatementKind

from tdb_driver.base import LOST_PREFIX, Driver
from tdb_driver.ddl import pg_table_ddl, pg_view_ddl
from tdb_driver.errors import (
    ConnectError,
    ConnectionLost,
    DriverError,
    QueryCancelled,
    QueryError,
)
from tdb_driver.pg_loaders import register_loaders
from tdb_driver.schema import TableDetail, build_pg_snapshot, build_pg_table, text
from tdb_driver.tls import pg_params

log = logging.getLogger("tdb_driver")

IDLE = TransactionStatus.IDLE
INERROR = TransactionStatus.INERROR
LOST_SQLSTATES = frozenset({"57P01", "57P02", "57P03"})
FALLBACK_SQLSTATES = frozenset({"0A000", "42601"})
SELECT_RE = re.compile(
    r"\A(?:\s|--[^\n]*(?:\n|\Z)|/\*.*?\*/|\()*(select|values|table|with)\b", re.I | re.S
)
READ_ONLY_OPTIONS = "-c default_transaction_read_only=on"
NOTICE_LEVELS = frozenset({"NOTICE", "WARNING"})
MODIFY_RE = re.compile(r"\b(insert|update|delete|merge)\b", re.I)


AUTH_PHRASES = (
    "password authentication failed",
    "authentication failed",
    "no pg_hba.conf entry",
    "autentificación password falló",
    "la autenticación password falló",
)


def auth_sqlstate(message: str) -> str | None:
    """libpq no expone el SQLSTATE al conectar: se deduce del texto FATAL del servidor.

    Solo para fallos de autenticación (28P01); un servidor con mensajes localizados distintos
    cae al comportamiento anterior (error de conexión sin SQLSTATE), nunca a un falso positivo.
    """
    low = message.lower()
    return "28P01" if any(p in low for p in AUTH_PHRASES) else None


def has_pipeline() -> bool:
    return bool(psycopg.capabilities.has_pipeline())


def wants_server_cursor(stmt: Statement) -> bool:
    if stmt.kind not in (StatementKind.SELECT, StatementKind.OTHER):
        return False
    m = SELECT_RE.match(stmt.text)
    if m is None:
        return False
    return not (m.group(1).lower() == "with" and MODIFY_RE.search(stmt.text))


def _columns(cur: Any) -> tuple[Column, ...]:
    desc = cur.description
    if not desc:
        return ()
    out = []
    for c in desc:
        shown = getattr(c, "type_display", None) or str(getattr(c, "type_code", ""))
        out.append(Column(str(c.name), str(shown)))
    return tuple(out)


def _unnamed(column: Column) -> bool:
    """psycopg deja el oid como nombre de los tipos que no conoce (enums, compuestos)."""
    return column.type_name.isdigit()


class _PgRaw:
    def __init__(self, cur: Any) -> None:
        self._cur = cur
        self.prime = True
        self.columns = _columns(cur)
        count = cur.rowcount
        known = not self.columns and isinstance(count, int) and count >= 0
        self.rowcount: int | None = count if known else None
        self.warnings: tuple[str, ...] = ()

    def fetchmany(self, n: int) -> Sequence[Sequence[Any]]:
        return self._cur.fetchmany(n)

    def close(self, *, abort: bool = False) -> None:
        try:
            self._cur.close()
        except psycopg.Error:
            log.debug("fallo al cerrar el cursor", exc_info=True)


class _PgPortal:
    """Cursor del servidor con SQL explícito: la primera página llega en el mismo viaje."""

    prime = True
    rowcount: int | None = None
    warnings: tuple[str, ...] = ()

    def __init__(
        self,
        driver: PgDriver,
        name: str,
        columns: tuple[Column, ...],
        rows: list[Sequence[Any]],
        *,
        owned: bool,
        exhausted: bool,
    ) -> None:
        self._driver = driver
        self._name = name
        self.columns = columns
        self._buffer = rows
        self._exhausted = exhausted
        self._owned = owned
        self._closed = False

    def fetchmany(self, n: int) -> Sequence[Sequence[Any]]:
        out = self._buffer[:n]
        del self._buffer[:n]
        if len(out) < n and not self._exhausted:
            more = self._driver._fetch_portal(self._name, n - len(out))
            if len(more) < n - len(out):
                self._exhausted = True
            out.extend(more)
        return out

    def close(self, *, abort: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        if self._owned:
            self._driver._end_implicit(rollback=abort)
        else:
            self._driver._close_portal(self._name)


class PgDriver(Driver):
    SQL_DATABASES = (
        "SELECT datname FROM pg_database WHERE NOT datistemplate AND datallowconn ORDER BY 1"
    )
    SQL_SCHEMAS = (
        "SELECT nspname FROM pg_namespace "
        "WHERE left(nspname, 3) <> 'pg_' AND nspname <> 'information_schema' "
        "AND has_schema_privilege(oid, 'USAGE') ORDER BY nspname"
    )
    SQL_TABLES = (
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = COALESCE(%s::text, current_schema()::text) "
        "AND table_type <> 'VIEW' ORDER BY table_name"
    )
    SQL_VIEWS = (
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = COALESCE(%s::text, current_schema()::text) "
        "AND c.relkind IN ('v', 'm') ORDER BY c.relname"
    )
    SQL_COLUMNS = (
        "SELECT a.attname, format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
        "JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = COALESCE(%s::text, current_schema()::text) AND c.relname = %s "
        "AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum"
    )

    SQL_SCHEMA_NAME = (
        "SELECT nspname FROM pg_namespace "
        "WHERE nspname = COALESCE(%s::text, current_schema()::text)"
    )
    SQL_SCHEMA_COLUMNS = (
        "SELECT c.relname, a.attname, a.attnum, format_type(a.atttypid, a.atttypmod), "
        "a.attnotnull, pg_get_expr(d.adbin, d.adrelid), a.attidentity, a.attgenerated "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "LEFT JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
        "LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
        "WHERE n.nspname = %s::text AND c.relkind IN ('r', 'p') ORDER BY c.relname, a.attnum"
    )
    SQL_SCHEMA_INDEXES = (
        "SELECT t.relname, ic.relname, i.indisunique, k.ord, "
        "CASE WHEN k.attnum = 0 THEN '(' || pg_get_indexdef(i.indexrelid, k.ord::int, true) || ')' "
        "ELSE a.attname END "
        "FROM pg_index i JOIN pg_class ic ON ic.oid = i.indexrelid "
        "JOIN pg_class t ON t.oid = i.indrelid JOIN pg_namespace n ON n.oid = t.relnamespace "
        "CROSS JOIN LATERAL unnest(i.indkey::int2[]) WITH ORDINALITY AS k(attnum, ord) "
        "LEFT JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.attnum "
        "WHERE n.nspname = %s::text AND t.relkind IN ('r', 'p') AND NOT i.indisprimary "
        "AND k.ord <= i.indnkeyatts ORDER BY t.relname, ic.relname, k.ord"
    )
    SQL_SCHEMA_PKS = (
        "SELECT t.relname, k.ord, a.attname FROM pg_constraint con "
        "JOIN pg_class t ON t.oid = con.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace "
        "CROSS JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord) "
        "JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum "
        "WHERE n.nspname = %s::text AND t.relkind IN ('r', 'p') AND con.contype = 'p' "
        "ORDER BY t.relname, k.ord"
    )
    SQL_SCHEMA_FKS = (
        "SELECT t.relname, con.conname, k.ord, a.attname, rn.nspname, rt.relname, ra.attname, "
        "con.confdeltype, con.confupdtype FROM pg_constraint con "
        "JOIN pg_class t ON t.oid = con.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace "
        "JOIN pg_class rt ON rt.oid = con.confrelid "
        "JOIN pg_namespace rn ON rn.oid = rt.relnamespace "
        "CROSS JOIN LATERAL unnest(con.conkey, con.confkey) "
        "WITH ORDINALITY AS k(attnum, fattnum, ord) "
        "JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum "
        "JOIN pg_attribute ra ON ra.attrelid = con.confrelid AND ra.attnum = k.fattnum "
        "WHERE n.nspname = %s::text AND t.relkind IN ('r', 'p') AND con.contype = 'f' "
        "AND con.conparentid = 0 "
        "ORDER BY t.relname, con.conname, k.ord"
    )

    SQL_TABLE_COLUMNS = (
        "SELECT c.relname, a.attname, a.attnum, format_type(a.atttypid, a.atttypmod), "
        "a.attnotnull, pg_get_expr(d.adbin, d.adrelid), a.attidentity, a.attgenerated, c.relkind "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "LEFT JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
        "LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
        "WHERE n.nspname = %s::text AND c.relname = %s AND c.relkind IN ('r', 'p', 'f', 'v', 'm') "
        "ORDER BY a.attnum"
    )
    SQL_TABLE_INDEXES = SQL_SCHEMA_INDEXES.replace(
        "WHERE n.nspname = %s::text AND t.relkind IN ('r', 'p')",
        "WHERE n.nspname = %s::text AND t.relname = %s AND t.relkind IN ('r', 'p', 'm')",
    )
    SQL_TABLE_PKS = SQL_SCHEMA_PKS.replace(
        "WHERE n.nspname = %s::text AND t.relkind IN ('r', 'p')",
        "WHERE n.nspname = %s::text AND t.relname = %s AND t.relkind IN ('r', 'p')",
    )
    SQL_TABLE_FKS = SQL_SCHEMA_FKS.replace(
        "WHERE n.nspname = %s::text AND t.relkind IN ('r', 'p')",
        "WHERE n.nspname = %s::text AND t.relname = %s AND t.relkind IN ('r', 'p')",
    )
    SQL_VIEWDEF = (
        "SELECT pg_get_viewdef(c.oid, true) FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s::text AND c.relname = %s AND c.relkind IN ('v', 'm')"
    )

    SQL_TYPE_NAMES = (
        "SELECT oid::int8, format_type(oid, NULL) FROM pg_type WHERE oid::int8 = ANY(%s::int8[])"
    )

    _implicit = False
    _notices: list[str]
    _type_names: dict[str, str]

    def _on_notice(self, diag: Any) -> None:
        severity = str(getattr(diag, "severity_nonlocalized", None) or diag.severity or "")
        if severity.upper() not in NOTICE_LEVELS or len(self._notices) >= MAX_WARNINGS:
            return
        self._notices.append(f"{severity.upper()}: {diag.message_primary or ''}")

    def _after_connect(self, raw: Any) -> None:
        self._notices = []
        self._type_names = {}
        try:
            add = getattr(raw, "add_notice_handler", None)
            if add is not None:
                add(self._on_notice)
            adapters = getattr(raw, "adapters", None)
            if adapters is not None:
                register_loaders(adapters)
            if not has_pipeline():
                raise ConnectError("se requiere libpq 14 o superior (modo pipeline)")
            if self._read_only:
                self._verify_read_only(raw)
        except BaseException as exc:
            try:
                raw.close()
            except Exception:  # noqa: BLE001
                log.debug("fallo al cerrar la conexión rechazada", exc_info=True)
            err = exc if isinstance(exc, ConnectError) else self._translate_connect(exc)
            if err is None:
                raise
            raise err from None

    def _verify_read_only(self, raw: Any) -> None:
        value = raw.info.parameter_status("default_transaction_read_only")
        if value is None:
            value = raw.execute("SHOW default_transaction_read_only").fetchone()[0]
        if value != "on":
            raise ConnectError(
                "read_only no se aplicó: la fábrica de conexión debe fijar "
                "default_transaction_read_only=on"
            )

    def _default_factory(self, **kw: Any) -> Any:
        extra: dict[str, Any] = {}
        if kw["database"] is not None:
            extra["dbname"] = kw["database"]
        if kw.get("read_only"):
            extra["options"] = READ_ONLY_OPTIONS
        spec = kw.get("tls")
        place = {"host": kw["host"]}
        if spec is not None:
            place.update(pg_params(spec, kw["host"]))
        return psycopg.connect(
            port=kw["port"],
            user=kw["user"],
            password=kw["password"] or None,
            connect_timeout=max(1, math.ceil(kw["connect_timeout"])),
            autocommit=kw["autocommit"],
            application_name="tdb",
            **place,
            **extra,
        )

    def _negotiated_tls(self, raw: Any) -> str | None:
        if not raw.pgconn.ssl_in_use:
            return None
        return self._tls_label("TLS")

    def _translate_connect(self, exc: BaseException) -> ConnectError | None:
        tls_err = self._tls_error(exc)
        if tls_err is not None:
            return tls_err
        where = f"{self._host}:{self._port}"
        if isinstance(exc, psycopg.Error):
            msg = getattr(getattr(exc, "diag", None), "message_primary", None) or str(exc)
            text = self._scrub(f"no se pudo conectar a {where}: {msg}".strip())
            sqlstate = getattr(exc, "sqlstate", None) or auth_sqlstate(msg)
            return ConnectError(text, sqlstate=sqlstate)
        if isinstance(exc, OSError):
            return ConnectError(self._scrub(f"no se pudo conectar a {where}: {exc}"))
        return None

    def _translate_impl(self, exc: BaseException) -> DriverError | None:
        if not isinstance(exc, psycopg.Error):
            return None
        sqlstate = getattr(exc, "sqlstate", None)
        diag = getattr(exc, "diag", None)
        msg = self._scrub(getattr(diag, "message_primary", None) or str(exc))
        if isinstance(exc, pg_errors.QueryCanceled):
            return QueryCancelled(msg, sqlstate=sqlstate)
        if isinstance(exc, psycopg.errors.PipelineAborted):
            return QueryError(msg, sqlstate=sqlstate)
        broken = bool(getattr(self._raw, "broken", False) or getattr(self._raw, "closed", False))
        client_side = isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError))
        lost = client_side and (
            broken or sqlstate is None or sqlstate.startswith("08") or sqlstate in LOST_SQLSTATES
        )
        if lost:
            return ConnectionLost(f"{LOST_PREFIX}{msg}")
        return QueryError(msg, sqlstate=sqlstate)

    def _status(self) -> TransactionStatus:
        return self._raw.info.transaction_status

    def _open_raw(
        self, stmt: Statement, params: Sequence[Any] | None, fetch_size: int
    ) -> _PgRaw | _PgPortal:
        self._notices.clear()
        raw = self._open_raw_inner(stmt, params, fetch_size)
        raw.warnings = tuple(self._notices)
        raw.columns = self._named_columns(raw.columns)
        self._notices.clear()
        return raw

    def _named_columns(self, columns: tuple[Column, ...]) -> tuple[Column, ...]:
        """Pone nombre a los tipos de usuario; se consulta una vez por oid y conexión."""
        missing = {c.type_name for c in columns if _unnamed(c)} - self._type_names.keys()
        if missing:
            self._load_type_names(sorted(int(oid) for oid in missing))
        return tuple(
            Column(c.name, self._type_names.get(c.type_name, c.type_name)) if _unnamed(c) else c
            for c in columns
        )

    def _load_type_names(self, oids: list[int]) -> None:
        status = self._status()
        if status == INERROR:
            return
        try:
            # Con transacción abierta va en un savepoint: un fallo aquí no debe abortarla.
            guard = nullcontext() if status == IDLE else self._raw.transaction()
            with guard:
                cur = self._raw.execute(self.SQL_TYPE_NAMES, (oids,), prepare=False)
                found = cur.fetchall()
        except psycopg.Error:
            log.debug("no se pudieron leer los nombres de tipo", exc_info=True)
            return
        self._type_names.update({str(oid): str(name) for oid, name in found})

    def _open_raw_inner(
        self, stmt: Statement, params: Sequence[Any] | None, fetch_size: int
    ) -> _PgRaw | _PgPortal:
        if wants_server_cursor(stmt):
            raw = self._open_portal(stmt.text, params, fetch_size)
            if raw is not None:
                return raw
        cur = self._raw.cursor()
        try:
            with self._raw.pipeline():
                cur.execute(stmt.text, params, prepare=False)
        except BaseException:
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                log.debug("fallo al cerrar el cursor tras error", exc_info=True)
            raise
        return _PgRaw(cur)

    def _open_portal(
        self, text: str, params: Sequence[Any] | None, fetch_size: int
    ) -> _PgPortal | None:
        owned = bool(self._raw.autocommit) and self._status() == IDLE
        name = f"tdb_{uuid.uuid4().hex[:16]}"
        if owned:
            self._implicit = True
        try:
            with self._raw.pipeline():
                if owned:
                    self._raw.execute("BEGIN", prepare=False)
                self._raw.execute(
                    f"DECLARE {name} NO SCROLL CURSOR WITHOUT HOLD FOR {text}",
                    params,
                    prepare=False,
                )
                cur = self._raw.execute(f"FETCH FORWARD {fetch_size} FROM {name}", prepare=False)
                rows = list(cur.fetchall())
                exhausted = len(rows) < fetch_size
                if exhausted:
                    self._raw.execute("COMMIT" if owned else f"CLOSE {name}", prepare=False)
        except BaseException as exc:
            if owned:
                self._end_implicit(rollback=True)
                if getattr(exc, "sqlstate", None) in FALLBACK_SQLSTATES:
                    return None
            raise
        if exhausted and owned:
            self._implicit = False
        portal = _PgPortal(self, name, _columns(cur), rows, owned=owned, exhausted=exhausted)
        portal._closed = exhausted
        return portal

    def _fetch_portal(self, name: str, n: int) -> list[Sequence[Any]]:
        cur = self._raw.execute(f"FETCH FORWARD {n} FROM {name}", prepare=False)
        return list(cur.fetchall())

    def _close_portal(self, name: str) -> None:
        if self._status() == INERROR:
            return
        try:
            self._raw.execute(f"CLOSE {name}", prepare=False)
        except Exception:  # noqa: BLE001
            log.debug("fallo al cerrar el cursor del servidor", exc_info=True)

    def _end_implicit(self, *, rollback: bool) -> None:
        self._implicit = False
        try:
            if rollback or self._status() == INERROR:
                self._raw.rollback()
            else:
                self._raw.commit()
        except Exception:  # noqa: BLE001
            log.debug("fallo al cerrar la transacción implícita", exc_info=True)

    def _edit_execute(self, cur: Any, sql: str, params: Sequence[Any]) -> None:
        cur.execute(sql, params, prepare=False)

    def _probe_version(self) -> str:
        row = self._raw.execute("SHOW server_version").fetchone()
        return str(row[0])

    def _server_info(self) -> str:
        v = int(self._raw.info.server_version)
        return f"PostgreSQL {v // 10000}.{v % 100}" if v >= 100000 else f"PostgreSQL {v}"

    def _snapshot(self, database: str | None) -> SchemaSnapshot:
        found = self._meta(self.SQL_SCHEMA_NAME, (database,))
        if not found or found[0][0] is None:
            what = f"el esquema {database!r}" if database is not None else "el esquema actual"
            raise QueryError(f"{what} no existe o no es visible")
        name = text(found[0][0])
        args = (name,)
        return build_pg_snapshot(
            name,
            self._meta(self.SQL_SCHEMA_COLUMNS, args),
            self._meta(self.SQL_SCHEMA_INDEXES, args),
            self._meta(self.SQL_SCHEMA_PKS, args),
            self._meta(self.SQL_SCHEMA_FKS, args),
        )

    def _table_detail(self, table: str, database: str | None) -> tuple[str, TableDetail]:
        found = self._meta(self.SQL_SCHEMA_NAME, (database,))
        if not found or found[0][0] is None:
            what = f"el esquema {database!r}" if database is not None else "el esquema actual"
            raise QueryError(f"{what} no existe o no es visible")
        schema = text(found[0][0])
        args = (schema, table)
        columns = self._meta(self.SQL_TABLE_COLUMNS, args)
        if not columns:
            raise QueryError(f"la tabla {table!r} no existe o no es visible en {schema!r}")
        detail = build_pg_table(
            schema,
            table,
            columns,
            self._meta(self.SQL_TABLE_INDEXES, args),
            self._meta(self.SQL_TABLE_PKS, args),
            self._meta(self.SQL_TABLE_FKS, args),
        )
        return schema, detail

    def _table_ddl(self, table: str, database: str | None) -> str:
        schema, detail = self._table_detail(table, database)
        if not detail.is_view:
            return pg_table_ddl(schema, detail)
        rows = self._meta(self.SQL_VIEWDEF, (schema, table))
        if not rows or rows[0][0] is None:
            raise QueryError(f"la vista {table!r} no existe o no es visible en {schema!r}")
        return pg_view_ddl(schema, detail, text(rows[0][0]))

    def _send_cancel(self) -> None:
        self._raw.cancel_safe(timeout=self._timeout)

    def _begin(self) -> None:
        if self._raw.autocommit:
            self._raw.execute("BEGIN")
        else:
            self._raw.execute("SELECT 1")

    def _ping(self) -> None:
        was_idle = self._status() == IDLE
        if self._status() == INERROR:
            return
        self._raw.execute("SELECT 1")
        if was_idle and not self._raw.autocommit:
            self._raw.rollback()

    @property
    def _raw_in_transaction(self) -> bool:
        return not self._implicit and self._status() != IDLE

    def list_schemas(self, database: str | None = None) -> list[str]:
        """Esquemas con USAGE de la base ACTIVA, sin `pg_*` ni `information_schema`, ordenados.
        Otra base no se consulta desde esta conexión: QueryError (hay que `use_database`)."""
        with self._operation():
            self._release_active()
            active = self.current_database()
            if database is not None and active is not None and database != active:
                raise QueryError(
                    f"PostgreSQL no consulta la base {database!r} desde la conexión a "
                    f"{active!r}: cambia de base con use_database primero"
                )
            names = (str(r[0]) for r in self._fetch_all(self.SQL_SCHEMAS, ()))
            return sorted(n for n in names if not n.startswith("pg_") and n != "information_schema")

    def current_database(self) -> str | None:
        try:
            name = self._raw.info.dbname
        except Exception:  # noqa: BLE001
            return self._database
        return str(name) if name else self._database

    def _switch_database(self, name: str) -> None:
        try:
            new = self._factory(**self._connect_kwargs(name))
        except BaseException as exc:
            err = self._translate_connect(exc)
            if err is None:
                raise
            raise err from None
        if self._tls is not None:
            self._confirm_tls(new)
        else:
            self._observe_tls(new)
        self._after_connect(new)
        old, self._raw = self._raw, new
        try:
            old.close()
        except Exception:  # noqa: BLE001
            log.debug("fallo al cerrar la conexión anterior", exc_info=True)

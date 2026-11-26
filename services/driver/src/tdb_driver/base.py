# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Driver base: estado, bloqueos, cancelación, errores y operaciones comunes a todos los motores.
from __future__ import annotations

import logging
import re
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from tdb_contracts import (
    ChangeSet,
    Column,
    Connection,
    EditKind,
    Engine,
    RowChange,
    SchemaSnapshot,
    Statement,
    clean_warnings,
)

from tdb_driver.cursor import Cursor, RawResult
from tdb_driver.edits import count_step, key_text, sql_step
from tdb_driver.errors import (
    CancelFailed,
    ConnectError,
    ConnectionLost,
    DriverClosed,
    DriverError,
    EditError,
    InvalidDatabaseName,
    QueryCancelled,
    QueryError,
    StatementRejected,
)
from tdb_driver.identifiers import check_table_name
from tdb_driver.schema import TableDetail
from tdb_driver.tls import explain, scrub_paths, spec_for

log = logging.getLogger("tdb_driver")

OPEN, LOST, CLOSED = "open", "lost", "closed"
MIN_SCRUB_LEN = 3
MAX_DB_NAME = 64
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
LOST_PREFIX = "se perdió la conexión con el servidor (¿túnel caído?): "


class Driver(ABC):
    SQL_DATABASES: str
    SQL_TABLES: str
    SQL_VIEWS: str
    SQL_COLUMNS: str

    def __init__(
        self,
        conn: Connection,
        password: str | None,
        endpoint: tuple[str, int] | None,
        *,
        connect_timeout: float,
        autocommit: bool,
        database: str | None,
        connect_factory: Callable[..., Any] | None,
        read_only: bool = False,
    ) -> None:
        if conn.auth_source is not None and conn.engine is not Engine.MONGODB:
            raise ConnectError("auth_source solo es válido con MongoDB; no se conectó")
        self._info = conn
        self._tls = spec_for(conn, tunneled=endpoint is not None)
        self._tls_info: str | None = None
        self._host, self._port = endpoint if endpoint is not None else (conn.host, conn.port)
        self._user = conn.user
        self._password = password
        self._timeout = connect_timeout
        self._autocommit = autocommit
        self._database = database
        self._read_only = read_only
        self._factory = connect_factory or self._default_factory
        self._raw: Any = None
        self._state = OPEN
        self._lost_reason = ""
        self._closing = False
        self._state_lock = threading.Lock()
        self._oplock = threading.RLock()
        self._busy = 0
        self._cancel_requested = False
        self._active: Cursor | None = None

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self._info.id!r} {self._host}:{self._port} {self._state}>"

    def _connect(self) -> None:
        try:
            raw = self._factory(**self._connect_kwargs(self._database))
        except BaseException as exc:
            err = self._translate_connect(exc)
            if err is None:
                raise
            raise err from None
        if self._tls is not None:
            self._confirm_tls(raw)
        else:
            self._observe_tls(raw)
        self._raw = raw
        self._after_connect(raw)
        log.debug("conectado a %s:%s como %s", self._host, self._port, self._user)

    def _connect_kwargs(self, database: str | None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "host": self._host,
            "port": self._port,
            "user": self._user,
            "password": self._password,
            "database": database,
            "connect_timeout": self._timeout,
            "autocommit": self._autocommit,
            "read_only": self._read_only,
        }
        if self._tls is not None:
            kwargs["tls"] = self._tls
        if self._info.auth_source is not None:
            kwargs["auth_source"] = self._info.auth_source
        return kwargs

    def _tls_error(self, exc: BaseException) -> ConnectError | None:
        """Motivo legible de un fallo TLS (nunca cita el texto original); None si no es de TLS."""
        why = explain(exc, self._tls)
        if why is None or self._tls is None:
            return None
        where = f"{self._host}:{self._port}"
        return ConnectError(
            f"no se pudo conectar a {where} con TLS ({self._tls.mode.value}): {why}"
        )

    def _confirm_tls(self, raw: Any) -> None:
        """Falla cerrado: con TLS pedido, una conexión sin cifrar se cierra y se rechaza."""
        try:
            info = self._negotiated_tls(raw)
        except Exception:  # noqa: BLE001
            info = None
        if info is None:
            try:
                raw.close()
            except Exception:  # noqa: BLE001
                log.debug("fallo al cerrar la conexión sin cifrar", exc_info=True)
            raise ConnectError(
                f"TLS requerido pero la conexión a {self._host}:{self._port} no quedó cifrada"
            )
        self._tls_info = info

    def _observe_tls(self, raw: Any) -> None:
        """Con `disabled` el servidor puede cifrar igual: informa el estado real, sin exigirlo."""
        try:
            info = self._negotiated_tls(raw)
        except Exception:  # noqa: BLE001
            self._tls_info = None
            return
        self._tls_info = info or "sin cifrar"

    def _tls_label(self, proto: str) -> str:
        if self._tls is None:
            return f"cifrado (oportunista, {proto})"
        return f"{proto}, {self._tls.mode.value}"

    def _negotiated_tls(self, raw: Any) -> str | None:
        """Protocolo negociado si la conexión está cifrada; None si no se puede comprobar."""
        return None

    def tls_info(self) -> str | None:
        """Cifrado real: `TLSv1.3, verify_full`; con `disabled`, `cifrado (oportunista, ...)` o
        `sin cifrar`. None si no se pudo comprobar."""
        return self._tls_info

    def _scrub(self, text: str) -> str:
        pw = self._password
        if pw and len(pw) >= MIN_SCRUB_LEN:
            text = text.replace(pw, "***")
        return scrub_paths(text, self._tls)

    def _usable(self) -> bool:
        return self._state == OPEN

    def _check_usable(self) -> None:
        if self._state == CLOSED:
            raise DriverClosed("el driver está cerrado")
        if self._state == LOST:
            raise ConnectionLost(f"la conexión se perdió: {self._lost_reason}")

    def _mark_lost(self, reason: str) -> None:
        with self._state_lock:
            if self._state != OPEN:
                return
            self._state = LOST
            self._lost_reason = reason
        cur, self._active = self._active, None
        if cur is not None:
            cur._abandon()
        try:
            self._raw.close()
        except Exception:  # noqa: BLE001
            log.debug("fallo al cerrar la conexión perdida", exc_info=True)

    @contextmanager
    def _operation(self) -> Iterator[None]:
        self._check_usable()
        with self._oplock:
            self._check_usable()
            with self._state_lock:
                if self._busy == 0:
                    self._cancel_requested = False
                self._busy += 1
            try:
                yield
            except DriverError:
                raise
            except BaseException as exc:
                err = self._translate(exc)
                if err is None:
                    raise
                raise err from exc
            finally:
                with self._state_lock:
                    self._busy -= 1

    def _translate(self, exc: BaseException) -> DriverError | None:
        if self._state == CLOSED:
            return DriverClosed("el driver se cerró durante la operación")
        if isinstance(exc, OSError):
            err: DriverError | None = ConnectionLost(
                self._scrub(f"{LOST_PREFIX}{type(exc).__name__}: {exc}")
            )
        else:
            err = self._translate_impl(exc)
        if isinstance(err, ConnectionLost):
            self._mark_lost(str(err))
        return err

    @abstractmethod
    def _translate_impl(self, exc: BaseException) -> DriverError | None: ...

    @abstractmethod
    def _translate_connect(self, exc: BaseException) -> ConnectError | None: ...

    @abstractmethod
    def _default_factory(self, **kwargs: Any) -> Any: ...

    def _after_connect(self, raw: Any) -> None:
        return None

    @abstractmethod
    def _open_raw(
        self, stmt: Statement, params: Sequence[Any] | None, fetch_size: int
    ) -> RawResult: ...

    @abstractmethod
    def _server_info(self) -> str: ...

    @abstractmethod
    def _probe_version(self) -> str: ...

    def probe_version(self) -> str:
        """Versión del servidor consultada de verdad (sonda de «Probar conexión»)."""
        with self._operation():
            return self._probe_version()

    @abstractmethod
    def _send_cancel(self) -> None: ...

    @abstractmethod
    def _begin(self) -> None: ...

    @abstractmethod
    def _ping(self) -> None: ...

    @property
    @abstractmethod
    def _raw_in_transaction(self) -> bool: ...

    @abstractmethod
    def _switch_database(self, name: str) -> None: ...

    @property
    def read_only(self) -> bool:
        return self._read_only

    @property
    def in_transaction(self) -> bool:
        return self._state == OPEN and self._raw_in_transaction

    def server_info(self) -> str:
        self._check_usable()
        return self._server_info()

    def _detach(self, cursor: Cursor) -> None:
        if self._active is cursor:
            self._active = None

    def _release_active(self) -> None:
        cur = self._active
        if cur is not None:
            self._active = None
            cur.close()

    def execute(
        self,
        stmt: Statement,
        *,
        params: Sequence[Any] | None = None,
        fetch_size: int = 1000,
    ) -> Cursor:
        if fetch_size < 1:
            raise ValueError("fetch_size debe ser >= 1")
        with self._operation():
            self._release_active()
            log.debug("execute kind=%s longitud=%d", stmt.kind.value, len(stmt.text))
            started = time.perf_counter()
            raw = self._open_raw(stmt, params, fetch_size)
            pending: Sequence[Sequence[Any]] = ()
            exhausted = not raw.columns
            try:
                if raw.prime and not exhausted:
                    pending = raw.fetchmany(1)
                    exhausted = not pending
            except BaseException:
                self._quiet_close(raw)
                raise
            if self._cancel_requested and raw.columns:
                self._quiet_close(raw)
                raise QueryCancelled(
                    "consulta cancelada (el servidor devolvió un resultado parcial)"
                )
            cursor = Cursor(
                self,
                raw,
                fetch_size=fetch_size,
                elapsed=time.perf_counter() - started,
                pending=pending,
                exhausted=exhausted,
                warnings=self._warnings_of(raw),
            )
            if exhausted:
                cursor._finish()
            else:
                self._active = cursor
            return cursor

    def _warnings_of(self, raw: RawResult) -> tuple[str, ...]:
        """Advertencias del servidor del resultado: redactadas y acotadas por el contrato."""
        found = getattr(raw, "warnings", ())
        if not found:
            return ()
        return clean_warnings([self._scrub(w) for w in found if isinstance(w, str)])

    def _quiet_close(self, raw: RawResult) -> None:
        try:
            raw.close(abort=False)
        except Exception:  # noqa: BLE001
            log.debug("fallo al cerrar el resultado", exc_info=True)

    def _fetch_all(self, sql: str, params: Sequence[Any] | None) -> list[Sequence[Any]]:
        cur = self._raw.cursor()
        try:
            cur.execute(sql, params)
            return list(cur.fetchall())
        finally:
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                log.debug("fallo al cerrar el cursor de metadatos", exc_info=True)

    def _query_all(self, sql: str, params: Sequence[Any]) -> list[Sequence[Any]]:
        with self._operation():
            self._release_active()
            return self._fetch_all(sql, params)

    def _meta(self, sql: str, params: Sequence[Any] | None) -> list[Sequence[Any]]:
        rows = self._fetch_all(sql, params)
        if self._cancel_requested:
            raise QueryCancelled("consulta cancelada")
        return rows

    def schema_snapshot(self, database: str | None = None) -> SchemaSnapshot:
        """Instantánea del esquema (solo tablas base) en un número constante de consultas.

        MySQL/MariaDB: `database` es la base (None = la actual). PostgreSQL: `database` es el
        ESQUEMA (None = current_schema()), como en list_tables/describe. Una base o esquema
        inexistente (o sin permiso para verlo) lanza QueryError, no un snapshot vacío.
        """
        with self._operation():
            self._release_active()
            return self._snapshot(database)

    @abstractmethod
    def _snapshot(self, database: str | None) -> SchemaSnapshot: ...

    def _check_table_args(self, table: str, database: str | None) -> None:
        check_table_name(table, "el nombre de la tabla")
        if database is not None:
            check_table_name(database, "el nombre de la base")

    @abstractmethod
    def _table_detail(self, table: str, database: str | None) -> tuple[str, TableDetail]: ...

    @abstractmethod
    def _table_ddl(self, table: str, database: str | None) -> str: ...

    def table_info(self, table: str, database: str | None = None) -> TableDetail:
        """Esquema de UNA tabla, vista o colección (columnas, PK, índices, FK) sin leer el resto.

        `database` como en schema_snapshot (PostgreSQL: el esquema). Las vistas también salen
        (`kind`/`is_view`). Inexistente o invisible: QueryError. Nombre inválido: ValueError.
        Cierra el cursor activo, como el resto de los metadatos.
        """
        self._check_table_args(table, database)
        with self._operation():
            self._release_active()
            return self._table_detail(table, database)[1]

    def table_ddl(self, table: str, database: str | None = None) -> str:
        """DDL de la tabla: SHOW CREATE TABLE (MySQL/MariaDB), sintetizado (PostgreSQL) o JSON
        con opciones e índices (MongoDB). El nombre siempre va citado; nada del usuario más."""
        self._check_table_args(table, database)
        with self._operation():
            self._release_active()
            return self._table_ddl(table, database)

    def list_databases(self) -> list[str]:
        return [str(r[0]) for r in self._query_all(self.SQL_DATABASES, ())]

    def list_schemas(self, database: str | None = None) -> list[str]:
        """Esquemas de la base activa. MySQL/MariaDB (esquema = base) y MongoDB: `[]`."""
        return []

    def list_tables(self, database: str | None = None) -> list[str]:
        return [str(r[0]) for r in self._query_all(self.SQL_TABLES, (database,))]

    def list_views(self, database: str | None = None) -> list[str]:
        return [str(r[0]) for r in self._query_all(self.SQL_VIEWS, (database,))]

    def describe(self, table: str, database: str | None = None) -> list[Column]:
        rows = self._query_all(self.SQL_COLUMNS, (database, table))
        if not rows:
            raise QueryError(f"la tabla {table!r} no existe o no tiene columnas visibles")
        return [Column(name=str(r[0]), type_name=str(r[1])) for r in rows]

    def current_database(self) -> str | None:
        """Base activa del driver (la de la conexión o la última elegida); sin red."""
        return self._database

    def _validate_database(self, name: object) -> str:
        if not isinstance(name, str) or not name.strip():
            raise InvalidDatabaseName("el nombre de la base debe ser un texto no vacío")
        if len(name) > MAX_DB_NAME:
            raise InvalidDatabaseName(f"el nombre de la base excede {MAX_DB_NAME} caracteres")
        if _CONTROL.search(name):
            raise InvalidDatabaseName("el nombre de la base no puede tener caracteres de control")
        return name

    def use_database(self, name: str) -> None:
        """Cambia la base activa sin armar SQL con `name`. Si falla, la conexión no cambia.

        Nombre inválido: InvalidDatabaseName (QueryError y ValueError). Base inexistente o sin
        permiso: QueryError/ConnectError del motor. Con transacción abierta: DriverError.
        """
        name = self._validate_database(name)
        with self._operation():
            self._release_active()
            if self._raw_in_transaction:
                raise DriverError("no se puede cambiar de base con una transacción abierta")
            self._switch_database(name)
            self._database = name

    def begin(self) -> None:
        with self._operation():
            self._release_active()
            if self._raw_in_transaction:
                raise DriverError("ya hay una transacción abierta")
            self._begin()

    def commit(self) -> None:
        with self._operation():
            self._release_active()
            self._raw.commit()

    def rollback(self) -> None:
        with self._operation():
            self._release_active()
            self._raw.rollback()

    # ---- edición de filas (grid) ----

    _ZERO_ROWS_NEEDS_COUNT = False

    def apply_changes(self, change_set: ChangeSet) -> int:
        """Aplica el ChangeSet en UNA transacción: todo o nada. Devuelve cuántos cambios aplicó.

        Consultas parametrizadas (los valores nunca van en el texto SQL). Cada UPDATE, DELETE e
        INSERT debe afectar exactamente 1 fila; si no, rollback y `EditError` con la clave.
        Rechaza `read_only` (`StatementRejected`) y una transacción abierta (`DriverError`).
        """
        if not isinstance(change_set, ChangeSet):
            raise TypeError("se esperaba un ChangeSet")
        if self._read_only:
            raise StatementRejected("la sesión es de solo lectura: se rechazan las ediciones")
        with self._operation():
            self._release_active()
            if self._raw_in_transaction:
                raise DriverError(
                    "hay una transacción abierta: haz commit o rollback antes de editar filas"
                )
            return self._apply(change_set)

    def _apply(self, cs: ChangeSet) -> int:
        engine, total = self._info.engine, len(cs.changes)
        steps = [sql_step(engine, cs, change) for change in cs.changes]
        cur = self._raw.cursor()
        committing = False
        try:
            self._begin()
            for index, (change, step) in enumerate(zip(cs.changes, steps, strict=True)):
                self._check_edit_cancel()
                try:
                    self._edit_execute(cur, step.sql, step.params)
                    affected = cur.rowcount
                    if affected == 0 and change.kind is EditKind.UPDATE:
                        affected = self._matched_rows(cur, cs, change)
                    self._check_affected(affected, index, total, change)
                except EditError:
                    raise
                except BaseException as exc:
                    raise self._edit_error(exc, index, total, change) from None
            committing = True
            self._raw.commit()
        except BaseException as exc:
            self._edit_rollback()
            if committing and isinstance(self._translate_for_edit(exc), ConnectionLost):
                raise ConnectionLost(
                    f"{LOST_PREFIX}se cayó al confirmar: no se sabe si los cambios quedaron "
                    "aplicados, revisa los datos"
                ) from None
            raise
        finally:
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                log.debug("fallo al cerrar el cursor de edición", exc_info=True)
        return total

    def _check_edit_cancel(self) -> None:
        if self._cancel_requested:
            raise QueryCancelled("edición cancelada: no se aplicó nada")

    def _translate_for_edit(self, exc: BaseException) -> DriverError | None:
        return exc if isinstance(exc, DriverError) else self._translate(exc)

    def _edit_execute(self, cur: Any, sql: str, params: Sequence[Any]) -> None:
        cur.execute(sql, params)

    def _matched_rows(self, cur: Any, cs: ChangeSet, change: RowChange) -> int:
        """MySQL cuenta filas CAMBIADAS (mismo valor = 0): entonces se cuenta la fila."""
        if not self._ZERO_ROWS_NEEDS_COUNT:
            return 0
        step = count_step(self._info.engine, cs, change)
        cur.execute(step.sql, step.params)
        rows = cur.fetchall()
        return int(rows[0][0]) if rows else 0

    def _check_affected(self, affected: Any, index: int, total: int, change: RowChange) -> None:
        if affected == 1:
            return
        n = affected if isinstance(affected, int) and affected >= 0 else "un número desconocido de"
        raise EditError(
            f"{self._edit_label(index, total, change)}: se esperaba afectar 1 fila y se "
            f"afectaron {n}; no se aplicó nada",
            index=index,
        )

    def _edit_label(self, index: int, total: int, change: RowChange) -> str:
        label = f"cambio {index + 1} de {total} ({change.kind.value.upper()}"
        if change.kind is not EditKind.INSERT:
            label += f", clave {key_text(self._info.engine, change)}"
        return label + ")"

    def _edit_error(
        self, exc: BaseException, index: int, total: int, change: RowChange
    ) -> BaseException:
        err = self._translate(exc)
        if err is None or not isinstance(err, QueryError):
            return exc if err is None else err
        return EditError(
            f"{self._edit_label(index, total, change)}: {err}",
            index=index,
            code=err.code,
            sqlstate=err.sqlstate,
        )

    def _edit_rollback(self) -> None:
        try:
            self._raw.rollback()
        except Exception:  # noqa: BLE001
            log.debug("fallo al deshacer las ediciones", exc_info=True)

    def ping(self) -> bool:
        if self._state != OPEN:
            return False
        if not self._oplock.acquire(blocking=False):
            return True
        try:
            if self._state != OPEN or self._active is not None:
                return self._state == OPEN
            try:
                self._ping()
            except Exception as exc:  # noqa: BLE001
                self._translate(exc)
                return False
            return True
        finally:
            self._oplock.release()

    def cancel(self) -> None:
        with self._state_lock:
            if self._state == CLOSED:
                raise DriverClosed("el driver está cerrado")
            if self._state == LOST:
                raise ConnectionLost(f"la conexión se perdió: {self._lost_reason}")
            if self._busy == 0:
                return
            self._cancel_requested = True
        try:
            self._send_cancel()
        except DriverError:
            raise
        except Exception as exc:
            raise CancelFailed(self._scrub(f"no se pudo cancelar: {exc}")) from None

    def close(self) -> None:
        with self._state_lock:
            if self._state == CLOSED or self._closing:
                return
            self._closing = True
            busy = self._busy > 0
            was_open = self._state == OPEN
        if busy and was_open:
            try:
                self.cancel()
            except DriverError:
                log.debug("la cancelación al cerrar falló", exc_info=True)
        acquired = self._oplock.acquire(timeout=5.0)
        try:
            if was_open:
                try:
                    self._release_active()
                except Exception:  # noqa: BLE001
                    log.debug("fallo al liberar el cursor activo", exc_info=True)
            with self._state_lock:
                self._state = CLOSED
            try:
                self._raw.close()
            except Exception:  # noqa: BLE001
                log.debug("fallo al cerrar la conexión", exc_info=True)
        finally:
            if acquired:
                self._oplock.release()

    def __enter__(self) -> Driver:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

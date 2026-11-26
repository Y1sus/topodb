# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Cursor paginado sobre un cursor del servidor: nunca carga el resultado completo en memoria.
from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from tdb_contracts import Column, QueryResult

from tdb_driver.errors import CursorClosed, DriverError
from tdb_driver.values import row_to_stable

if TYPE_CHECKING:
    from tdb_driver.base import Driver

log = logging.getLogger("tdb_driver")


@dataclass(frozen=True)
class DatabaseSwitch:
    """La sentencia cambió la base activa. `database=None`: no se pudo determinar cuál quedó."""

    database: str | None
    lost: bool = False


class RawResult(Protocol):
    columns: tuple[Column, ...]
    rowcount: int | None
    prime: bool
    # opcional: `warnings: Sequence[str]` con las advertencias crudas del servidor
    # opcional: `database_switch: DatabaseSwitch` si la sentencia cambió la base activa

    def fetchmany(self, n: int) -> Sequence[Sequence[Any]]: ...

    def close(self, *, abort: bool = False) -> None: ...


class Cursor:
    def __init__(
        self,
        driver: Driver,
        raw: RawResult,
        *,
        fetch_size: int,
        elapsed: float,
        pending: Sequence[Sequence[Any]] = (),
        exhausted: bool = False,
        warnings: tuple[str, ...] = (),
    ) -> None:
        self._driver = driver
        self._raw = raw
        self._fetch_size = fetch_size
        self._pending: list[Sequence[Any]] = list(pending)
        self._exhausted = exhausted
        self._raw_closed = False
        self._closed = False
        self._id = f"cur-{uuid.uuid4().hex[:12]}"
        self.columns: tuple[Column, ...] = tuple(raw.columns)
        self._grows = bool(getattr(raw, "grows", False))
        self.rowcount: int | None = raw.rowcount
        self.elapsed: float = elapsed
        self.warnings: tuple[str, ...] = warnings
        self.database_switch: DatabaseSwitch | None = getattr(raw, "database_switch", None)

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def has_more(self) -> bool:
        return bool(self._pending) or not self._exhausted

    def fetch(self, n: int | None = None) -> QueryResult:
        size = self._fetch_size if n is None else n
        if not isinstance(size, int) or size < 1:
            raise ValueError("n debe ser un entero >= 1")
        if self._closed:
            raise CursorClosed("el cursor está cerrado")
        rows: list[Sequence[Any]] = []
        try:
            with self._driver._operation():
                self._fill(rows, size)
        except DriverError:
            self._abort()
            raise
        if not self.has_more:
            self._finish()
        if self._grows:
            self._widen(rows)
        return QueryResult(
            columns=self.columns,
            rows=tuple(row_to_stable(r) for r in rows),
            cursor=self._id if self.has_more else None,
            has_more=self.has_more,
        )

    def _widen(self, rows: list[Sequence[Any]]) -> None:
        """Solo MongoDB: ensancha las columnas y alinea las filas a las de la página."""
        width = max(len(self.columns), max((len(r) for r in rows), default=0))
        if width > len(self.columns):
            self.columns = tuple(self._raw.columns[:width])
        for i, r in enumerate(rows):
            if len(r) < width:
                rows[i] = (*r, *((None,) * (width - len(r))))

    def _fill(self, rows: list[Sequence[Any]], size: int) -> None:
        while len(rows) < size and (self._pending or not self._exhausted):
            need = size - len(rows)
            if self._pending:
                rows.extend(self._pending[:need])
                del self._pending[:need]
                continue
            chunk = min(need, self._fetch_size)
            got = self._raw.fetchmany(chunk)
            rows.extend(got)
            if len(got) < chunk:
                self._exhausted = True
        if len(rows) == size and not self._pending and not self._exhausted:
            peek = self._raw.fetchmany(1)
            if peek:
                self._pending.extend(peek)
            else:
                self._exhausted = True

    def _finish(self) -> None:
        if self._raw_closed:
            return
        self._raw_closed = True
        self._driver._detach(self)
        try:
            with self._driver._oplock:
                self._raw.close(abort=False)
        except Exception:  # noqa: BLE001
            log.debug("fallo al liberar el cursor", exc_info=True)

    def _abandon(self) -> None:
        self._closed = True
        if self._raw_closed:
            return
        self._raw_closed = True
        abandon = getattr(self._raw, "abandon", None)
        if abandon is not None:
            try:
                abandon()
            except Exception:  # noqa: BLE001
                log.debug("fallo al abandonar el cursor", exc_info=True)

    def _abort(self) -> None:
        if not self._driver._usable():
            self._abandon()
            return
        self._closed = True
        if self._raw_closed:
            return
        self._raw_closed = True
        self._driver._detach(self)
        try:
            with self._driver._oplock:
                self._raw.close(abort=False)
        except Exception:  # noqa: BLE001
            log.debug("fallo al abortar el cursor", exc_info=True)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._raw_closed:
            return
        self._raw_closed = True
        self._driver._detach(self)
        if not self._driver._usable():
            return
        try:
            with self._driver._oplock:
                self._raw.close(abort=not self._exhausted)
        except Exception:  # noqa: BLE001
            log.debug("fallo al cerrar el cursor", exc_info=True)

    def __enter__(self) -> Cursor:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

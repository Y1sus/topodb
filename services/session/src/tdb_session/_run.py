# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ejecución de un plan en un hilo: una sentencia a la vez, políticas de fallo y cancelación.
from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from tdb_contracts import HistoryOutcome, Statement, StatementReport, clean_warnings
from tdb_driver import ConnectionLost, DatabaseSwitch, DriverClosed, QueryCancelled

from tdb_session._cursor import SessionCursor
from tdb_session.api import (
    OnFailure,
    RunFinished,
    RunStatus,
    SessionEvent,
    StatementFinished,
    StatementStarted,
)

log = logging.getLogger("tdb_session")
UNKNOWN_DATABASE = "no se pudo determinar la base activa tras USE: se reporta como desconocida"


class Run:
    """RunHandle: bandera propia más driver.cancel() (el cancel puede caer entre sentencias)."""

    def __init__(self, run_id: int, driver: Any) -> None:
        self.run_id = run_id
        self._driver = driver
        self._cancel = threading.Event()
        self._finished = threading.Event()
        self._result: RunFinished | None = None
        self.thread: threading.Thread | None = None

    @property
    def done(self) -> bool:
        return self._finished.is_set()

    @property
    def cancel_requested(self) -> bool:
        return self._cancel.is_set()

    def cancel(self) -> None:
        if self._finished.is_set():
            return
        self._cancel.set()
        try:
            self._driver.cancel()
        except Exception:  # noqa: BLE001
            log.debug("driver.cancel() falló o no aplica")

    def wait(self, timeout: float | None = None) -> RunFinished | None:
        if not self._finished.wait(timeout):
            return None
        return self._result

    def complete(self, result: RunFinished) -> None:
        self._result = result
        self._finished.set()


@dataclass
class Outcome:
    status: RunStatus = RunStatus.COMPLETED
    message: str = ""
    lost: bool = False
    reports: list[StatementReport] = field(default_factory=list)
    database_unknown: bool = False


@dataclass(frozen=True)
class RunContext:
    run: Run
    driver: Any
    statements: tuple[Statement, ...]
    on_failure: OnFailure
    fetch_size: int
    emit: Callable[[SessionEvent], None]
    scrub: Callable[[object], str]
    gate: Callable[[], None]
    on_lost: Callable[[str], None]
    on_database: Callable[[str | None], None]
    record: Callable[[int, HistoryOutcome, StatementReport | None], None] | None = None
    dependencies: Mapping[int, tuple[int, ...]] = field(default_factory=dict)


def _dependency_message(failed: int, blocked: int, total: int) -> str:
    return (
        f"la sentencia {failed + 1} de {total} falló y la {blocked + 1} depende de ella "
        "(cadena SET/PREPARE/EXECUTE): se aborta la ejecución sin enviarla, porque correría "
        "con un valor o una sentencia preparada anterior"
    )


def _error_text(ctx: RunContext, exc: BaseException) -> str:
    detail = ctx.scrub(exc).strip()
    name = type(exc).__name__
    return f"{name}: {detail}" if detail else name


def _rows_affected(count: Any) -> int | None:
    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
        return count
    return None


def _warnings(ctx: RunContext, cursor: Any) -> tuple[str, ...]:
    found = getattr(cursor, "warnings", ())
    if not isinstance(found, (list, tuple)):
        return ()
    return clean_warnings([ctx.scrub(w) for w in found if isinstance(w, str)])


def apply_switch(
    cursor: Any, on_database: Callable[[str | None], None], out: Outcome
) -> tuple[str, ...]:
    """Propaga el cambio de base que informe el driver; devuelve las advertencias propias."""
    switch = getattr(cursor, "database_switch", None)
    if not isinstance(switch, DatabaseSwitch):
        return ()
    out.lost = out.lost or switch.lost
    on_database(switch.database)
    if switch.database is not None:
        return ()
    out.database_unknown = True
    return (UNKNOWN_DATABASE,)


def _elapsed(cursor: Any, wall: float) -> float:
    value = getattr(cursor, "elapsed", None)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return max(0.0, float(value))
    return max(0.0, wall)


def execute(ctx: RunContext, out: Outcome) -> None:
    """Corre el plan y llena `out`; nunca lanza (salvo BaseException)."""
    driver, run, total = ctx.driver, ctx.run, len(ctx.statements)
    rollback_mode = ctx.on_failure is OnFailure.ROLLBACK
    own_tx = False
    user_tx = False
    previous: SessionCursor | None = None
    failures = 0
    failed: set[int] = set()
    recorded = 0
    try:
        if rollback_mode:
            user_tx = bool(driver.in_transaction)
            if not user_tx:
                driver.begin()
                own_tx = True
        for index, statement in enumerate(ctx.statements):
            if run.cancel_requested:
                out.status = RunStatus.CANCELLED
                break
            broken = [j for j in ctx.dependencies.get(index, ()) if j in failed]
            if broken:
                out.status = RunStatus.FAILED
                out.message = _dependency_message(broken[0], index, total)
                break
            if previous is not None:
                previous.close()
                previous = None
            ctx.emit(StatementStarted(run.run_id, index, total, statement))
            t0 = time.perf_counter()
            error: str | None = None
            cursor: Any = None
            cancelled = False
            try:
                cursor = driver.execute(statement, fetch_size=ctx.fetch_size)
            except ConnectionLost as exc:
                out.lost = True
                error = _error_text(ctx, exc)
            except QueryCancelled as exc:
                cancelled = True
                error = _error_text(ctx, exc)
            except Exception as exc:  # noqa: BLE001
                cancelled = run.cancel_requested
                error = _error_text(ctx, exc)
            wall = time.perf_counter() - t0
            switched = apply_switch(cursor, ctx.on_database, out)
            result: SessionCursor | None = None
            if cursor is not None:
                if getattr(cursor, "columns", ()):
                    result = SessionCursor(cursor, ctx.gate, ctx.on_lost)
                    previous = result
                else:
                    _close(cursor)
            report = StatementReport(
                statement=statement,
                elapsed=_elapsed(cursor, wall),
                rows_affected=_rows_affected(getattr(cursor, "rowcount", None)),
                error=error,
                warnings=clean_warnings([*switched, *_warnings(ctx, cursor)]),
            )
            out.reports.append(report)
            if ctx.record is not None:
                outcome = (
                    HistoryOutcome.CANCELLED
                    if cancelled and not out.lost
                    else HistoryOutcome.FAILED
                    if error is not None
                    else HistoryOutcome.COMPLETED
                )
                ctx.record(index, outcome, report)
                recorded = index + 1
            ctx.emit(StatementFinished(run.run_id, index, total, report, result))
            if out.lost:
                out.status = RunStatus.FAILED
                out.message = f"se perdió la conexión en la sentencia {index + 1} de {total}"
                break
            if cancelled:
                out.status = RunStatus.CANCELLED
                break
            if error is not None:
                failures += 1
                failed.add(index)
                out.status = RunStatus.FAILED
                if ctx.on_failure is not OnFailure.CONTINUE:
                    out.message = f"la sentencia {index + 1} de {total} falló: {error}"
                    break
        if failures and not out.message:
            out.message = f"{failures} de {total} sentencias fallaron"
    except ConnectionLost as exc:
        out.lost = True
        out.status = RunStatus.FAILED
        out.message = f"se perdió la conexión: {_error_text(ctx, exc)}"
    except Exception as exc:  # noqa: BLE001
        out.status = RunStatus.FAILED
        out.message = f"error en la ejecución: {_error_text(ctx, exc)}"
    if rollback_mode and not out.lost:
        _close_transaction(ctx, out, own_tx=own_tx, user_tx=user_tx)
    if out.lost and previous is not None:
        previous.close()
    if out.status is RunStatus.CANCELLED and not out.message:
        out.message = "ejecución cancelada"
    if out.database_unknown:
        out.message = "; ".join(filter(None, (out.message, UNKNOWN_DATABASE)))
    if ctx.record is not None:
        for index in range(recorded, total):
            ctx.record(index, HistoryOutcome.CANCELLED, None)


def _close_transaction(ctx: RunContext, out: Outcome, *, own_tx: bool, user_tx: bool) -> None:
    ok = out.status is RunStatus.COMPLETED and not ctx.run.cancel_requested
    if ok and not own_tx:
        return
    if not ok and out.status is RunStatus.COMPLETED:
        out.status = RunStatus.CANCELLED
        out.message = "ejecución cancelada"
    wants_rollback = (not ok) and (own_tx or (user_tx and out.status is RunStatus.FAILED))
    try:
        if wants_rollback:
            ctx.driver.rollback()
            out.message = f"{out.message} (se hizo rollback)".strip()
        elif ok:
            ctx.driver.commit()
    except ConnectionLost as exc:
        out.lost = True
        out.status = RunStatus.FAILED
        out.message = f"se perdió la conexión al cerrar la transacción: {_error_text(ctx, exc)}"
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, DriverClosed):
            return
        out.status = RunStatus.FAILED
        step = "rollback" if wants_rollback else "commit"
        out.message = f"falló el {step}: {_error_text(ctx, exc)}"
        if not wants_rollback:
            try:
                ctx.driver.rollback()
                out.message += " (se hizo rollback)"
            except Exception:  # noqa: BLE001
                log.debug("rollback tras commit fallido también falló")


def _close(cursor: Any) -> None:
    try:
        cursor.close()
    except Exception:  # noqa: BLE001
        log.debug("fallo al cerrar el resultado")


__all__ = ["Outcome", "Run", "RunContext", "execute"]

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Exporta un plan de una sola sentencia: pagina el cursor del driver hacia export_pages.
from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tdb_contracts import HistoryOutcome, QueryResult, Statement, StatementKind, StatementReport
from tdb_driver import ConnectionLost, QueryCancelled
from tdb_export import ExportCancelled, ExportError, ExportExists, export_pages

from tdb_session._run import UNKNOWN_DATABASE, Outcome, Run, _error_text, apply_switch
from tdb_session.api import ExportFinished, ExportProgress, RunStatus, SessionEvent

log = logging.getLogger("tdb_session")
EXPORTABLE = (StatementKind.SELECT, StatementKind.OTHER)


@dataclass(frozen=True)
class ExportContext:
    run: Run
    driver: Any
    statement: Statement
    path: Path
    fmt: str
    overwrite: bool
    fetch_size: int
    emit: Callable[[SessionEvent], None]
    scrub: Callable[[object], str]
    on_database: Callable[[str | None], None]
    record: Callable[[HistoryOutcome, StatementReport], None] | None = None


class _NoResult(Exception):
    pass


def _pages(cursor: Any, fetch_size: int) -> Iterator[QueryResult]:
    try:
        while True:
            page = cursor.fetch(fetch_size)
            yield page
            if not page.has_more:
                return
    finally:
        try:
            cursor.close()
        except Exception:  # noqa: BLE001
            log.debug("fallo al cerrar el cursor de exportación")


def execute_export(ctx: ExportContext, out: Outcome) -> None:
    """Exporta y llena `out`; emite ExportFinished y registra el historial. Nunca lanza."""
    run = ctx.run
    started = time.monotonic()
    progress = 0
    path, rows, size = str(ctx.path), 0, 0
    error: str | None = None
    cursor: Any = None
    outcome = HistoryOutcome.COMPLETED
    try:
        if run.cancel_requested:
            raise ExportCancelled("exportación cancelada")
        if not ctx.overwrite and os.path.lexists(ctx.path):
            raise ExportExists(str(ctx.path))
        cursor = ctx.driver.execute(ctx.statement, fetch_size=ctx.fetch_size)
        apply_switch(cursor, ctx.on_database, out)
        if not getattr(cursor, "columns", ()):
            raise _NoResult("la sentencia no devolvió un resultado exportable")

        def on_progress(count: int) -> None:
            nonlocal progress
            progress = count
            ctx.emit(ExportProgress(run.run_id, count))

        report = export_pages(
            _pages(cursor, ctx.fetch_size),
            ctx.path,
            ctx.fmt,
            overwrite=ctx.overwrite,
            cancel=lambda: run.cancel_requested,
            on_progress=on_progress,
        )
        path, rows, size = str(report.path), report.rows, report.bytes
    except ConnectionLost as exc:
        out.lost = True
        error = f"se perdió la conexión: {_error_text(ctx, exc)}"
        outcome = HistoryOutcome.FAILED
    except (ExportCancelled, QueryCancelled) as exc:
        error = "exportación cancelada" if isinstance(exc, ExportCancelled) else str(exc)
        outcome = HistoryOutcome.CANCELLED
    except ExportExists:
        error = f"el destino ya existe: {ctx.path}"
        outcome = HistoryOutcome.FAILED
    except (ExportError, _NoResult) as exc:
        error = ctx.scrub(exc).strip() or type(exc).__name__
        outcome = HistoryOutcome.FAILED
    except Exception as exc:  # noqa: BLE001
        if run.cancel_requested:
            error, outcome = "exportación cancelada", HistoryOutcome.CANCELLED
        else:
            error, outcome = _error_text(ctx, exc), HistoryOutcome.FAILED
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:  # noqa: BLE001
                log.debug("fallo al cerrar el cursor de exportación")
    seconds = max(0.0, time.monotonic() - started)
    if error is not None:
        rows = progress
    out.status = {
        HistoryOutcome.COMPLETED: RunStatus.COMPLETED,
        HistoryOutcome.CANCELLED: RunStatus.CANCELLED,
    }.get(outcome, RunStatus.FAILED)
    if error is not None:
        out.message = error
    if out.database_unknown:
        out.message = "; ".join(filter(None, (out.message, UNKNOWN_DATABASE)))
    report_row = StatementReport(ctx.statement, seconds, rows if error is None else None, error)
    out.reports.append(report_row)
    if ctx.record is not None:
        ctx.record(outcome, report_row)
    ctx.emit(ExportFinished(run.run_id, path, rows, size, seconds, error))

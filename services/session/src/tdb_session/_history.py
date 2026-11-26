# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Registro en el historial: una HistoryEntry por sentencia; si el recorder falla, todo sigue.
from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime

from tdb_contracts import Action, Decision, HistoryEntry, HistoryOutcome, Statement, StatementReport

from tdb_session.api import HistoryFailed, RunPlan, SessionEvent

Recorder = Callable[[HistoryEntry], None]
Clock = Callable[[], datetime]
NOT_RUN = "no se ejecutó: la ejecución se detuvo antes de llegar a esta sentencia"


def utc_now() -> datetime:
    return datetime.now(UTC)


def format_ts(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def action_for(plan: RunPlan, index: int, decisions: tuple[Decision, ...] | None = None) -> Action:
    found = plan.decision.decisions if decisions is None else decisions
    return found[index].action if index < len(found) else plan.action


class HistoryWriter:
    """Serializa las escrituras al recorder y convierte sus fallos en HistoryFailed."""

    def __init__(
        self,
        recorder: Recorder | None,
        clock: Clock | None,
        connection_id: str,
        environment: str,
        emit: Callable[[SessionEvent], None],
    ) -> None:
        self._recorder = recorder
        self._clock = clock or utc_now
        self._connection_id = connection_id
        self._environment = environment
        self._emit = emit
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self._recorder is not None

    def statement(
        self,
        statement: Statement,
        action: Action,
        outcome: HistoryOutcome,
        *,
        confirmed: bool = False,
        report: StatementReport | None = None,
        error: str | None = None,
        redacted: bool = False,
    ) -> None:
        recorder = self._recorder
        if recorder is None:
            return
        failure: str | None = None
        with self._lock:
            try:
                entry = HistoryEntry(
                    ts=format_ts(self._clock()),
                    connection_id=self._connection_id,
                    environment=self._environment,
                    text=statement.text,
                    kind=statement.kind,
                    outcome=outcome,
                    action=action,
                    risks=statement.risks,
                    tables=statement.tables,
                    confirmed=confirmed,
                    redacted=redacted,
                    rows_affected=None if report is None else report.rows_affected,
                    elapsed=None if report is None else report.elapsed,
                    error=error if report is None else report.error,
                )
                recorder(entry)
            except Exception as exc:  # noqa: BLE001
                failure = f"no se pudo registrar en el historial ({type(exc).__name__})"
        if failure is not None:
            self._emit(HistoryFailed(failure))

    def plan(
        self,
        plan: RunPlan,
        outcome: HistoryOutcome,
        *,
        decisions: tuple[Decision, ...] | None = None,
    ) -> None:
        if self._recorder is None:
            return
        for index, statement in enumerate(plan.statements):
            self.statement(statement, action_for(plan, index, decisions), outcome)

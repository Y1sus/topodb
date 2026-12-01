# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Sesión real: orquesta secrets, túnel y driver; única ruta hacia el driver es plan() + run().
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Self

from tdb_contracts import (
    Action,
    ChangeSet,
    Column,
    Connection,
    Decision,
    Engine,
    Environment,
    HistoryOutcome,
    Policy,
    SchemaSnapshot,
    ScriptDecision,
    Statement,
    StatementReport,
    stricter,
)
from tdb_driver import (
    ConnectionLost,
    DriverClosed,
    DriverError,
    QueryCancelled,
    TableDetail,
    open_driver,
    render_changes,
)
from tdb_guard import PolicyMismatch, evaluate_script
from tdb_secrets import Secret, SecretStore
from tdb_sqlparse import prepared_dependencies
from tdb_tunnel import make_tunnel

from tdb_session import _filter, _open, _table
from tdb_session._edits import EditTicket, confirm_text_of, history_statement, synthetic_statements
from tdb_session._export import EXPORTABLE, ExportContext, execute_export
from tdb_session._history import NOT_RUN, Clock, HistoryWriter, Recorder, action_for
from tdb_session._plan import statements_for
from tdb_session._run import Outcome, Run, RunContext, execute
from tdb_session.api import (
    Confirmation,
    ConfirmationRequired,
    ConnectFailed,
    DatabaseChanged,
    DatabaseError,
    EditFailed,
    EditResult,
    EventSink,
    ExportFormat,
    OnFailure,
    PasswordPrompt,
    PlanRejected,
    RunFinished,
    RunPlan,
    RunStatus,
    Scope,
    SessionBusy,
    SessionClosed,
    SessionError,
    SessionEvent,
    SessionState,
    StateChanged,
    StoredPasswordRejected,
    TunnelEvent,
)

log = logging.getLogger("tdb_session")
CLOSE_JOIN_S = 5.0
_ACTIVE = (SessionState.READY, SessionState.RUNNING)


class _BlockedNow(PlanRejected):
    """La re-evaluación del guard bloquea un plan que se emitió permitido; lleva las decisiones."""

    def __init__(self, message: str, decisions: tuple[Decision, ...]) -> None:
        super().__init__(message)
        self.decisions = decisions


class RealSession:
    def __init__(
        self,
        connection: Connection,
        environment: Environment,
        policy: Policy,
        *,
        on_event: EventSink | None,
        tunnel_factory: Callable[..., Any],
        driver_factory: Callable[..., Any],
        fetch_size: int,
        connect_timeout: float,
        recorder: Recorder | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.connection = connection
        self.environment = environment
        self.policy = policy
        self._sink = on_event
        self._tunnel_factory = tunnel_factory
        self._driver_factory = driver_factory
        self._fetch_size = fetch_size
        self._connect_timeout = connect_timeout
        self._lock = threading.RLock()
        self._state = SessionState.CONNECTING
        self._driver: Any | None = None
        self._tunnel: Any | None = None
        self._password: Secret | None = None
        self._remember = False
        self._chosen_db: str | None = None
        self._db_unknown = False
        self._passphrase: Secret | None = None
        self._run: Run | None = None
        self._plan: RunPlan | None = None
        self._plan_seq = 0
        self._edit_ticket: EditTicket | None = None
        self._run_seq = 0
        self._generation = 0
        self._op_busy = False
        self._closing = False
        self._closed_event = threading.Event()
        self._blocked_logged = 0
        self._history = HistoryWriter(recorder, clock, connection.id, environment.name, self._emit)

    def __repr__(self) -> str:
        return f"Session(connection={self.connection.id!r}, state={self._state.value})"

    # ---- eventos y estado ----

    def _emit(self, event: SessionEvent) -> None:
        sink = self._sink
        if sink is None:
            return
        try:
            sink(event)
        except Exception:  # noqa: BLE001
            log.debug("el consumidor de eventos lanzó una excepción")

    def _on_tunnel_event(self, event: Any) -> None:
        kind = getattr(event, "kind", "")
        self._emit(
            TunnelEvent(
                kind=str(getattr(kind, "value", kind)),
                message=_open.scrub(getattr(event, "message", ""), self._secrets()),
            )
        )

    def _secrets(self) -> tuple[Secret | None, ...]:
        return (self._password, self._passphrase)

    @property
    def state(self) -> SessionState:
        return self._state

    @property
    def read_only(self) -> bool:
        return self.policy.read_only

    @property
    def database(self) -> str | None:
        if self._db_unknown:
            return None
        driver = self._driver
        if driver is not None and self._state in _ACTIVE:
            try:
                live = driver.current_database()
            except Exception:  # noqa: BLE001
                live = None
            if live:
                return str(live)
        return self._chosen_db or self.connection.database

    @property
    def in_transaction(self) -> bool:
        driver = self._driver
        if driver is None or self._state not in _ACTIVE:
            return False
        try:
            return bool(driver.in_transaction)
        except Exception:  # noqa: BLE001
            return False

    def _mark_lost(self, message: str) -> bool:
        with self._lock:
            if self._state not in _ACTIVE:
                return False
            self._state = SessionState.LOST
        self._emit(StateChanged(SessionState.LOST, message))
        return True

    # ---- apertura ----

    def _establish(
        self, store: SecretStore | None = None, prompt: PasswordPrompt | None = None, *, fresh: bool
    ) -> None:
        self._emit(StateChanged(SessionState.CONNECTING))
        stored = False
        if fresh:
            resolved = _open.resolve_password(self.connection, store, prompt)
            self._password = resolved.secret
            self._remember = resolved.remember
            stored = resolved.stored
            self._passphrase = _open.resolve_passphrase(self.connection, store)
        try:
            resources = self._open_resources()
        except _open.AuthRejected:
            ref = self.connection.secret_ref
            if not (stored and prompt is not None and ref is not None):
                raise
            self._emit(StoredPasswordRejected(ref.ref))
            retry = _open.resolve_password(self.connection, None, prompt)
            self._password = retry.secret
            self._remember = retry.remember
            resources = self._open_resources()
        abandoned = recovered = False
        with self._lock:
            if self._closing or self._state is SessionState.CLOSED:
                abandoned = True
            else:
                self._driver, self._tunnel = resources.driver, resources.tunnel
                self._state = SessionState.READY
                recovered, self._db_unknown = self._db_unknown, False
        if abandoned:
            _open.close_quietly(resources.driver, resources.tunnel)
            raise SessionClosed("la sesión se cerró durante la conexión")
        self._emit(StateChanged(SessionState.READY))
        if recovered:
            self._emit(DatabaseChanged(self.database))
        if fresh and self._remember:
            self._remember = False
            self._emit(_open.persist_password(self.connection, store, self._password))

    def _open_resources(self) -> _open.Resources:
        return _open.establish(
            self.connection,
            self.policy.read_only,
            self._password,
            self._passphrase,
            tunnel_factory=self._tunnel_factory,
            driver_factory=self._driver_factory,
            connect_timeout=self._connect_timeout,
            on_tunnel_event=self._on_tunnel_event,
            database=self._chosen_db,
        )

    def _fail_open(self, exc: ConnectFailed) -> None:
        with self._lock:
            if self._state is SessionState.CLOSED:
                return
            self._state = SessionState.LOST if self._generation else SessionState.CLOSED
        self._emit(StateChanged(self._state, str(exc)))

    # ---- planificación ----

    def plan(
        self,
        script: str,
        scope: Scope,
        *,
        start: int = 0,
        end: int | None = None,
        cursor: int = 0,
    ) -> RunPlan:
        if self._state is SessionState.CLOSED:
            raise SessionClosed("la sesión está cerrada")
        environment, policy = self.environment, self.policy
        statements = statements_for(
            script, Scope(scope), self.connection.engine, start=start, end=end, cursor=cursor
        )
        try:
            decision = (
                ScriptDecision(Action.ALLOW, ())
                if not statements
                else evaluate_script(statements, environment, policy)
            )
        except PolicyMismatch as exc:
            raise SessionError(str(exc)) from None
        with self._lock:
            self._plan_seq += 1
            plan = RunPlan(self._plan_seq, script, Scope(scope), statements, decision)
            self._plan = plan
            if plan.blocked:
                self._blocked_logged = plan.plan_id
        if plan.blocked:
            self._history.plan(plan, HistoryOutcome.BLOCKED)
        return plan

    def statements(
        self,
        script: str,
        scope: Scope = Scope.ALL,
        *,
        start: int = 0,
        end: int | None = None,
        cursor: int = 0,
    ) -> tuple[Statement, ...]:
        """Segmenta y clasifica como `plan()`, sin plan, sin historial y sin consumir ids."""
        if self._state is SessionState.CLOSED:
            raise SessionClosed("la sesión está cerrada")
        return statements_for(
            script, Scope(scope), self.connection.engine, start=start, end=end, cursor=cursor
        )

    def record_declined(self, plan: RunPlan) -> None:
        if self._state is SessionState.CLOSED or self._closing:
            raise SessionClosed("la sesión está cerrada")
        if plan is not self._plan:
            raise PlanRejected("plan ajeno a esta sesión o ya reemplazado por uno más nuevo")
        if not plan.empty and not plan.blocked:
            self._history.plan(plan, HistoryOutcome.DECLINED)

    # ---- ejecución ----

    def _check_idle(self, *, lost: type[SessionError] = SessionError) -> None:
        state = self._state
        if state is SessionState.CLOSED or self._closing:
            raise SessionClosed("la sesión está cerrada")
        if state in (SessionState.RUNNING, SessionState.CONNECTING) or self._op_busy:
            raise SessionBusy("hay una operación en curso en esta sesión")
        if state is SessionState.LOST:
            raise lost("la conexión se perdió: usa reconnect()")

    def _authorize(self, plan: RunPlan, confirmation: Confirmation | None) -> Action:
        if plan is not self._plan:
            raise PlanRejected("plan ajeno a esta sesión o ya reemplazado por uno más nuevo")
        if plan.empty:
            raise PlanRejected("el plan está vacío: no hay nada que ejecutar")
        if plan.blocked:
            raise PlanRejected("el plan está bloqueado por la política del ambiente")
        failure: str | None = None
        try:
            current = evaluate_script(plan.statements, self.environment, self.policy)
        except Exception as exc:  # noqa: BLE001
            failure = f"no se pudo re-evaluar el plan ({type(exc).__name__})"
        if failure is not None:
            raise PlanRejected(failure)
        if current.action is Action.BLOCK:
            raise _BlockedNow("la política actual bloquea el plan", current.decisions)
        if current.action > plan.action:
            raise PlanRejected("la política cambió: el plan exige ahora más confirmación")
        required = stricter(plan.action, current.action)
        if required is Action.ALLOW:
            return required
        if not isinstance(confirmation, Confirmation) or confirmation.plan_id != plan.plan_id:
            raise PlanRejected("el plan exige confirmación de este mismo plan")
        if required is Action.CONFIRM_TYPING_NAME:
            expected = plan.confirm_text
            typed = confirmation.typed
            if not isinstance(expected, str) or not isinstance(typed, str) or typed != expected:
                raise PlanRejected("el texto de confirmación no coincide")
            for decision in current.decisions:
                if decision.confirm_text is not None and decision.confirm_text != expected:
                    raise PlanRejected("el texto de confirmación cambió con la política")
        return required

    def run(
        self,
        plan: RunPlan,
        confirmation: Confirmation | None = None,
        *,
        on_failure: OnFailure = OnFailure.STOP,
    ) -> Run:
        on_failure = OnFailure(on_failure)

        def build(run: Run, driver: Any, confirmed: bool) -> Callable[[Outcome], None]:
            generation = self._generation
            ctx = RunContext(
                run=run,
                driver=driver,
                statements=plan.statements,
                on_failure=on_failure,
                fetch_size=self._fetch_size,
                emit=self._emit,
                scrub=lambda text: _open.scrub(text, self._secrets()),
                gate=lambda: self._gate(generation),
                on_lost=self._mark_lost,
                on_database=self._database_switched,
                record=self._statement_recorder(plan, confirmed) if self._history.enabled else None,
                dependencies=prepared_dependencies(plan.statements, self.connection.engine),
            )
            return lambda out: execute(ctx, out)

        return self._launch(plan, confirmation, build)

    def export(
        self,
        plan: RunPlan,
        confirmation: Confirmation | None = None,
        *,
        path: Path,
        fmt: ExportFormat,
        overwrite: bool = False,
    ) -> Run:
        fmt = ExportFormat(fmt)
        target = Path(path)

        def shape(candidate: RunPlan) -> None:
            if len(candidate.statements) != 1 or candidate.statements[0].kind not in EXPORTABLE:
                raise PlanRejected(
                    "exportar requiere un plan con exactamente una sentencia que devuelva resultado"
                )

        def build(run: Run, driver: Any, confirmed: bool) -> Callable[[Outcome], None]:
            statement = plan.statements[0]
            record = None
            if self._history.enabled:

                def record(outcome: HistoryOutcome, report: Any) -> None:
                    self._history.statement(
                        statement,
                        action_for(plan, 0),
                        outcome,
                        confirmed=confirmed,
                        report=report,
                    )

            ctx = ExportContext(
                run=run,
                driver=driver,
                statement=statement,
                path=target,
                fmt=fmt.value,
                overwrite=bool(overwrite),
                fetch_size=self._fetch_size,
                emit=self._emit,
                scrub=lambda text: _open.scrub(text, self._secrets()),
                on_database=self._database_switched,
                record=record,
            )
            return lambda out: execute_export(ctx, out)

        return self._launch(plan, confirmation, build, shape=shape)

    def _launch(
        self,
        plan: RunPlan,
        confirmation: Confirmation | None,
        build: Callable[[Run, Any, bool], Callable[[Outcome], None]],
        *,
        shape: Callable[[RunPlan], None] | None = None,
    ) -> Run:
        try:
            with self._lock:
                self._check_idle(lost=PlanRejected)
                required = self._authorize(plan, confirmation)
                if shape is not None:
                    shape(plan)
                self._run_seq += 1
                driver = self._driver
                run = Run(self._run_seq, driver)
                task = build(run, driver, required is not Action.ALLOW)
                thread = threading.Thread(
                    target=self._worker, args=(run, task), name=f"tdb-run-{run.run_id}", daemon=True
                )
                run.thread = thread
                self._run = run
                self._state = SessionState.RUNNING
                thread.start()
        except _BlockedNow as exc:
            self._log_blocked(plan, exc.decisions)
            raise PlanRejected(str(exc)) from None
        return run

    def _log_blocked(self, plan: RunPlan, decisions: tuple[Decision, ...]) -> None:
        with self._lock:
            if self._blocked_logged == plan.plan_id:
                return
            self._blocked_logged = plan.plan_id
        self._history.plan(plan, HistoryOutcome.BLOCKED, decisions=decisions)

    def _statement_recorder(
        self, plan: RunPlan, confirmed: bool
    ) -> Callable[[int, HistoryOutcome, Any], None]:
        def record(index: int, outcome: HistoryOutcome, report: Any) -> None:
            self._history.statement(
                plan.statements[index],
                action_for(plan, index),
                outcome,
                confirmed=confirmed,
                report=report,
                error=None if report is not None else NOT_RUN,
            )

        return record

    def _worker(self, run: Run, task: Callable[[Outcome], None]) -> None:
        out = Outcome()
        self._emit(StateChanged(SessionState.RUNNING))
        try:
            task(out)
        except BaseException as exc:  # noqa: BLE001
            out.status = RunStatus.FAILED
            out.message = f"error interno en la ejecución ({type(exc).__name__})"
        finally:
            self._finish(run, out)

    def _finish(self, run: Run, out: Outcome) -> None:
        finished = RunFinished(run.run_id, out.status, tuple(out.reports), out.message)
        announce: StateChanged | None = None
        with self._lock:
            if self._run is run:
                self._run = None
            if self._state is SessionState.RUNNING:
                if out.lost:
                    self._state = SessionState.LOST
                    announce = StateChanged(SessionState.LOST, out.message)
                else:
                    self._state = SessionState.READY
                    announce = StateChanged(SessionState.READY)
            if self._closing:
                announce = None
        try:
            if announce is not None:
                self._emit(announce)
            self._emit(finished)
        finally:
            run.complete(finished)

    def _gate(self, generation: int) -> None:
        if self._state is SessionState.CLOSED or self._closing:
            raise SessionClosed("la sesión se cerró: el resultado ya no está disponible")
        if self._state is SessionState.LOST:
            raise SessionError("la conexión se perdió: el resultado ya no está disponible")
        if generation != self._generation:
            raise SessionError("la sesión se reconectó: el resultado ya no está disponible")

    def cancel(self) -> None:
        with self._lock:
            run, driver, busy = self._run, self._driver, self._op_busy
        if run is not None:
            run.cancel()
        elif busy and driver is not None:
            try:
                driver.cancel()
            except Exception:  # noqa: BLE001
                log.debug("driver.cancel() falló o no aplica")

    # ---- operaciones sobre el driver (sin SQL del usuario) ----

    def _op(self, fn: Callable[[Any], Any]) -> Any:
        with self._lock:
            self._check_idle()
            driver = self._driver
            self._op_busy = True
        try:
            return fn(driver)
        except ConnectionLost as exc:
            self._mark_lost(_open.scrub(exc, self._secrets()))
            raise
        finally:
            with self._lock:
                self._op_busy = False

    def list_databases(self) -> list[str]:
        return self._op(lambda d: d.list_databases())

    def schema_snapshot(self, database: str | None = None) -> SchemaSnapshot:
        return self._op(lambda d: d.schema_snapshot(database))

    def list_schemas(self, database: str | None = None) -> list[str]:
        def run(driver: Any) -> list[str]:
            active = driver.current_database()
            if (
                database is not None
                and Engine(self.connection.engine) is Engine.POSTGRESQL
                and active is not None
                and database != active
            ):
                raise DatabaseError(
                    f"PostgreSQL no consulta la base {database!r} desde la conexión a "
                    f"{active!r}: cambia de base con use_database primero"
                )
            return driver.list_schemas(database)

        return self._op(run)

    def list_tables(self, database: str | None = None) -> list[str]:
        return self._op(lambda d: d.list_tables(database))

    def list_views(self, database: str | None = None) -> list[str]:
        return self._op(lambda d: d.list_views(database))

    def describe(self, table: str, database: str | None = None) -> list[Column]:
        return self._op(lambda d: d.describe(table, database))

    def table_info(self, table: str, database: str | None = None) -> TableDetail:
        return self._op(lambda d: d.table_info(table, database))

    def table_ddl(self, table: str, database: str | None = None) -> str:
        return self._op(lambda d: d.table_ddl(table, database))

    def _check_open(self) -> None:
        if self._state is SessionState.CLOSED or self._closing:
            raise SessionClosed("la sesión está cerrada")

    def select_table_sql(
        self,
        table: str,
        database: str | None = None,
        *,
        where: str = "",
        order_by: str = "",
        limit: int | None = 200,
        offset: int = 0,
    ) -> str:
        self._check_open()
        return _table.select_table_sql(
            self.connection.engine,
            table,
            database,
            where=where,
            order_by=order_by,
            limit=limit,
            offset=offset,
        )

    def filter_condition(
        self, column: str, values: Sequence[object], *, base: str = "", column_type: str = ""
    ) -> str:
        self._check_open()
        return _filter.filter_condition(
            self.connection.engine, column, values, base=base, column_type=column_type
        )

    def truncate_table_sql(self, table: str, database: str | None = None) -> str:
        self._check_open()
        return _table.truncate_table_sql(self.connection.engine, table, database)

    def drop_table_sql(self, table: str, database: str | None = None) -> str:
        self._check_open()
        return _table.drop_table_sql(self.connection.engine, table, database)

    def drop_view_sql(self, view: str, database: str | None = None) -> str:
        self._check_open()
        return _table.drop_view_sql(self.connection.engine, view, database)

    def count_rows_sql(self, table: str, database: str | None = None) -> str:
        self._check_open()
        return _table.count_rows_sql(self.connection.engine, table, database)

    def use_database(self, name: str) -> None:
        if not isinstance(name, str) or not name.strip():
            raise DatabaseError("el nombre de la base debe ser un texto no vacío")

        def switch(driver: Any) -> None:
            if driver.in_transaction:
                raise DatabaseError("no se puede cambiar de base con una transacción abierta")
            driver.use_database(name)

        try:
            self._op(switch)
        except (ConnectionLost, DriverClosed, SessionError):
            raise
        except (DriverError, ValueError) as exc:
            raise DatabaseError(_open.scrub(exc, self._secrets())) from None
        self._database_switched(name)

    def _database_switched(self, name: str | None) -> None:
        """La base activa cambió; None: no se sabe cuál es y reconnect no reabre ninguna previa."""
        with self._lock:
            self._chosen_db = name
            self._db_unknown = name is None
            self._plan = None
            self._edit_ticket = None
        self._emit(DatabaseChanged(name))

    # ---- edición de filas ----

    def preview_edits(self, change_set: ChangeSet) -> tuple[str, ...]:
        self._check_open()
        return self._render_edits(change_set)

    def _render_edits(self, change_set: ChangeSet) -> tuple[str, ...]:
        if not isinstance(change_set, ChangeSet):
            raise TypeError("change_set debe ser ChangeSet")
        try:
            return render_changes(self.connection.engine, change_set)
        except (DriverError, ValueError) as exc:
            raise EditFailed(_open.scrub(exc, self._secrets())) from None

    def apply_edits(
        self, change_set: ChangeSet, confirmation: Confirmation | None = None
    ) -> EditResult:
        self._check_open()
        with self._lock:
            self._check_idle()
        texts = self._render_edits(change_set)
        statements = synthetic_statements(change_set, texts)
        try:
            current = evaluate_script(statements, self.environment, self.policy)
        except PolicyMismatch as exc:
            raise SessionError(str(exc)) from None
        hist, redacted = history_statement(
            self.connection.engine, change_set, lambda t: _open.scrub(t, self._secrets())
        )
        if current.action is Action.BLOCK:
            self._record_edits(hist, redacted, current, HistoryOutcome.BLOCKED, False)
            raise PlanRejected("la política del ambiente bloquea esta edición")
        confirmed = self._authorize_edits(change_set, current, confirmation)
        started = time.perf_counter()
        try:
            applied = self._op(lambda d: d.apply_changes(change_set))
        except (SessionError, DriverClosed):
            raise
        except Exception as exc:  # noqa: BLE001
            elapsed = time.perf_counter() - started
            message = _open.scrub(exc, self._secrets())
            outcome = (
                HistoryOutcome.CANCELLED
                if isinstance(exc, QueryCancelled)
                else HistoryOutcome.FAILED
            )
            self._record_edits(hist, redacted, current, outcome, confirmed, elapsed, None, message)
            if isinstance(exc, (ConnectionLost,)):
                raise
            if isinstance(exc, DriverError):
                raise EditFailed(message, getattr(exc, "index", None)) from None
            raise
        elapsed = time.perf_counter() - started
        self._record_edits(
            hist, redacted, current, HistoryOutcome.COMPLETED, confirmed, elapsed, applied
        )
        return EditResult(int(applied), texts, elapsed)

    def _authorize_edits(
        self, change_set: ChangeSet, current: ScriptDecision, confirmation: Confirmation | None
    ) -> bool:
        required = current.action
        if required is Action.ALLOW:
            return False
        expected = confirm_text_of(current)
        with self._lock:
            ticket = self._edit_ticket
            if confirmation is None:
                self._plan_seq += 1
                self._edit_ticket = EditTicket(self._plan_seq, change_set, required)
                raise ConfirmationRequired(
                    "la política del ambiente exige confirmar esta edición",
                    self._plan_seq,
                    required,
                    expected,
                )
            if (
                not isinstance(confirmation, Confirmation)
                or ticket is None
                or confirmation.plan_id != ticket.plan_id
                or ticket.change_set != change_set
            ):
                raise PlanRejected("la confirmación no corresponde a esta edición")
            if required > ticket.action:
                raise PlanRejected("la política cambió: la edición exige ahora más confirmación")
            if required is Action.CONFIRM_TYPING_NAME and (
                not isinstance(confirmation.typed, str) or confirmation.typed != expected
            ):
                raise PlanRejected("el texto de confirmación no coincide")
            self._edit_ticket = None
        return True

    def _record_edits(
        self,
        hist: Statement,
        redacted: bool,
        decision: ScriptDecision,
        outcome: HistoryOutcome,
        confirmed: bool,
        elapsed: float = 0.0,
        applied: int | None = None,
        error: str | None = None,
    ) -> None:
        if not self._history.enabled:
            return
        report = None
        if outcome is not HistoryOutcome.BLOCKED:
            report = StatementReport(hist, max(0.0, elapsed), applied, error)
        self._history.statement(
            hist,
            decision.action,
            outcome,
            confirmed=confirmed,
            report=report,
            redacted=redacted,
        )

    def begin(self) -> None:
        self._op(lambda d: d.begin())

    def commit(self) -> None:
        self._op(lambda d: d.commit())

    def rollback(self) -> None:
        self._op(lambda d: d.rollback())

    # ---- ciclo de vida ----

    def reconnect(self) -> None:
        with self._lock:
            self._check_idle_for_reconnect()
            old_driver, old_tunnel = self._driver, self._tunnel
            self._driver = self._tunnel = None
            self._generation += 1
            self._state = SessionState.CONNECTING
        _open.close_quietly(old_driver, old_tunnel)
        failure: ConnectFailed | None = None
        try:
            self._establish(fresh=False)
        except ConnectFailed as exc:
            failure = _open.plain(exc)
        if failure is not None:
            self._fail_open(failure)
            raise failure

    def _check_idle_for_reconnect(self) -> None:
        if self._state is SessionState.CLOSED or self._closing:
            raise SessionClosed("la sesión está cerrada")
        if self._state in (SessionState.RUNNING, SessionState.CONNECTING) or self._op_busy:
            raise SessionBusy("hay una operación en curso en esta sesión")

    def close(self) -> None:
        with self._lock:
            if self._closing or self._state is SessionState.CLOSED:
                first = False
            else:
                first = True
                self._closing = True
            run = self._run
        if not first:
            if not threading.current_thread().name.startswith("tdb-run-"):
                self._closed_event.wait(CLOSE_JOIN_S * 2)
            return
        if run is not None:
            run.cancel()
            if run.thread is not threading.current_thread():
                run.thread.join(CLOSE_JOIN_S)
        with self._lock:
            driver, tunnel = self._driver, self._tunnel
            self._driver = self._tunnel = None
            self._password = self._passphrase = None
            self._state = SessionState.CLOSED
            self._plan = None
            self._edit_ticket = None
        _open.close_quietly(driver, tunnel)
        self._emit(StateChanged(SessionState.CLOSED))
        self._closed_event.set()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def open_session(
    connection: Connection,
    environment: Environment,
    policy: Policy,
    *,
    secrets: SecretStore | None = None,
    password_prompt: PasswordPrompt | None = None,
    on_event: EventSink | None = None,
    tunnel_factory: Callable[..., Any] = make_tunnel,
    driver_factory: Callable[..., Any] = open_driver,
    fetch_size: int = 1000,
    connect_timeout: float = 10.0,
    store_factory: Callable[[], SecretStore] = SecretStore,
    recorder: Recorder | None = None,
    clock: Clock | None = None,
) -> RealSession:
    if policy.name != environment.policy:
        raise ConnectFailed(
            f"la política '{policy.name}' no es la del ambiente '{environment.name}' "
            f"('{environment.policy}')"
        )
    if connection.environment != environment.name:
        raise ConnectFailed(
            f"la conexión '{connection.id}' pertenece al ambiente '{connection.environment}', "
            f"no a '{environment.name}'"
        )
    if not isinstance(fetch_size, int) or fetch_size < 1:
        raise ValueError("fetch_size debe ser un entero >= 1")
    if connect_timeout <= 0:
        raise ValueError("connect_timeout debe ser > 0")
    session = RealSession(
        connection,
        environment,
        policy,
        on_event=on_event,
        tunnel_factory=tunnel_factory,
        driver_factory=driver_factory,
        fetch_size=fetch_size,
        connect_timeout=connect_timeout,
        recorder=recorder,
        clock=clock,
    )
    if secrets is None:
        try:
            secrets = store_factory()
        except Exception:  # noqa: BLE001
            secrets = None
    failure: ConnectFailed | None = None
    try:
        session._establish(secrets, password_prompt, fresh=True)
    except ConnectFailed as exc:
        failure = _open.plain(exc)
    if failure is not None:
        session._fail_open(failure)
        session._password = session._passphrase = None
        raise failure
    return session

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# FakeSession y fábrica falsa que cumplen el Protocol de tdb_session.api, en memoria y sin red.
from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tdb_contracts import (
    Action,
    Column,
    ColumnSchema,
    Connection,
    Decision,
    Engine,
    Environment,
    HistoryEntry,
    HistoryOutcome,
    IndexSchema,
    Policy,
    QueryResult,
    SchemaSnapshot,
    ScriptDecision,
    Statement,
    StatementKind,
    StatementReport,
    TableSchema,
)
from tdb_export import ExportCancelled, ExportError, export_pages
from tdb_session._plan import statements_for
from tdb_session.api import (
    Confirmation,
    ConfirmationRequired,
    ConnectCancelled,
    ConnectFailed,
    DatabaseChanged,
    DatabaseError,
    EditFailed,
    EditResult,
    ExportFinished,
    ExportFormat,
    ExportProgress,
    OnFailure,
    PasswordAnswer,
    PasswordCancelled,
    PlanRejected,
    RunFinished,
    RunPlan,
    RunStatus,
    Scope,
    SecretNotSaved,
    SecretSaved,
    SessionBusy,
    SessionClosed,
    SessionEvent,
    SessionState,
    StateChanged,
    StatementFinished,
    StatementStarted,
)

COLS = (Column("id", "int"), Column("name", "text"))
COUNT_COLS = (Column("count", "int"),)
COUNT_RE = re.compile(r"select\s+count\(\*\)", re.IGNORECASE)
LIMIT_RE = re.compile(r"\bLIMIT\s+(\d+)(?:\s+OFFSET\s+(\d+))?\s*;?\s*$")
MONGO_PAGE_RE = re.compile(r"\.skip\((\d+)\)\.limit\((\d+)\)")


ANALYZE_PREFIX = re.compile(
    r"^\s*(explain\s+analyze|explain\s*\(\s*analyze[^)]*\)|analyze)\s+", re.IGNORECASE
)


EXPLAIN_HEAD = re.compile(r"^\s*(explain|analyze)\b", re.IGNORECASE)


def inner_text(text: str) -> str:
    """El guard real clasifica EXPLAIN ANALYZE como la sentencia que ejecuta de verdad."""
    return ANALYZE_PREFIX.sub("", text, count=1)


def split_statements(script: str, lo: int = 0, hi: int | None = None) -> list[Statement]:
    hi = len(script) if hi is None else hi
    out: list[Statement] = []
    pos = lo
    while pos < hi:
        semi = script.find(";", pos, hi)
        end = hi if semi == -1 else semi + 1
        chunk = script[pos:end]
        text = chunk.strip()
        if text.strip(";").strip():
            start = pos + (len(chunk) - len(chunk.lstrip()))
            word = inner_text(text).split(None, 1)[0].lower().rstrip(";")
            kind = {
                "select": StatementKind.SELECT,
                "insert": StatementKind.INSERT,
                "update": StatementKind.UPDATE,
                "delete": StatementKind.DELETE,
                "drop": StatementKind.DDL,
                "create": StatementKind.DDL,
            }.get(word, StatementKind.OTHER)
            out.append(Statement(text=text, kind=kind, start=start, end=start + len(text)))
        pos = end
    return out


# Retrasa el final de cada ejecución: destapa las pruebas que no esperan a que termine.
FAKE_LAG = float(os.environ.get("TDB_FAKE_LAG", "0"))


class CursorClosed(Exception):
    """Réplica del error del driver al leer un cursor cerrado (la tui no importa el driver)."""


class FakeCursor:
    def __init__(self, rows: list[tuple[Any, ...]], columns=COLS, elapsed: float = 0.01) -> None:
        self.columns = tuple(columns)
        self.rowcount: int | None = len(rows)
        self.elapsed = elapsed
        self.closed = False
        self._rows = rows
        self._pos = 0
        self.fetch_calls: list[int | None] = []
        self.fail_fetch: Exception | None = None

    def fetch(self, n: int | None = None) -> QueryResult:
        self.fetch_calls.append(n)
        if self.closed:
            raise CursorClosed("el cursor está cerrado")
        if self.fail_fetch is not None:
            raise self.fail_fetch
        end = len(self._rows) if n is None else min(self._pos + n, len(self._rows))
        page = tuple(self._rows[self._pos : end])
        self._pos = end
        more = self._pos < len(self._rows)
        return QueryResult(self.columns, page, "tok" if more else None, more)

    def close(self) -> None:
        self.closed = True


def stamp_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class FakeHandle:
    def __init__(self, run_id: int, session: FakeSession) -> None:
        self.run_id = run_id
        self._session = session
        self._finished: RunFinished | None = None
        self._done = threading.Event()
        self.cancelled = False

    @property
    def done(self) -> bool:
        return self._done.is_set()

    def cancel(self) -> None:
        self.cancelled = True
        self._session.cancel_event.set()

    def wait(self, timeout: float | None = None) -> RunFinished | None:
        self._done.wait(timeout)
        return self._finished


@dataclass
class PlanCall:
    script: str
    scope: Scope
    start: int
    end: int | None
    cursor: int


@dataclass
class RunCall:
    plan: RunPlan
    confirmation: Confirmation | None
    on_failure: OnFailure


@dataclass
class ExportCall:
    plan: RunPlan
    confirmation: Confirmation | None
    path: Path
    fmt: ExportFormat
    overwrite: bool


@dataclass
class EditCall:
    change_set: Any
    confirmation: Confirmation | None


@dataclass
class Forced:
    action: Action = Action.ALLOW
    confirm_text: str | None = None
    reason: str = ""


class FakeSession:
    def __init__(
        self,
        connection: Connection,
        environment: Environment,
        policy: Policy,
        on_event: Callable[[SessionEvent], None] | None = None,
        *,
        latency: float = 0.0,
        rows: int = 5,
        forced: Forced | None = None,
        fail_on: str | None = None,
        batch: int = 0,
        batch_pause: float = 0.0,
        recorder: Callable[[HistoryEntry], Any] | None = None,
        meta_delay: float = 0.0,
        export_rows: int | None = None,
        export_latency: float = 0.0,
        columns: tuple[Column, ...] | None = None,
        row_data: list[tuple[Any, ...]] | None = None,
        strict_busy: bool = False,
        real_parse: bool = False,
        zero_on: str | None = None,
        warn_on: str | None = None,
    ) -> None:
        self.strict_busy = strict_busy
        self.busy_for: dict[str, int] = {}
        self.max_concurrent = 0
        self._active_meta = 0
        self._meta_lock = threading.Lock()
        self.views: dict[str, list[str]] = {}
        self.scopes: list[tuple[str, str | None]] = []  # (operación, `database=` recibido)
        self.infos: dict[str, TableSchema] = {}
        self.ddls: dict[str, str] = {}
        self.count_value = 42
        self.columns_out = tuple(columns) if columns else COLS
        self.row_data = row_data
        self.recorder = recorder
        self.meta_delay = meta_delay
        self.export_rows = export_rows
        self.export_latency = export_latency
        self.declined: list[RunPlan] = []
        self.executed: list[str] = []
        self.export_calls: list[ExportCall] = []
        self.snapshots: dict[str | None, SchemaSnapshot] = {}
        self.snapshot_calls: list[str | None] = []
        self.connection = connection
        self.environment = environment
        self.policy = policy
        self.on_event = on_event or (lambda ev: None)
        self.latency = latency
        self.n_rows = rows
        self.forced = forced
        self.fail_on = fail_on
        self.batch = batch
        self.batch_pause = batch_pause
        self.state_ = SessionState.READY
        self.in_transaction_ = False
        self.cancel_event = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.pause_at: int | None = None
        self.hold_at: int | None = (
            None  # sostiene la sentencia N (1 a n) ya iniciada hasta `release`
        )
        self.real_parse = real_parse
        self.zero_on = zero_on  # las sentencias con este texto afectan 0 filas
        self.warn_on = warn_on  # las sentencias con este texto devuelven 2 advertencias
        self.plan_calls: list[PlanCall] = []
        self.statements_calls: list[PlanCall] = []
        self.run_calls: list[RunCall] = []
        self.calls: list[str] = []
        self.filter_calls: list[tuple[str, list[Any], str]] = []
        self.filter_types: list[str] = []
        self.cursors: list[FakeCursor] = []
        self.pg = connection.engine is Engine.POSTGRESQL
        if self.pg:
            # PostgreSQL: `database=` de las listas de tablas es el ESQUEMA, no la base.
            self.databases = ["ventas", "otra"]
            self.tables = {"public": ["users", "orders"], "facturas": ["invoices"]}
            self.schemas = {"ventas": ["public", "facturas"], "otra": ["public"]}
        else:
            self.databases = ["app", "other"]
            self.tables = {"app": ["users", "orders"], "other": ["logs"]}
            self.schemas = {}
        self.columns = {"users": [Column("id", "int"), Column("email", "text")]}
        self.reject: Exception | None = None
        self.fail_calls: dict[str, Exception] = {}
        self.plan_exc: Exception | None = None
        self.closed = False
        self.rolled_back = False
        self.current_db: str | None = connection.database
        self._plan_id = 0
        self._run_id = 0
        self._running = False
        self.events: list[SessionEvent] = []
        self.plan_delay = 0.0
        self.select_calls: list[tuple[Any, ...]] = []
        self.edit_calls: list[EditCall] = []
        self.edits_applied: list[Any] = []
        self.edit_error: Exception | None = None  # lo que lanza apply_edits (p. ej. EditFailed)
        self.edit_forced: Forced | None = None  # política: pide confirmar el ChangeSet
        self.edit_gate = threading.Event()  # sostiene apply_edits hasta que se libere
        self.edit_gate.set()

    @property
    def state(self) -> SessionState:
        return self.state_

    @property
    def in_transaction(self) -> bool:
        return self.in_transaction_

    @property
    def read_only(self) -> bool:
        return self.policy.read_only

    @property
    def database(self) -> str | None:
        return self.current_db

    def emit(self, ev: SessionEvent) -> None:
        self.events.append(ev)
        self.on_event(ev)

    def _maybe_fail(self, name: str) -> None:
        self.calls.append(name)
        if name in self.fail_calls:
            raise self.fail_calls[name]

    def _select(
        self, script: str, scope: Scope, start: int, end: int | None, cursor: int
    ) -> list[Statement]:
        if self.connection.engine is Engine.MONGODB or self.real_parse:
            return list(
                statements_for(
                    script, scope, self.connection.engine, start=start, end=end, cursor=cursor
                )
            )
        if scope is Scope.SELECTION:
            return split_statements(script, start, len(script) if end is None else end)
        if scope is Scope.CURSOR:
            allst = split_statements(script)
            hit = [s for s in allst if s.start <= cursor <= (s.end or 0) + 1]
            before = [s for s in allst if (s.end or 0) < cursor]
            return hit[:1] or before[-1:]
        return split_statements(script)

    def statements(
        self,
        script: str,
        scope: Scope = Scope.ALL,
        *,
        start: int = 0,
        end: int | None = None,
        cursor: int = 0,
    ) -> tuple[Statement, ...]:
        self.statements_calls.append(PlanCall(script, scope, start, end, cursor))
        if self.plan_exc is not None:
            raise self.plan_exc
        return tuple(self._select(script, scope, start, end, cursor))

    def plan(
        self, script: str, scope: Scope, *, start: int = 0, end: int | None = None, cursor: int = 0
    ) -> RunPlan:
        self.plan_calls.append(PlanCall(script, scope, start, end, cursor))
        if self.plan_delay:
            self.cancel_event.wait(self.plan_delay)
        if self.plan_exc is not None:
            raise self.plan_exc
        stmts = self._select(script, scope, start, end, cursor)
        self._plan_id += 1
        decision = self._decide(stmts)
        plan = RunPlan(self._plan_id, script, scope, tuple(stmts), decision)
        if plan.blocked and stmts:
            self._record(plan.statements, HistoryOutcome.BLOCKED, Action.BLOCK)
        return plan

    def _record(
        self,
        stmts: Any,
        outcome: HistoryOutcome,
        action: Action,
        *,
        confirmed: bool = False,
        error: str | None = None,
    ) -> None:
        if self.recorder is None:
            return
        for st in stmts:
            self.recorder(
                HistoryEntry(
                    ts=stamp_now(),
                    connection_id=self.connection.id,
                    environment=self.environment.name,
                    text=st.text,
                    kind=st.kind,
                    outcome=outcome,
                    action=action,
                    confirmed=confirmed,
                    error=error,
                )
            )

    def record_declined(self, plan: RunPlan) -> None:
        self.calls.append("record_declined")
        self.declined.append(plan)
        self._record(plan.statements, HistoryOutcome.DECLINED, plan.action)

    def _check(self, plan: RunPlan, confirmation: Confirmation | None) -> None:
        """Réplica del rechazo de la sesión real: bloqueado o confirmación ausente o inexacta."""
        if plan.blocked:
            raise PlanRejected("plan bloqueado por la política")
        if plan.empty:
            raise PlanRejected("plan vacío")
        if plan.needs_confirmation:
            if confirmation is None or confirmation.plan_id != plan.plan_id:
                raise PlanRejected("falta la confirmación")
            if plan.confirm_text is not None and confirmation.typed != plan.confirm_text:
                raise PlanRejected("confirmación incorrecta")
        elif confirmation is not None and confirmation.plan_id != plan.plan_id:
            raise PlanRejected("confirmación de otro plan")

    def export(
        self,
        plan: RunPlan,
        confirmation: Confirmation | None = None,
        *,
        path: Path,
        fmt: ExportFormat,
        overwrite: bool = False,
    ) -> FakeHandle:
        self.export_calls.append(ExportCall(plan, confirmation, path, fmt, overwrite))
        self._check(plan, confirmation)
        if self.closed:
            raise SessionClosed("sesión cerrada")
        if self.reject is not None:
            raise self.reject
        if self._running:
            raise SessionBusy("ya hay una ejecución en curso")
        self._run_id += 1
        handle = FakeHandle(self._run_id, self)
        self._running = True
        self.cancel_event.clear()
        self.executed.extend(s.text for s in plan.statements)
        threading.Thread(
            target=self._export_worker, args=(handle, plan, path, fmt, overwrite), daemon=True
        ).start()
        return handle

    def _export_worker(
        self, handle: FakeHandle, plan: RunPlan, path: Path, fmt: ExportFormat, overwrite: bool
    ) -> None:
        total = self.n_rows if self.export_rows is None else self.export_rows
        if self.row_data is not None:
            total = len(self.row_data)
        t0 = time.monotonic()
        rows = 0
        error: str | None = None
        size = 0

        def pages():
            nonlocal rows
            step = 10
            for lo in range(0, total, step):
                if self.cancel_event.is_set():
                    return
                if self.export_latency:
                    self.cancel_event.wait(self.export_latency)
                n = min(step, total - lo)
                rows += n
                self.emit(ExportProgress(handle.run_id, rows))
                chunk = (
                    tuple(self.row_data[lo : lo + n])
                    if self.row_data is not None
                    else tuple((lo + k, f"row{lo + k}") for k in range(n))
                )
                yield QueryResult(self.columns_out, chunk)

        try:
            rep = export_pages(
                pages(),
                path,
                fmt.value,
                overwrite=overwrite,
                cancel=self.cancel_event.is_set,
            )
            size, rows = rep.bytes, rep.rows
        except ExportCancelled:
            error = "exportación cancelada"
        except (ExportError, OSError) as exc:
            error = str(exc) or type(exc).__name__
        finally:
            self._running = False
            handle._done.set()
            self.emit(
                ExportFinished(handle.run_id, str(path), rows, size, time.monotonic() - t0, error)
            )

    def schema_snapshot(self, database: str | None = None) -> SchemaSnapshot:
        self._maybe_fail("schema_snapshot")
        self.snapshot_calls.append(database)
        if self.meta_delay:
            time.sleep(self.meta_delay)
        if database in self.snapshots:
            return self.snapshots[database]
        name = database or self.current_db or "app"
        return SchemaSnapshot(
            self.connection.engine,
            name,
            (
                TableSchema(
                    "users",
                    (ColumnSchema("id", "int", False), ColumnSchema("email", "text")),
                    ("id",),
                ),
            ),
        )

    def _decide(self, stmts: list[Statement]) -> ScriptDecision:
        f = self.forced
        if f is not None:
            decisions = tuple(
                Decision(
                    f.action,
                    (),
                    f.reason,
                    f.confirm_text if f.action is Action.CONFIRM_TYPING_NAME else None,
                )
                for _ in stmts
            )
            return ScriptDecision(f.action if stmts else Action.ALLOW, decisions)
        decisions_list: list[Decision] = []
        for s in stmts:
            action, text, reason = Action.ALLOW, None, ""
            low = inner_text(s.text).lower()
            if self.connection.engine is Engine.MONGODB:
                risks = {r.value for r in s.risks}
                if self.policy.read_only and "write" in risks:
                    action = Action.BLOCK
                elif risks & {"unclassified", "delete_without_where", "drop"}:
                    action = Action.CONFIRM
            elif low.startswith("drop"):
                action, text, reason = Action.CONFIRM_TYPING_NAME, "production", "DROP"
            elif low.startswith("delete") and "where" not in low:
                action, reason = Action.CONFIRM, "DELETE sin WHERE"
            decisions_list.append(Decision(action, (), reason, text))
        top = max((d.action for d in decisions_list), default=Action.ALLOW)
        return ScriptDecision(top if stmts else Action.ALLOW, tuple(decisions_list))

    def run(
        self,
        plan: RunPlan,
        confirmation: Confirmation | None = None,
        *,
        on_failure: OnFailure = OnFailure.STOP,
    ) -> FakeHandle:
        self.run_calls.append(RunCall(plan, confirmation, on_failure))
        self._check(plan, confirmation)
        if self.closed:
            raise SessionClosed("sesión cerrada")
        if self.reject is not None:
            raise self.reject
        if self._running:
            raise SessionBusy("ya hay una ejecución en curso")
        self._run_id += 1
        handle = FakeHandle(self._run_id, self)
        self._running = True
        self.cancel_event.clear()
        self.state_ = SessionState.RUNNING
        threading.Thread(target=self._worker, args=(handle, plan, on_failure), daemon=True).start()
        return handle

    def _worker(self, handle: FakeHandle, plan: RunPlan, on_failure: OnFailure) -> None:
        reports: list[StatementReport] = []
        status = RunStatus.COMPLETED
        total = len(plan.statements)
        try:
            for i, stmt in enumerate(plan.statements):
                if self.pause_at == i + 1:
                    self.release.wait()
                if self.cancel_event.is_set():
                    status = RunStatus.CANCELLED
                    self._record(plan.statements[i:], HistoryOutcome.CANCELLED, plan.action)
                    break
                for old in self.cursors:
                    old.close()
                self.emit(StatementStarted(handle.run_id, i, total, stmt))
                if self.hold_at == i + 1:
                    deadline = time.monotonic() + 8.0
                    while not self.release.wait(0.01):
                        if self.cancel_event.is_set() or time.monotonic() > deadline:
                            break
                    if self.cancel_event.is_set():
                        status = RunStatus.CANCELLED
                        break
                if (
                    self.batch
                    and (i + 1) % self.batch == 0
                    and self.cancel_event.wait(self.batch_pause)
                ):
                    status = RunStatus.CANCELLED
                    break
                if self.latency and self.cancel_event.wait(self.latency):
                    status = RunStatus.CANCELLED
                    break
                failed = bool(self.fail_on and self.fail_on in stmt.text)
                self.executed.append(stmt.text)
                cursor = None
                affected = None
                if not failed:
                    if stmt.kind is StatementKind.SELECT or EXPLAIN_HEAD.match(stmt.text):
                        data, cols = self._rows_for(stmt.text)
                        cursor = FakeCursor(data, cols)
                        self.cursors.append(cursor)
                    else:
                        affected = 0 if self.zero_on and self.zero_on in stmt.text else 1
                warned = (
                    ("Data truncated for column 'a'", "Out of range")
                    if (self.warn_on and self.warn_on in stmt.text and not failed)
                    else ()
                )
                report = StatementReport(
                    stmt, 0.001, affected, "boom: error simulado" if failed else None, warned
                )
                reports.append(report)
                self._record(
                    [stmt],
                    HistoryOutcome.FAILED if failed else HistoryOutcome.COMPLETED,
                    plan.action,
                    confirmed=plan.needs_confirmation,
                    error=report.error,
                )
                self.emit(StatementFinished(handle.run_id, i, total, report, cursor))
                if failed:
                    status = RunStatus.FAILED
                    if on_failure is OnFailure.ROLLBACK:
                        self.rolled_back = True
                        for old in self.cursors:
                            old.close()
                    if on_failure is not OnFailure.CONTINUE:
                        break
        finally:
            self._running = False
            if self.state_ is SessionState.RUNNING:
                self.state_ = SessionState.READY
            time.sleep(FAKE_LAG)
            fin = RunFinished(handle.run_id, status, tuple(reports))
            handle._finished = fin
            handle._done.set()
            self.emit(fin)

    def _meta(self, name: str) -> None:
        """Operación de metadatos; en modo estricto rechaza la concurrencia como la sesión real."""
        self._maybe_fail(name)
        with self._meta_lock:
            if self.busy_for.get(name, 0) > 0:
                self.busy_for[name] -= 1
                raise SessionBusy("ya hay una operación en curso")
            self._active_meta += 1
            self.max_concurrent = max(self.max_concurrent, self._active_meta)
            if self.strict_busy and self._active_meta > 1:
                self._active_meta -= 1
                raise SessionBusy("ya hay una operación en curso")
        try:
            if self.meta_delay:
                time.sleep(self.meta_delay)
        finally:
            with self._meta_lock:
                self._active_meta -= 1

    def list_databases(self) -> list[str]:
        self._maybe_fail("list_databases")
        return list(self.databases)

    def _scope(self, database: str | None) -> str:
        """Clave de `tables`/`views`: esquema en PostgreSQL, base en el resto."""
        if self.pg:
            return database or "public"
        return database or self.current_db or "app"

    def list_schemas(self, database: str | None = None) -> list[str]:
        self._meta("list_schemas")
        self.calls.append("list_schemas")
        if not self.pg:
            return []
        if database not in (None, self.current_db):
            raise DatabaseError(f"cambia de base con use_database primero: {database!r}")
        return list(self.schemas.get(self.current_db or "", ["public"]))

    def list_tables(self, database: str | None = None) -> list[str]:
        self._meta("list_tables")
        self.scopes.append(("list_tables", database))
        return list(self.tables.get(self._scope(database), []))

    def describe(self, table: str, database: str | None = None) -> list[Column]:
        self._meta("describe")
        self.scopes.append(("describe", database))
        return list(self.columns.get(table, [Column("id", "int")]))

    def list_views(self, database: str | None = None) -> list[str]:
        self._meta("list_views")
        self.scopes.append(("list_views", database))
        return list(self.views.get(self._scope(database), []))

    def table_info(self, table: str, database: str | None = None) -> TableSchema:
        self._meta("table_info")
        self.scopes.append(("table_info", database))
        if table in self.infos:
            return self.infos[table]
        cols = self.columns.get(table, [Column("id", "int")])
        has_id = any(c.name == "id" for c in cols)
        return TableSchema(
            table,
            tuple(ColumnSchema(c.name, c.type_name, c.name != "id") for c in cols),
            ("id",) if has_id else (),
            (IndexSchema("PRIMARY", ("id",), True),) if has_id else (),
        )

    def filter_condition(
        self, column: str, values: Any, *, base: str = "", column_type: str = ""
    ) -> str:
        """Condición ilustrativa (la real, con citado y literales seguros, la arma la sesión)."""
        self.calls.append("filter_condition")
        self._maybe_fail("filter_condition")
        self.filter_calls.append((column, list(values), base))
        self.filter_types.append(column_type)
        condition = f"{column} IN ({', '.join(repr(v) for v in values)})"
        return f"({base}) AND {condition}" if base else condition

    def preview_edits(self, change_set: Any) -> tuple[str, ...]:
        """SQL ilustrativo, uno por cambio, en el mismo orden (el real lo arma la sesión)."""
        self.calls.append("preview_edits")
        out = []
        for ch in change_set.changes:
            target = self._qualified(change_set.table, change_set.database)
            where = " AND ".join(f"{k} = {v!r}" for k, v in ch.key.items())
            vals = ", ".join(f"{k} = {v!r}" for k, v in ch.values.items())
            if ch.kind.value == "update":
                out.append(f"UPDATE {target} SET {vals} WHERE {where};")  # noqa: S608
            elif ch.kind.value == "delete":
                out.append(f"DELETE FROM {target} WHERE {where};")  # noqa: S608
            else:
                cols, lits = ", ".join(ch.values), ", ".join(repr(v) for v in ch.values.values())
                out.append(f"INSERT INTO {target} ({cols}) VALUES ({lits});")  # noqa: S608
        return tuple(out)

    def apply_edits(self, change_set: Any, confirmation: Confirmation | None = None) -> EditResult:
        """Réplica de Session.apply_edits: política, confirmación, fallo con rollback y éxito."""
        self.edit_calls.append(EditCall(change_set, confirmation))
        deadline = time.monotonic() + 8.0
        while not self.edit_gate.wait(0.005) and time.monotonic() < deadline:
            if self.cancel_event.is_set():  # `session.cancel()` durante el envío: rollback
                self.cancel_event.clear()
                raise EditFailed("consulta cancelada", 0)
        for cursor in self.cursors:  # como la real: el cursor abierto queda cerrado
            cursor.close()
        if self.policy.read_only:
            raise PlanRejected("la política del ambiente es de solo lectura")
        forced = self.edit_forced
        if forced is not None and forced.action is not Action.ALLOW:
            if confirmation is None:
                self._plan_id += 1
                self._edit_issued = self._plan_id
                raise ConfirmationRequired(
                    "confirma el envío", self._plan_id, forced.action, forced.confirm_text
                )
            if confirmation.plan_id != getattr(self, "_edit_issued", None):
                raise PlanRejected("confirmación de otro plan")
            if forced.confirm_text is not None and confirmation.typed != forced.confirm_text:
                raise PlanRejected("confirmación incorrecta")
        if self.edit_error is not None:
            raise self.edit_error
        self.edits_applied.append(change_set)
        return EditResult(len(change_set.changes), self.preview_edits(change_set), 0.01)

    def _qualified(self, table: str, database: str | None) -> str:
        if self.connection.engine is Engine.MONGODB:
            root = f'db.getSiblingDB("{database}")' if database else "db"
            return f'{root}.getCollection("{table}")'
        q = "`" if self.connection.engine is not Engine.POSTGRESQL else '"'
        return ".".join(f"{q}{p}{q}" for p in (database, table) if p)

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
        self.calls.append("select_table_sql")
        self.select_calls.append((table, database, where, order_by, limit, offset))
        if self.connection.engine is Engine.MONGODB:
            sql = f"{self._qualified(table, database)}.find({{{where}}})"
            if order_by:
                sql += f".sort({{{order_by}}})"
            sql += f".skip({offset})" if limit is not None else ""
            return sql + (f".limit({limit})" if limit is not None else "") + ";"
        sql = f"SELECT * FROM {self._qualified(table, database)}"  # noqa: S608
        if where:
            sql += f" WHERE {where}"
        if order_by:
            sql += f" ORDER BY {order_by}"
        if limit is not None:
            sql += f" LIMIT {limit}" + (f" OFFSET {offset}" if offset else "")
        return sql

    def table_ddl(self, table: str, database: str | None = None) -> str:
        self._meta("table_ddl")
        if table in self.ddls:
            return self.ddls[table]
        cols = ", ".join(f"{c.name} {c.type_name}" for c in self.columns.get(table, []))
        return f"CREATE TABLE {table} ({cols or 'id int'});"

    def count_rows_sql(self, table: str, database: str | None = None) -> str:
        self.calls.append("count_rows_sql")
        return f"SELECT COUNT(*) FROM {self._qualified(table, database)}"  # noqa: S608

    def truncate_table_sql(self, table: str, database: str | None = None) -> str:
        self.calls.append("truncate_table_sql")
        if self.connection.engine is Engine.MONGODB:
            return f"{self._qualified(table, database)}.deleteMany({{}});"
        return f"TRUNCATE TABLE {self._qualified(table, database)}"

    def drop_table_sql(self, table: str, database: str | None = None) -> str:
        self.calls.append("drop_table_sql")
        if self.connection.engine is Engine.MONGODB:
            return f"{self._qualified(table, database)}.drop();"
        return f"DROP TABLE {self._qualified(table, database)}"

    def drop_view_sql(self, table: str, database: str | None = None) -> str:
        self.calls.append("drop_view_sql")
        if self.connection.engine is Engine.MONGODB:
            return f"{self._qualified(table, database)}.drop();"
        return f"DROP VIEW {self._qualified(table, database)}"

    def _rows_for(self, text: str) -> tuple[list[tuple[Any, ...]], tuple[Column, ...]]:
        if COUNT_RE.search(text):
            return [(self.count_value,)], COUNT_COLS
        rows = self.row_data or [(n, f"row{n}") for n in range(self.n_rows)]
        if m := LIMIT_RE.search(text):
            off = int(m.group(2) or 0)
            rows = rows[off : off + int(m.group(1))]
        elif m := MONGO_PAGE_RE.search(text):
            off = int(m.group(1))
            rows = rows[off : off + int(m.group(2))]
        return rows, self.columns_out

    def use_database(self, name: str) -> None:
        self._maybe_fail("use_database")
        if self.pg and name not in self.databases:
            raise DatabaseError(f"la base {name!r} no existe")
        self.current_db = name
        self.emit(DatabaseChanged(name))

    def begin(self) -> None:
        self._maybe_fail("begin")
        self.in_transaction_ = True

    def commit(self) -> None:
        self._maybe_fail("commit")
        self.in_transaction_ = False

    def rollback(self) -> None:
        self._maybe_fail("rollback")
        self.in_transaction_ = False

    def cancel(self) -> None:
        self.calls.append("cancel")
        self.cancel_event.set()

    def reconnect(self) -> None:
        self._maybe_fail("reconnect")
        self.state_ = SessionState.READY
        self.emit(StateChanged(SessionState.READY, "reconectado"))

    def close(self) -> None:
        self.calls.append("close")
        self.closed = True
        self.state_ = SessionState.CLOSED
        self.cancel_event.set()
        self.release.set()

    def lose(self, message: str = "conexión perdida") -> None:
        self.state_ = SessionState.LOST
        self.emit(StateChanged(SessionState.LOST, message))


@dataclass
class FakeFactory:
    """session_factory inyectable: registra llamadas y crea FakeSession."""

    session_opts: dict[str, Any] = field(default_factory=dict)
    fail: Exception | None = None
    password: bool = False
    delay: float = 0.0
    sessions: dict[str, FakeSession] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)
    received_password: str | None = None
    prompt_error: str = ""
    cancel_as_connect_cancelled: bool = True
    received_remember: bool | None = None
    answer: PasswordAnswer | str | None = None
    save_ok: bool = True
    save_reason: str = "llavero no disponible"
    recorder_seen: list[Any] = field(default_factory=list)

    def __call__(
        self,
        connection: Connection,
        environment: Environment,
        policy: Policy,
        *,
        secrets: Any = None,
        password_prompt: Callable[[], str | PasswordAnswer] | None = None,
        on_event: Callable[[SessionEvent], None] | None = None,
        recorder: Callable[[HistoryEntry], Any] | None = None,
    ) -> FakeSession:
        self.calls.append({"id": connection.id, "env": environment.name, "policy": policy.name})
        if on_event:
            on_event(StateChanged(SessionState.CONNECTING, "conectando"))
        if self.delay:
            threading.Event().wait(self.delay)
        if self.password and password_prompt is not None:
            try:
                got = password_prompt()
                self.answer = got
                self.received_password = got.value if isinstance(got, PasswordAnswer) else got
                self.received_remember = got.remember if isinstance(got, PasswordAnswer) else False
            except Exception as exc:
                self.prompt_error = type(exc).__name__
                if isinstance(exc, PasswordCancelled) and self.cancel_as_connect_cancelled:
                    raise ConnectCancelled("conexión cancelada") from exc
                raise ConnectFailed("contraseña no proporcionada") from exc
        if self.fail is not None:
            raise self.fail
        self.recorder_seen.append(recorder)
        s = FakeSession(
            connection, environment, policy, on_event, recorder=recorder, **self.session_opts
        )
        self.sessions[connection.id] = s
        if on_event:
            on_event(StateChanged(SessionState.READY, "listo"))
            if self.received_remember:
                on_event(
                    SecretSaved(connection.secret_ref or "")
                    if self.save_ok
                    else SecretNotSaved(self.save_reason)
                )
        return s


__all__ = [
    "CursorClosed",
    "FakeFactory",
    "FakeSession",
    "FakeCursor",
    "Forced",
    "EditCall",
    "ExportCall",
    "PlanRejected",
    "split_statements",
]

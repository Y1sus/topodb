# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# API pública de session: tipos, eventos y protocolos que usan la sesión real y la tui.
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from tdb_contracts import (
    Action,
    ChangeSet,
    Column,
    Connection,
    Environment,
    Policy,
    QueryResult,
    SchemaSnapshot,
    ScriptDecision,
    Statement,
    StatementReport,
)
from tdb_driver import TableDetail


class SessionError(Exception):
    pass


class ConnectFailed(SessionError):
    """No se pudo abrir la sesión (secreto, túnel o driver); el mensaje no incluye credenciales."""


class SecretStoreError(SessionError):
    """`store_password` no guardó: referencia o valor inválidos, o llavero no disponible o con
    fallo. El mensaje nunca incluye el valor."""


class PasswordCancelled(SessionError):
    """El password_prompt la lanza cuando el usuario cancela el diálogo."""


class ConnectCancelled(ConnectFailed):
    """El usuario canceló la conexión (p. ej. cerró el prompt de contraseña); no es un fallo."""


class PlanRejected(SessionError):
    """run() se niega: plan bloqueado, confirmación faltante o incorrecta, o plan ajeno/viejo."""


class ConfirmationRequired(PlanRejected):
    """`apply_edits` exige confirmar antes de escribir: la política del ambiente pide `confirm` o
    `confirm_typing_name`. Trae lo que la tui necesita para el diálogo; se reintenta
    `apply_edits(change_set, Confirmation(plan_id, typed))` con el MISMO ChangeSet."""

    def __init__(self, message: str, plan_id: int, action: Action, confirm_text: str | None):
        super().__init__(message)
        self.plan_id = plan_id
        self.action = action
        self.confirm_text = confirm_text


class EditFailed(SessionError):
    """`apply_edits` no aplicó nada (rollback): el servidor rechazó un cambio, afectó 0 o más de
    1 fila, o el cambio no es editable. `index` es la posición (desde 0) del cambio, si se sabe.
    El mensaje nombra la clave y no incluye credenciales."""

    def __init__(self, message: str, index: int | None = None) -> None:
        super().__init__(message)
        self.index = index


class FilterRejected(SessionError):
    """`filter_condition` no puede armar un filtro fiel o combinarlo con seguridad. El mensaje
    nombra la columna y el tipo, nunca un valor."""


class SessionBusy(SessionError):
    """Ya hay una ejecución en curso en esta sesión."""


class SessionClosed(SessionError):
    pass


class DatabaseError(SessionError):
    """use_database() no pudo cambiar la base (nombre inválido, inexistente, sin permiso o con
    transacción abierta); la base activa no cambia. El mensaje no incluye credenciales."""


class SessionState(StrEnum):
    CONNECTING = "connecting"
    READY = "ready"
    RUNNING = "running"
    LOST = "lost"
    CLOSED = "closed"


class Scope(StrEnum):
    SELECTION = "selection"
    CURSOR = "cursor"
    ALL = "all"


class OnFailure(StrEnum):
    STOP = "stop"
    CONTINUE = "continue"
    ROLLBACK = "rollback"


class RunStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class RunPlan:
    plan_id: int
    script: str
    scope: Scope
    statements: tuple[Statement, ...]
    decision: ScriptDecision

    @property
    def action(self) -> Action:
        return self.decision.action

    @property
    def empty(self) -> bool:
        return not self.statements

    @property
    def blocked(self) -> bool:
        return self.action is Action.BLOCK

    @property
    def needs_confirmation(self) -> bool:
        return self.action in (Action.CONFIRM, Action.CONFIRM_TYPING_NAME)

    @property
    def confirm_text(self) -> str | None:
        for d in self.decision.decisions:
            if d.confirm_text is not None:
                return d.confirm_text
        return None


@dataclass(frozen=True)
class Confirmation:
    plan_id: int
    typed: str | None = None


@dataclass(frozen=True)
class EditResult:
    """Ediciones confirmadas por el servidor: `applied` cambios (cada uno afectó 1 fila),
    `statements` el SQL o mongosh exacto de cada cambio (solo para mostrar) y `elapsed` en s."""

    applied: int
    statements: tuple[str, ...]
    elapsed: float


@dataclass(frozen=True)
class StateChanged:
    state: SessionState
    message: str = ""


@dataclass(frozen=True)
class SecretSaved:
    """La contraseña se guardó en el llavero tras conectar (el usuario marcó «Recordar»)."""

    ref: str


@dataclass(frozen=True)
class SecretNotSaved:
    """«Recordar» se pidió pero no se pudo guardar; el motivo no incluye el secreto."""

    reason: str


@dataclass(frozen=True)
class HistoryFailed:
    """No se pudo escribir en el historial; la ejecución sigue (el motivo no lleva el SQL)."""

    reason: str


@dataclass(frozen=True)
class StoredPasswordRejected:
    """La contraseña guardada en el llavero fue rechazada por el servidor; se pedirá otra vez."""

    ref: str


@dataclass(frozen=True)
class DatabaseChanged:
    """La base activa cambió: use_database() o un USE ejecutado en un run()/export().

    `database=None`: el USE se aplicó pero no se pudo saber en qué base quedó la conexión.
    """

    database: str | None


@dataclass(frozen=True)
class TunnelEvent:
    kind: str
    message: str


@dataclass(frozen=True)
class StatementStarted:
    run_id: int
    index: int
    total: int
    statement: Statement


class ResultCursor(Protocol):
    columns: tuple[Column, ...]
    rowcount: int | None
    elapsed: float
    closed: bool

    def fetch(self, n: int | None = None) -> QueryResult: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class StatementFinished:
    run_id: int
    index: int
    total: int
    report: StatementReport
    result: ResultCursor | None


class ExportFormat(StrEnum):
    CSV = "csv"
    JSON = "json"
    NDJSON = "ndjson"


@dataclass(frozen=True)
class ExportProgress:
    run_id: int
    rows: int


@dataclass(frozen=True)
class ExportFinished:
    run_id: int
    path: str
    rows: int
    bytes: int
    seconds: float
    error: str | None = None


@dataclass(frozen=True)
class RunFinished:
    run_id: int
    status: RunStatus
    reports: tuple[StatementReport, ...]
    message: str = ""


SessionEvent = (
    StateChanged
    | TunnelEvent
    | SecretSaved
    | SecretNotSaved
    | HistoryFailed
    | DatabaseChanged
    | StoredPasswordRejected
    | StatementStarted
    | StatementFinished
    | ExportProgress
    | ExportFinished
    | RunFinished
)
EventSink = Callable[[SessionEvent], None]


class RunHandle(Protocol):
    run_id: int

    @property
    def done(self) -> bool: ...

    def cancel(self) -> None: ...

    def wait(self, timeout: float | None = None) -> RunFinished | None: ...


class Session(Protocol):
    connection: Connection
    environment: Environment
    policy: Policy

    @property
    def state(self) -> SessionState: ...

    @property
    def in_transaction(self) -> bool: ...

    @property
    def read_only(self) -> bool: ...

    @property
    def database(self) -> str | None:
        """Base activa: la del driver con sesión viva; si no, la última elegida (use_database o
        USE ejecutado) o la de la conexión. None si no hay ninguna o si tras un USE no se pudo
        determinar. No usa red."""
        ...

    def plan(
        self,
        script: str,
        scope: Scope,
        *,
        start: int = 0,
        end: int | None = None,
        cursor: int = 0,
    ) -> RunPlan: ...

    def statements(
        self,
        script: str,
        scope: Scope = Scope.ALL,
        *,
        start: int = 0,
        end: int | None = None,
        cursor: int = 0,
    ) -> tuple[Statement, ...]:
        """Solo selección: mismas sentencias que `plan().statements`, sin plan ni historial.

        No crea RunPlan, no reemplaza el último plan, no consume ids ni escribe BLOCKED.
        No sirve para ejecutar: `run()` solo acepta planes de `plan()`.
        """
        ...

    def run(
        self,
        plan: RunPlan,
        confirmation: Confirmation | None = None,
        *,
        on_failure: OnFailure = OnFailure.STOP,
    ) -> RunHandle: ...

    def record_declined(self, plan: RunPlan) -> None: ...

    def export(
        self,
        plan: RunPlan,
        confirmation: Confirmation | None = None,
        *,
        path: Path,
        fmt: ExportFormat,
        overwrite: bool = False,
    ) -> RunHandle: ...

    def preview_edits(self, change_set: ChangeSet) -> tuple[str, ...]:
        """SQL (o mongosh) exacto de cada cambio, con los valores como literales ya escapados.

        SOLO para mostrar: nunca se ejecuta (apply_edits usa consultas parametrizadas). Puro: no
        toca el servidor ni lanza SessionBusy; sí SessionClosed. Un cambio no editable (MongoDB:
        campo `$x` o `a.b`, entero de más de 64 bits) lanza `EditFailed`.
        """
        ...

    def apply_edits(
        self, change_set: ChangeSet, confirmation: Confirmation | None = None
    ) -> EditResult:
        """Aplica el ChangeSet en UNA transacción (todo o nada); bloqueante: llamar desde un worker.

        Pasa por el guard como UPDATE/INSERT/DELETE con riesgo `write` (una escritura con clave
        completa no es «sin WHERE»). `read_only` y `block` -> `PlanRejected` (historial BLOCKED).
        Con `confirm` o `confirm_typing_name` y `confirmation=None` lanza `ConfirmationRequired`
        (con `plan_id`, `action`, `confirm_text`); se reintenta con
        `Confirmation(exc.plan_id, typed)` y el mismo ChangeSet (otra confirmación: PlanRejected).
        Cada UPDATE/DELETE/INSERT debe afectar exactamente 1 fila; si no (o el servidor falla):
        rollback y `EditFailed`. MongoDB: varios cambios exigen conjunto de réplicas (si no,
        `EditFailed` sin aplicar nada); un cambio solo es atómico. Escribe UNA entrada de
        historial por ChangeSet (valores recortados a 80 caracteres y redactados). SessionBusy con
        otra operación en curso; ConnectionLost como `list_tables` (la sesión pasa a LOST).
        """
        ...

    def schema_snapshot(self, database: str | None = None) -> SchemaSnapshot: ...

    def list_databases(self) -> list[str]: ...

    def list_schemas(self, database: str | None = None) -> list[str]:
        """Esquemas de la base ACTIVA. PostgreSQL: los que tienen USAGE, sin `pg_*` ni
        `information_schema`, en orden alfabético (incluye `public`). Si `database` no es None y
        no es la activa lanza `DatabaseError` (cambia de base con `use_database` primero:
        PostgreSQL no consulta otra base desde la misma conexión). MySQL/MariaDB (esquema = base)
        y MongoDB: `[]`. Mismo manejo de SessionBusy/SessionClosed/ConnectionLost que
        `list_tables`.

        PostgreSQL, esquema vs base: en `list_tables`, `list_views`, `describe`, `table_info`,
        `table_ddl`, `schema_snapshot`, `select_table_sql`, `count_rows_sql` y
        `truncate/drop_*_sql` el parámetro `database` es el ESQUEMA (None = `current_schema()`,
        sin calificar el nombre en el SQL generado); el nombre de la base es `session.database`.
        """
        ...

    def list_tables(self, database: str | None = None) -> list[str]:
        """Solo tablas base (MongoDB: colecciones sin vistas); las vistas salen en `list_views`."""
        ...

    def list_views(self, database: str | None = None) -> list[str]:
        """Vistas de la base (PostgreSQL: del esquema, con las materializadas; MongoDB: colecciones
        tipo view). Mismo manejo de SessionBusy/SessionClosed/ConnectionLost que `list_tables`."""
        ...

    def describe(self, table: str, database: str | None = None) -> list[Column]: ...

    def table_info(self, table: str, database: str | None = None) -> TableDetail:
        """Esquema de UNA tabla, vista o colección (columnas, PK, índices, FK, `kind`, `is_view`).

        Una consulta acotada por tabla, no el esquema entero. `database` como en
        `schema_snapshot` (PostgreSQL: el esquema). Inexistente: QueryError. Nombre inválido:
        ValueError. Cierra el cursor de resultados abierto del driver (como `describe`).
        SessionBusy/SessionClosed/ConnectionLost como `list_tables`.
        """
        ...

    def table_ddl(self, table: str, database: str | None = None) -> str:
        """DDL de la tabla (SHOW CREATE TABLE, sintetizado en PostgreSQL, JSON en MongoDB)."""
        ...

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
        """TEXTO de una lectura acotada (no la ejecuta, no toca el servidor, no lanza
        SessionBusy). `where`/`order_by` van tal cual: se rechazan con ValueError si meten una
        segunda sentencia o se tragan el LIMIT. Ejecutarlo pasa por plan()/guard.
        `limit=None` omite LIMIT/`.limit()` (exportación completa) y exige `offset=0`."""
        ...

    def filter_condition(
        self, column: str, values: Sequence[object], *, base: str = "", column_type: str = ""
    ) -> str:
        """Texto COMPLETO del campo WHERE (sin `WHERE`; MongoDB: documento de filtro) para ver
        solo las filas cuya `column` vale alguno de `values`; se pasa a
        `select_table_sql(where=...)` y se ejecuta. `base` (filtro previo del usuario) se combina
        con AND (MongoDB: `$and`). None va como IS NULL. Máximo 1000 valores distintos.
        `column_type` (`Column.type_name` del resultado) permite comparar FLOAT, JSON y BIT de
        MySQL/MariaDB y json, jsonb y bytea de PostgreSQL; los intervalos se rechazan.

        Puro: no toca el servidor ni lanza SessionBusy; sí SessionClosed. Lanza `FilterRejected`
        si un valor no se puede comparar fielmente o `base` no se puede combinar con seguridad
        (comentarios, `;`, paréntesis o comillas sin cerrar, comillas con lectura ambigua).
        """
        ...

    def truncate_table_sql(self, table: str, database: str | None = None) -> str:
        """`TRUNCATE TABLE <tabla citada>` (MongoDB: `deleteMany({})`). Texto puro como
        `select_table_sql`; el guard lo clasifica `truncate` (Mongo: `delete_without_where`)."""
        ...

    def drop_table_sql(self, table: str, database: str | None = None) -> str:
        """`DROP TABLE <tabla citada>` (MongoDB: `.drop()`). Texto puro; riesgo `drop`."""
        ...

    def drop_view_sql(self, view: str, database: str | None = None) -> str:
        """`DROP VIEW <vista citada>` (MongoDB: `.drop()` de la colección view). Texto puro."""
        ...

    def count_rows_sql(self, table: str, database: str | None = None) -> str:
        """`SELECT COUNT(*) FROM <tabla citada>` (MongoDB: `countDocuments({})`). Texto puro."""
        ...

    def use_database(self, name: str) -> None:
        """Cambia la base activa (pasa por la misma ruta serializada que begin/list_*).

        Éxito: `database == name`, se invalida el último plan (hay que volver a llamar a
        `plan()`) y se emite `DatabaseChanged(name)`. Fallo: `DatabaseError` (base inexistente,
        sin permiso, nombre inválido, transacción abierta) y nada cambia. Con ejecución en curso:
        `SessionBusy`. Conexión caída: `ConnectionLost` (la sesión pasa a LOST).
        """
        ...

    def begin(self) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def cancel(self) -> None: ...

    def reconnect(self) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class PasswordAnswer:
    """Respuesta del diálogo de contraseña; el prompt también puede devolver solo un str."""

    value: str
    remember: bool = False

    def __repr__(self) -> str:
        return f"PasswordAnswer(value='***', remember={self.remember})"


PasswordPrompt = Callable[[], "str | PasswordAnswer"]
SessionFactory = Callable[..., Session]

__all__ = [
    "ConfirmationRequired",
    "ConnectCancelled",
    "DatabaseChanged",
    "DatabaseError",
    "ConnectFailed",
    "Confirmation",
    "EditFailed",
    "EditResult",
    "EventSink",
    "HistoryFailed",
    "SecretStoreError",
    "StoredPasswordRejected",
    "ExportFinished",
    "ExportFormat",
    "ExportProgress",
    "FilterRejected",
    "OnFailure",
    "PasswordAnswer",
    "PasswordCancelled",
    "PasswordPrompt",
    "PlanRejected",
    "ResultCursor",
    "RunFinished",
    "RunHandle",
    "RunPlan",
    "RunStatus",
    "Scope",
    "Session",
    "SessionBusy",
    "SessionClosed",
    "SessionError",
    "SessionEvent",
    "SessionFactory",
    "SessionState",
    "SecretNotSaved",
    "SecretSaved",
    "StateChanged",
    "StatementFinished",
    "StatementStarted",
    "TableDetail",
    "TunnelEvent",
]

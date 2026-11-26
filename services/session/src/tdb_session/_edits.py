# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Edición de filas: sentencias sintéticas para el guard y texto de historial recortado y redactado.
from __future__ import annotations

from dataclasses import dataclass

from tdb_contracts import (
    Action,
    ChangeSet,
    EditKind,
    Engine,
    Risk,
    ScriptDecision,
    Statement,
    StatementKind,
)
from tdb_driver import PREVIEW_VALUE_LEN, render_changes
from tdb_history.redact import redact_statement

_KINDS = {
    EditKind.UPDATE: StatementKind.UPDATE,
    EditKind.INSERT: StatementKind.INSERT,
    EditKind.DELETE: StatementKind.DELETE,
}


@dataclass(frozen=True)
class EditTicket:
    """Confirmación pendiente de `apply_edits`: el id, el ChangeSet exacto y lo que se pidió."""

    plan_id: int
    change_set: ChangeSet
    action: Action


def synthetic_statements(cs: ChangeSet, texts: tuple[str, ...]) -> tuple[Statement, ...]:
    """Una sentencia por cambio con tipo y riesgo `write`; nunca se parsea el texto."""
    return tuple(
        Statement(text, _KINDS[change.kind], tables=(cs.table,), risks=(Risk.WRITE,))
        for change, text in zip(cs.changes, texts, strict=True)
    )


def confirm_text_of(decision: ScriptDecision) -> str | None:
    for d in decision.decisions:
        if d.confirm_text is not None:
            return d.confirm_text
    return None


def history_statement(engine: Engine, cs: ChangeSet, scrub) -> tuple[Statement, bool]:  # noqa: ANN001
    """Una sola sentencia para el historial: valores a 80 caracteres, secretos y claves fuera."""
    joiner = "\n" if Engine(engine) is Engine.MONGODB else ";\n"
    raw = joiner.join(render_changes(engine, cs, max_len=PREVIEW_VALUE_LEN))
    text, changed = redact_statement(scrub(raw))
    kinds = {c.kind for c in cs.changes}
    kind = _KINDS[next(iter(kinds))] if len(kinds) == 1 else StatementKind.OTHER
    return Statement(text, kind, tables=(cs.table,), risks=(Risk.WRITE,)), changed or text != raw

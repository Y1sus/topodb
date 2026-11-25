# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Informe de texto en español de un SchemaDiff, agrupado por tabla.
from __future__ import annotations

from tdb_contracts import ChangeKind, SchemaChange, SchemaDiff

from tdb_schemadiff.diff import is_rename

K = ChangeKind
_NOUN = {
    K.COLUMN_ONLY_LEFT: "columna",
    K.COLUMN_ONLY_RIGHT: "columna",
    K.COLUMN_CHANGED: "columna",
    K.INDEX_ONLY_LEFT: "índice",
    K.INDEX_ONLY_RIGHT: "índice",
    K.INDEX_CHANGED: "índice",
    K.FOREIGN_KEY_ONLY_LEFT: "clave foránea",
    K.FOREIGN_KEY_ONLY_RIGHT: "clave foránea",
    K.FOREIGN_KEY_CHANGED: "clave foránea",
}
_ONLY_LEFT = {K.TABLE_ONLY_LEFT, K.COLUMN_ONLY_LEFT, K.INDEX_ONLY_LEFT, K.FOREIGN_KEY_ONLY_LEFT}
_ONLY_RIGHT = {
    K.TABLE_ONLY_RIGHT,
    K.COLUMN_ONLY_RIGHT,
    K.INDEX_ONLY_RIGHT,
    K.FOREIGN_KEY_ONLY_RIGHT,
}


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _lines(diff: SchemaDiff, c: SchemaChange) -> list[str]:
    if c.kind == K.TABLE_ONLY_LEFT:
        return [f"  tabla completa: solo en {diff.left}"]
    if c.kind == K.TABLE_ONLY_RIGHT:
        return [f"  tabla completa: solo en {diff.right}"]
    if c.kind == K.PRIMARY_KEY_CHANGED:
        head, noun = "  clave primaria: cambiada", None
    else:
        noun = _NOUN[c.kind]
        head = f"  {noun} {c.name}:"
        if c.kind in _ONLY_LEFT or c.kind in _ONLY_RIGHT:
            side = diff.left if c.kind in _ONLY_LEFT else diff.right
            detail = c.left if c.kind in _ONLY_LEFT else c.right
            return [f"{head} solo en {side} {detail}"]
        if is_rename(c):
            return [f"{head} renombrado a {c.right} en {diff.right} (definición idéntica)"]
        head += " cambiada" if noun != "índice" else " cambiado"
    width = max(len(diff.left), len(diff.right)) + 1
    return [
        head,
        f"    {(diff.left + ':').ljust(width)} {c.left}",
        f"    {(diff.right + ':').ljust(width)} {c.right}",
    ]


def render_text(diff: SchemaDiff, *, max_changes: int | None = None) -> str:
    if max_changes is not None and max_changes < 0:
        raise ValueError("max_changes no puede ser negativo")
    total = len(diff.changes)
    if total == 0:
        return f"Sin diferencias entre {diff.left} y {diff.right} ({diff.engine.value})."
    ntables = len({c.table for c in diff.changes})
    out = [
        f"Esquema {diff.left} vs {diff.right} ({diff.engine.value}): "
        f"{_plural(total, 'diferencia', 'diferencias')} en {_plural(ntables, 'tabla', 'tablas')}."
    ]
    shown = diff.changes if max_changes is None else diff.changes[:max_changes]
    current: str | None = None
    for c in shown:
        if c.table != current:
            current = c.table
            out += ["", f"tabla {c.table}"]
        out += _lines(diff, c)
    rest = total - len(shown)
    if rest:
        out += ["", f"... y {_plural(rest, 'cambio', 'cambios')} más sin mostrar"]
    return "\n".join(out)

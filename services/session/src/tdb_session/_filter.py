# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Filtro por selección: condición del driver combinada con el filtro previo sin dejarlo escapar.
from __future__ import annotations

import re
from collections.abc import Sequence

from tdb_contracts import Engine
from tdb_driver import StatementRejected, is_mongo_document, render_filter

from tdb_session import _table
from tdb_session.api import FilterRejected

# El cuerpo de una comilla según el servidor trate o no la barra invertida como escape.
_PLAIN = {q: re.compile(rf"{q}(?:[^{q}]++|{q}{q})*+{q}") for q in "'\"`"}
_ESCAPED = {q: re.compile(rf"{q}(?:[^{q}\\]++|\\.|{q}{q})*+{q}", re.DOTALL) for q in "'\""}


def _quote_end(text: str, i: int, postgres: bool) -> int:
    """Fin de la comilla que abre en `i`, solo si es el mismo con cualquier configuración."""
    quote = text[i]
    if quote == "`" or (postgres and quote == '"'):
        patterns = [_PLAIN[quote]]
    elif postgres and i and text[i - 1] in "eE" and not _word(text[i - 2 : i - 1]):
        patterns = [_ESCAPED[quote]]
    else:
        patterns = [_PLAIN[quote], _ESCAPED[quote]]
    ends = {m.end() if (m := p.match(text, i)) else None for p in patterns}
    if None in ends:
        raise FilterRejected("el filtro previo tiene una comilla sin cerrar o ambigua")
    if len(ends) != 1:
        raise FilterRejected(
            "el filtro previo tiene comillas cuyo final depende del servidor: usa '' en vez de \\'"
        )
    return ends.pop()


def _word(c: str) -> bool:
    return bool(c) and (c.isalnum() or c in "_$" or c >= "\x80")


def check_sql_base(engine: Engine, text: str) -> None:
    """Falla cerrado: `text` debe poder ir entre paréntesis sin alterar lo que le siga."""
    postgres = engine is Engine.POSTGRESQL
    banned = ["--", "/*", ";", "$" if postgres else "#"]
    pairs = {")": "(", "]": "["}
    stack: list[str] = []
    i = 0
    while i < len(text):
        c = text[i]
        if c in "'\"" or (c == "`" and not postgres):
            i = _quote_end(text, i, postgres)
            continue
        for token in banned:
            if text.startswith(token, i):
                raise FilterRejected(
                    f"el filtro previo contiene {token!r} fuera de comillas: no se puede combinar"
                )
        if c in "([":
            stack.append(c)
        elif c in pairs and (not stack or stack.pop() != pairs[c]):
            raise FilterRejected("el filtro previo tiene paréntesis desbalanceados")
        i += 1
    if stack:
        raise FilterRejected("el filtro previo tiene paréntesis sin cerrar")


def filter_condition(
    engine: Engine,
    column: str,
    values: Sequence[object],
    *,
    base: str = "",
    column_type: str = "",
) -> str:
    engine = Engine(engine)
    try:
        condition = render_filter(engine, column, values, column_type=column_type)
        base = _table._fragment(base, "el filtro previo")
    except (StatementRejected, ValueError) as exc:
        raise FilterRejected(str(exc)) from None
    result = condition
    if base and engine is Engine.MONGODB:
        if not is_mongo_document(base):
            raise FilterRejected("el filtro previo debe ser un solo documento {...}")
        result = f'{{"$and": [{base}, {condition}]}}'
    elif base:
        check_sql_base(engine, base)
        result = f"({base}) AND {condition}"
    try:
        _table.select_table_sql(engine, "t", where=result)
    except ValueError:
        raise FilterRejected(
            f"el filtro de la columna {column!r} no se puede ejecutar como una sola lectura "
            "(demasiado largo, o el filtro previo no es válido)"
        ) from None
    return result

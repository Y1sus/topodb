# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Selección de sentencias por alcance (selección, cursor, todo) con offsets del script original.
from __future__ import annotations

from dataclasses import replace

from tdb_contracts import Engine, Statement
from tdb_mongoparse import parse_script as parse_mongo
from tdb_sqlparse import parse_script as parse_sql
from tdb_sqlparse import resolve_prepared

from tdb_session.api import Scope


def parse_script(script: str, engine: Engine) -> tuple[Statement, ...]:
    """Un analizador por lenguaje: mongosh para MongoDB, SQL para el resto."""
    if Engine(engine) is Engine.MONGODB:
        return tuple(parse_mongo(script))
    return tuple(parse_sql(script, engine))


def statements_for(
    script: str, scope: Scope, engine: Engine, *, start: int, end: int | None, cursor: int
) -> tuple[Statement, ...]:
    """Sentencias del alcance; las cadenas PREPARE se resuelven solo dentro de lo elegido."""
    chosen = _select(script, scope, engine, start=start, end=end, cursor=cursor)
    if Engine(engine) is Engine.MONGODB:
        return chosen
    return resolve_prepared(chosen, engine)


def _select(
    script: str, scope: Scope, engine: Engine, *, start: int, end: int | None, cursor: int
) -> tuple[Statement, ...]:
    if not isinstance(script, str):
        raise TypeError("script debe ser str")
    scope = Scope(scope)
    if scope is Scope.ALL:
        return tuple(parse_script(script, engine))
    if scope is Scope.SELECTION:
        stop = len(script) if end is None else end
        if not 0 <= start <= stop <= len(script):
            raise ValueError("rango de selección fuera del script")
        return tuple(_shift(s, start) for s in parse_script(script[start:stop], engine))
    if not 0 <= cursor <= len(script):
        raise ValueError("cursor fuera del script")
    statements = parse_script(script, engine)
    chosen: Statement | None = None
    for s in statements:
        s_end = s.end if s.end is not None else s.start + len(s.text)
        if s.start <= cursor <= s_end:
            return (s,)
        if s_end < cursor:
            chosen = s
    return () if chosen is None else (chosen,)


def _shift(statement: Statement, offset: int) -> Statement:
    if offset == 0:
        return statement
    end = None if statement.end is None else statement.end + offset
    return replace(statement, start=statement.start + offset, end=end)

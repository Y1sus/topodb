# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Armado único de las ediciones de filas: pasos parametrizados y literales solo para mostrar.
# ruff: noqa: S608
from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from typing import Any

from bson import ObjectId
from psycopg import sql as pg_sql
from pymysql.converters import escape_string
from tdb_contracts import ChangeSet, EditKind, Engine, RowChange, Value

from tdb_driver.errors import StatementRejected
from tdb_driver.identifiers import (
    check_table_name,
    mongo_string,
    quote_mongo,
    quote_mysql,
    quote_pg,
)

PREVIEW_VALUE_LEN = 80
ELLIPSIS = "…"
BSON_INT_MIN, BSON_INT_MAX = -(1 << 63), (1 << 63) - 1
_PLACEHOLDER = re.compile(r"%([%s])")
_OBJECT_ID = re.compile(r"\A[0-9a-fA-F]{24}\Z")


@dataclass(frozen=True, slots=True)
class SqlStep:
    """Sentencia con marcadores `%s` (y `%%` literal en los identificadores) más sus parámetros."""

    sql: str
    params: tuple[Value, ...]


@dataclass(frozen=True, slots=True)
class MongoStep:
    kind: EditKind
    flt: dict[str, Any]
    values: dict[str, Value]


def _is_mysql(engine: Engine) -> bool:
    return Engine(engine) in (Engine.MYSQL, Engine.MARIADB)


def _ident(engine: Engine, name: str) -> str:
    quoted = quote_pg(name) if Engine(engine) is Engine.POSTGRESQL else quote_mysql(name)
    return quoted.replace("%", "%%")


def _target(engine: Engine, cs: ChangeSet) -> str:
    check_table_name(cs.table, "el nombre de la tabla")
    name = _ident(engine, cs.table)
    if cs.database is None:
        return name
    check_table_name(cs.database, "el nombre de la base")
    return f"{_ident(engine, cs.database)}.{name}"


def _where(engine: Engine, key: dict[str, Value] | Any) -> SqlStep:
    parts = [f"{_ident(engine, col)} = %s" for col in key]
    return SqlStep(" AND ".join(parts), tuple(key.values()))


def sql_step(engine: Engine, cs: ChangeSet, change: RowChange) -> SqlStep:
    """UPDATE/INSERT/DELETE parametrizado de UN cambio; el texto del usuario solo va en params."""
    target = _target(engine, cs)
    if change.kind is EditKind.INSERT:
        cols = ", ".join(_ident(engine, c) for c in change.values)
        marks = ", ".join("%s" for _ in change.values)
        text = f"INSERT INTO {target} ({cols}) VALUES ({marks})"
        return SqlStep(text, tuple(change.values.values()))
    where = _where(engine, change.key)
    if change.kind is EditKind.DELETE:
        return SqlStep(f"DELETE FROM {target} WHERE {where.sql}", where.params)
    sets = ", ".join(f"{_ident(engine, c)} = %s" for c in change.values)
    return SqlStep(
        f"UPDATE {target} SET {sets} WHERE {where.sql}",
        (*change.values.values(), *where.params),
    )


def count_step(engine: Engine, cs: ChangeSet, change: RowChange) -> SqlStep:
    where = _where(engine, change.key)
    return SqlStep(f"SELECT COUNT(*) FROM {_target(engine, cs)} WHERE {where.sql}", where.params)


def _clip(text: str, max_len: int | None) -> str:
    return text if max_len is None or len(text) <= max_len else text[:max_len] + ELLIPSIS


def _sql_literal(engine: Engine, value: Value, max_len: int | None) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    mysql = _is_mysql(engine)
    if isinstance(value, bytes):
        hexed = _clip(value.hex(), max_len)
        return f"X'{hexed}'" if mysql else f"'\\x{hexed}'::bytea"
    text = _clip(value, max_len)
    if mysql:
        return "'" + escape_string(text) + "'"
    try:
        return pg_sql.Literal(text).as_string().strip()
    except Exception:  # noqa: BLE001
        return "'" + text.replace("'", "''") + "'"


def render_sql(engine: Engine, step: SqlStep, max_len: int | None = None) -> str:
    """Texto SOLO para mostrar: valores como literales escapados en una sola pasada."""
    params = iter(step.params)

    def fill(m: re.Match[str]) -> str:
        if m.group(1) == "%":
            return "%"
        return _sql_literal(engine, next(params), max_len)

    return _PLACEHOLDER.sub(fill, step.sql)


def _check_mongo_name(name: str) -> None:
    if name.startswith("$") or "." in name:
        raise StatementRejected(
            f"nombre de campo no editable en MongoDB: {name[:40]!r} (empieza con $ o contiene .)"
        )


def _check_mongo_value(name: str, value: Value) -> None:
    if isinstance(value, int) and not isinstance(value, bool):
        if not BSON_INT_MIN <= value <= BSON_INT_MAX:
            raise StatementRejected(f"entero fuera del rango de 64 bits con signo en {name[:40]!r}")


def _mongo_key_filter(key: dict[str, Value] | Any) -> dict[str, Any]:
    flt: dict[str, Any] = {}
    for name, value in key.items():
        if name == "_id" and isinstance(value, str) and _OBJECT_ID.fullmatch(value):
            flt[name] = {"$in": [ObjectId(value), value]}
        else:
            flt[name] = value
    return flt


def mongo_step(change: RowChange) -> MongoStep:
    for mapping in (change.key, change.values):
        for name, value in mapping.items():
            _check_mongo_name(name)
            _check_mongo_value(name, value)
    return MongoStep(change.kind, _mongo_key_filter(change.key), dict(change.values))


def _mongo_literal(value: Any, max_len: int | None) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, ObjectId):
        return f'ObjectId("{value}")'
    if isinstance(value, bytes):
        return f'BinData(0, "{_clip(base64.b64encode(value).decode("ascii"), max_len)}")'
    if isinstance(value, dict):
        return _mongo_document(value, max_len)
    if isinstance(value, list):
        return "[" + ", ".join(_mongo_literal(v, max_len) for v in value) + "]"
    return mongo_string(_clip(value, max_len))


def _mongo_document(doc: dict[str, Any], max_len: int | None) -> str:
    inner = ", ".join(f"{quote_mongo(k)}: {_mongo_literal(v, max_len)}" for k, v in doc.items())
    return "{" + inner + "}"


def _mongo_collection(cs: ChangeSet) -> str:
    check_table_name(cs.table, "el nombre de la tabla")
    base = "db"
    if cs.database is not None:
        check_table_name(cs.database, "el nombre de la base")
        base = f"db.getSiblingDB({quote_mongo(cs.database)})"
    return f"{base}.getCollection({quote_mongo(cs.table)})"


def render_mongo(cs: ChangeSet, step: MongoStep, max_len: int | None = None) -> str:
    target = _mongo_collection(cs)
    values = _mongo_document(step.values, max_len)
    if step.kind is EditKind.INSERT:
        return f"{target}.insertOne({values})"
    flt = _mongo_document(step.flt, max_len)
    if step.kind is EditKind.DELETE:
        return f"{target}.deleteOne({flt})"
    return f'{target}.updateOne({flt}, {{"$set": {values}}})'


def render_changes(engine: Engine, cs: ChangeSet, *, max_len: int | None = None) -> tuple[str, ...]:
    """Texto exacto (SQL o mongosh) de cada cambio, solo para mostrar: nunca se ejecuta.

    `max_len` recorta cada valor (texto, binario) a ese largo y añade `…`. Nombres no editables
    en MongoDB (`$x`, `a.b`) o enteros fuera de 64 bits lanzan `StatementRejected`.
    """
    if not isinstance(cs, ChangeSet):
        raise TypeError("se esperaba un ChangeSet")
    if Engine(engine) is Engine.MONGODB:
        return tuple(render_mongo(cs, mongo_step(c), max_len) for c in cs.changes)
    return tuple(render_sql(engine, sql_step(engine, cs, c), max_len) for c in cs.changes)


def key_text(engine: Engine, change: RowChange) -> str:
    """`col = valor, ...` de la clave (valores recortados) para los mensajes de error."""
    if Engine(engine) is Engine.MONGODB:
        return _mongo_document(dict(change.key), PREVIEW_VALUE_LEN)
    return ", ".join(
        f"{col} = {_sql_literal(engine, v, PREVIEW_VALUE_LEN)}" for col, v in change.key.items()
    )

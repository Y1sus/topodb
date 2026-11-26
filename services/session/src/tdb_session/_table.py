# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Lecturas de una tabla (SELECT, conteo): identificadores citados y filtros validados.
from __future__ import annotations

from typing import Any

from tdb_contracts import Engine
from tdb_driver import (
    StatementRejected,
    check_table_name,
    parse_mongo_plan,
    quote_mongo,
    quote_mysql,
    quote_pg,
)

from tdb_session._plan import parse_script

MAX_LIMIT = 100_000
MAX_OFFSET = 1_000_000_000
MAX_FRAGMENT = 262_144
SENTINEL = "\n;\nSELECT 1"
FIND_KEYS = frozenset({"filter", "sort", "skip", "limit"})


def _fragment(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{what} debe ser un texto")
    if "\x00" in value:
        raise ValueError(f"{what} no puede contener NUL")
    if len(value) > MAX_FRAGMENT:
        raise ValueError(f"{what} excede {MAX_FRAGMENT} caracteres")
    return value.strip()


def _bounded(value: object, what: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{what} debe ser un entero entre {low} y {high}")
    return value


def _mongo_target(table: str, database: str | None) -> str:
    base = "db" if database is None else f"db.getSiblingDB({quote_mongo(database)})"
    return f"{base}.getCollection({quote_mongo(table)})"


def _sql_target(engine: Engine, table: str, database: str | None) -> str:
    quote = quote_pg if engine is Engine.POSTGRESQL else quote_mysql
    name = quote(table)
    return name if database is None else f"{quote(database)}.{name}"


def _names(table: str, database: str | None) -> None:
    check_table_name(table, "el nombre de la tabla")
    if database is not None:
        check_table_name(database, "el nombre de la base")


def count_rows_sql(engine: Engine, table: str, database: str | None = None) -> str:
    """Texto de `SELECT COUNT(*)` (mongosh: `countDocuments({})`); no ejecuta nada."""
    _names(table, database)
    if Engine(engine) is Engine.MONGODB:
        text = f"{_mongo_target(table, database)}.countDocuments({{}})"
        _check_mongo(text, table, database, op="count_documents")
        return text
    return f"SELECT COUNT(*) FROM {_sql_target(engine, table, database)}"  # noqa: S608


def _destructive(engine: Engine, table: str, database: str | None, verb: str, mongo_op: str) -> str:
    """Texto de `TRUNCATE`/`DROP` sobre UNA tabla o vista; el guard decide si se ejecuta."""
    _names(table, database)
    engine = Engine(engine)
    if engine is Engine.MONGODB:
        method = "deleteMany({})" if verb == "TRUNCATE TABLE" else "drop()"
        text = f"{_mongo_target(table, database)}.{method}"
        _check_mongo(text, table, database, op=mongo_op, write=True)
        return text
    text = f"{verb} {_sql_target(engine, table, database)}"
    _one_statement(engine, text, "el nombre")
    return text


def truncate_table_sql(engine: Engine, table: str, database: str | None = None) -> str:
    """`TRUNCATE TABLE x` (mongosh: `deleteMany({})`). Texto puro: no ejecuta nada."""
    return _destructive(engine, table, database, "TRUNCATE TABLE", "delete_many")


def drop_table_sql(engine: Engine, table: str, database: str | None = None) -> str:
    """`DROP TABLE x` (mongosh: `drop()`). Texto puro: no ejecuta nada."""
    return _destructive(engine, table, database, "DROP TABLE", "drop")


def drop_view_sql(engine: Engine, view: str, database: str | None = None) -> str:
    """`DROP VIEW x` (mongosh: `drop()`, igual que una colección). Texto puro."""
    return _destructive(engine, view, database, "DROP VIEW", "drop")


def select_table_sql(
    engine: Engine,
    table: str,
    database: str | None = None,
    *,
    where: str = "",
    order_by: str = "",
    limit: int | None = 200,
    offset: int = 0,
) -> str:
    """Texto de una lectura acotada de la tabla. `where` y `order_by` son SQL (o JSON mongosh)
    del usuario y van tal cual; se rechazan si dejan de ser UNA sentencia que conserva el límite.
    `limit=None` omite LIMIT (exportación completa) y exige `offset=0`: MySQL no admite OFFSET
    sin LIMIT.
    """
    _names(table, database)
    where = _fragment(where, "where")
    order_by = _fragment(order_by, "order_by")
    if limit is not None:
        limit = _bounded(limit, "limit", 1, MAX_LIMIT)
    offset = _bounded(offset, "offset", 0, MAX_OFFSET)
    if limit is None and offset:
        raise ValueError("sin limit no hay offset: la lectura completa empieza en 0")
    engine = Engine(engine)
    if engine is Engine.MONGODB:
        return _select_mongo(table, database, where, order_by, limit, offset)
    target = _sql_target(engine, table, database)
    if where:
        _one_statement(engine, _assemble(target, where, "", limit, offset), "where")
    if order_by:
        _one_statement(engine, _assemble(target, where, order_by, limit, offset), "order_by")
    return _assemble(target, where, order_by, limit, offset)


def _assemble(target: str, where: str, order_by: str, limit: int | None, offset: int) -> str:
    lines = ["SELECT *", f"FROM {target}"]
    if where:
        lines.append(f"WHERE {where}")
    if order_by:
        lines.append(f"ORDER BY {order_by}")
    if limit is not None:
        lines.append(f"LIMIT {limit}" + (f" OFFSET {offset}" if offset else ""))
    return "\n".join(lines)


def _one_statement(engine: Engine, text: str, what: str) -> None:
    """El mismo separador que plan(): con un centinela detrás, el texto debe quedar como la
    primera de dos sentencias exactas. Un `;` fuera de cadenas o un comentario/cadena sin
    cerrar (que se tragaría el LIMIT y el centinela) rompen esa igualdad."""
    stmts = parse_script(text + SENTINEL, engine)
    if len(stmts) != 2 or stmts[0].text != text:
        raise ValueError(
            f"{what} no se pudo aislar como una sola sentencia de lectura: sin ';' fuera de "
            "cadenas, sin comentarios o cadenas sin cerrar y con '' en vez de \\' dentro de cadenas"
        )


def _select_mongo(
    table: str, database: str | None, where: str, order_by: str, limit: int | None, offset: int
) -> str:
    text = f"{_mongo_target(table, database)}.find({where or '{}'})"
    if order_by:
        text += f".sort({order_by})"
    text += f".skip({offset})"
    if limit is not None:
        text += f".limit({limit})"
    plan = _check_mongo(text, table, database, op="find")
    args = plan.args
    if not set(args) <= FIND_KEYS or args.get("limit") != limit or args.get("skip", 0) != offset:
        raise ValueError("where u order_by alteran la lectura: deben ser solo documentos JSON")
    if ("sort" in args) != bool(order_by):
        raise ValueError("order_by alteró la lectura: debe ser un documento JSON")
    return text


def _check_mongo(
    text: str, table: str, database: str | None, *, op: str, write: bool = False
) -> Any:
    """Valida con el intérprete estricto del driver: una sola sentencia de ESTA colección."""
    stmts = parse_script(text, Engine.MONGODB)
    if len(stmts) != 1 or stmts[0].text != text:
        raise ValueError("el filtro debe ser una sola sentencia de lectura")
    try:
        plan = parse_mongo_plan(text)
    except StatementRejected as exc:
        raise ValueError(f"nombre o filtro no válido para MongoDB: {exc}") from None
    if (
        plan.op != op
        or plan.write != write
        or plan.collection != table
        or plan.database != database
    ):
        raise ValueError("where u order_by alteran la sentencia: deben ser solo documentos JSON")
    return plan

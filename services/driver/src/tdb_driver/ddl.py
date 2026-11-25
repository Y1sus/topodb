# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# DDL de una tabla desde su esquema: PostgreSQL sintetizado y MongoDB en JSON (puro, sin red).
from __future__ import annotations

from typing import Any

from bson import json_util

from tdb_driver.identifiers import quote_pg
from tdb_driver.schema import TableDetail

IDENTITY = {"identity always": "ALWAYS", "identity by default": "BY DEFAULT"}
_SKIP_ACTION = "NO ACTION"


def _qualified(schema: str, name: str) -> str:
    return f"{quote_pg(schema)}.{quote_pg(name)}"


def _ref(schema: str, ref_table: str) -> str:
    """`schema.tabla` del snapshot (misma convención): sin punto, es del mismo esquema."""
    ref_schema, dot, name = ref_table.partition(".")
    return _qualified(ref_schema, name) if dot and name else _qualified(schema, ref_table)


def _column(col: Any) -> str:
    parts = [quote_pg(col.name), col.type_name]
    if col.extra in IDENTITY:
        parts.append(f"GENERATED {IDENTITY[col.extra]} AS IDENTITY")
    elif col.extra == "generated stored" and col.default is not None:
        parts.append(f"GENERATED ALWAYS AS ({col.default}) STORED")
    if not col.nullable:
        parts.append("NOT NULL")
    if col.default is not None and col.extra not in IDENTITY and col.extra != "generated stored":
        parts.append(f"DEFAULT {col.default}")
    return " ".join(parts)


def _index_column(name: str, known: set[str]) -> str:
    """Las expresiones llegan como `(expr)`: se emiten tal cual salvo que exista esa columna."""
    if name not in known and name.startswith("(") and name.endswith(")"):
        return name
    return quote_pg(name)


def pg_table_ddl(schema: str, table: TableDetail) -> str:
    """CREATE TABLE + CREATE INDEX + ALTER TABLE ... ADD CONSTRAINT (claves foráneas).

    Se pierde lo que el esquema no lleva: método y cláusulas de los índices (WHERE, INCLUDE),
    restricciones CHECK/EXCLUDE, nombre de la PK, particionado, colación y comentarios.
    """
    target = _qualified(schema, table.name)
    lines = [f"    {_column(c)}" for c in table.columns]
    if table.primary_key:
        lines.append("    PRIMARY KEY (" + ", ".join(quote_pg(c) for c in table.primary_key) + ")")
    body = ",\n".join(lines)
    out = [f"CREATE TABLE {target} (\n{body}\n);" if lines else f"CREATE TABLE {target} ();"]
    known = {c.name for c in table.columns}
    for ix in table.indexes:
        unique = "UNIQUE " if ix.unique else ""
        cols = ", ".join(_index_column(c, known) for c in ix.columns)
        out.append(f"CREATE {unique}INDEX {quote_pg(ix.name)} ON {target} ({cols});")
    for fk in table.foreign_keys:
        cols = ", ".join(quote_pg(c) for c in fk.columns)
        refs = ", ".join(quote_pg(c) for c in fk.ref_columns)
        sql = (
            f"ALTER TABLE {target} ADD CONSTRAINT {quote_pg(fk.name)} "
            f"FOREIGN KEY ({cols}) REFERENCES {_ref(schema, fk.ref_table)} ({refs})"
        )
        for word, action in (("DELETE", fk.on_delete), ("UPDATE", fk.on_update)):
            if action and action != _SKIP_ACTION:
                sql += f" ON {word} {action}"
        out.append(sql + ";")
    return "\n".join(out)


def pg_view_ddl(schema: str, table: TableDetail, definition: str) -> str:
    """CREATE [MATERIALIZED] VIEW con la definición que da `pg_get_viewdef`."""
    word = "MATERIALIZED VIEW" if table.kind == "materialized view" else "VIEW"
    body = definition.strip().removesuffix(";")
    return f"CREATE {word} {_qualified(schema, table.name)} AS\n{body};"


def mongo_ddl(database: str, name: str, kind: str, options: Any, indexes: list[Any]) -> str:
    """JSON con base, colección, opciones (validador, capped, ...) e índices completos."""
    doc = {
        "database": database,
        "collection": name,
        "type": kind,
        "options": options or {},
        "indexes": indexes,
    }
    return json_util.dumps(
        doc, indent=2, ensure_ascii=False, json_options=json_util.RELAXED_JSON_OPTIONS
    )

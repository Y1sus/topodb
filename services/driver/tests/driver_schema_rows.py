# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modelo sintético de esquema: filas de information_schema / pg_catalog y snapshot esperado.
# ruff: noqa: S311
from __future__ import annotations

import random
from typing import Any

from driver_fakes import Result
from tdb_contracts import (
    ColumnSchema,
    Engine,
    ForeignKeySchema,
    IndexSchema,
    SchemaSnapshot,
    TableSchema,
)

MY_EXTRA = {"generated": "VIRTUAL GENERATED", "generated stored": "STORED GENERATED"}
PG_IDENT = {"identity always": "a", "identity by default": "d"}
PG_GEN = {"generated stored": "s"}
ACTIONS = ["CASCADE", "SET NULL", "RESTRICT", "NO ACTION", "SET DEFAULT"]
PG_ACTION = {"NO ACTION": "a", "RESTRICT": "r", "CASCADE": "c", "SET NULL": "n", "SET DEFAULT": "d"}
PG_TYPES = ["integer", "bigint", "character varying(120)", "numeric(10,2)", "text", "boolean"]
MY_TYPES = ["int unsigned", "bigint", "varchar(120)", "decimal(10,2)", "text", "tinyint(1)"]
DEFAULTS = [None, "0", "''", "CURRENT_TIMESTAMP", "'it''s'", "日本", "x; DROP TABLE t"]
NAMES = ["a", "id", "Zeta", "ñandú", "a`b", 'q"t', "x y", "日本語", "semi;colon", "%s"]


def snapshot(engine: Engine, database: str, tables: list[TableSchema]) -> SchemaSnapshot:
    return SchemaSnapshot(engine, database, tuple(sorted(tables, key=lambda t: t.name)))


def mysql_script(
    srv: Any, drv: Any, db: str, tables: list[TableSchema], views: tuple[str, ...] = ()
):
    """Programa las 5 consultas de MySqlDriver con las filas que daría el servidor."""
    mariadb = "mariadb" in drv._server_info().lower()
    cols, idx, fks = [], [], []
    for t in tables:
        for i, c in enumerate(t.columns, 1):
            generated = c.extra in MY_EXTRA
            extra = MY_EXTRA.get(c.extra, c.extra)
            cols.append(
                (
                    t.name,
                    c.name,
                    i,
                    c.type_name,
                    "YES" if c.nullable else "NO",
                    None if generated else c.default,
                    extra,
                    c.default if generated else None,
                )
            )
        for seq, col in enumerate(t.primary_key, 1):
            idx.append((t.name, "PRIMARY", 0, seq, col, None))
        for ix in t.indexes:
            for seq, col in enumerate(ix.columns, 1):
                expr = col[1:-1] if col.startswith("(") else None
                idx.append(
                    (t.name, ix.name, 0 if ix.unique else 1, seq, None if expr else col, expr)
                )
        for fk in t.foreign_keys:
            ref_schema, _, ref_table = fk.ref_table.rpartition(".")
            for seq, (c, rc) in enumerate(zip(fk.columns, fk.ref_columns, strict=True), 1):
                row = (t.name, fk.name, seq, c, ref_schema or db, ref_table, rc)
                fks.append((*row, fk.on_delete, fk.on_update))
    for v in views:
        cols.append((v, "vcol", 1, "int", "YES", None, "", None))
    if mariadb:
        idx = [(*r[:5], None) for r in idx]
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[(db,)]))
    srv.on(drv.SQL_SCHEMA_TABLES, Result(rows=[(t.name,) for t in tables]))
    srv.on(drv.SQL_SCHEMA_COLUMNS, Result(rows=cols))
    index_sql = drv.SQL_SCHEMA_INDEXES_NO_EXPR if mariadb else drv.SQL_SCHEMA_INDEXES
    srv.on(index_sql, Result(rows=idx))
    srv.on(drv.SQL_SCHEMA_FKS, Result(rows=fks))


def pg_script(srv: Any, drv: Any, schema: str, tables: list[TableSchema]) -> None:
    """Programa las 5 consultas de PgDriver con las filas que daría el servidor."""
    cols, idx, pks, fks = [], [], [], []
    for t in tables:
        if not t.columns:
            cols.append((t.name, None, None, None, None, None, None, None))
        for i, c in enumerate(t.columns, 1):
            cols.append(
                (
                    t.name,
                    c.name,
                    i,
                    c.type_name,
                    not c.nullable,
                    c.default,
                    PG_IDENT.get(c.extra, ""),
                    PG_GEN.get(c.extra, ""),
                )
            )
        for seq, col in enumerate(t.primary_key, 1):
            pks.append((t.name, seq, col))
        for ix in t.indexes:
            for seq, col in enumerate(ix.columns, 1):
                idx.append((t.name, ix.name, ix.unique, seq, col))
        for fk in t.foreign_keys:
            ref_schema, _, ref_table = fk.ref_table.rpartition(".")
            for seq, (c, rc) in enumerate(zip(fk.columns, fk.ref_columns, strict=True), 1):
                row = (t.name, fk.name, seq, c, ref_schema or schema, ref_table, rc)
                fks.append((*row, PG_ACTION[fk.on_delete], PG_ACTION[fk.on_update]))
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[(schema,)]))
    srv.on(drv.SQL_SCHEMA_COLUMNS, Result(rows=cols))
    srv.on(drv.SQL_SCHEMA_INDEXES, Result(rows=idx))
    srv.on(drv.SQL_SCHEMA_PKS, Result(rows=pks))
    srv.on(drv.SQL_SCHEMA_FKS, Result(rows=fks))


def _random_fk(rng: random.Random, k: int, names: list[str]) -> ForeignKeySchema:
    cols = tuple(rng.sample(names, rng.randint(1, min(2, len(names)))))
    return ForeignKeySchema(
        f"fk{k}",
        cols,
        rng.choice(["other", "otra_base.tabla"]),
        tuple(f"r{j}" for j in range(len(cols))),
        rng.choice(ACTIONS),
        rng.choice(ACTIONS),
    )


def random_tables(rng: random.Random, engine: Engine, n: int, db: str = "app") -> list[TableSchema]:
    pg = engine is Engine.POSTGRESQL
    types = PG_TYPES if pg else MY_TYPES
    extras = ["", "", "", "auto_increment", "DEFAULT_GENERATED", "generated", "generated stored"]
    if pg:
        extras = ["", "", "", "identity always", "identity by default", "generated stored"]
    out = []
    for ti in range(n):
        names = rng.sample(NAMES + [f"c{k}" for k in range(8)], rng.randint(1, 7))
        columns = tuple(
            ColumnSchema(
                c, rng.choice(types), rng.random() < 0.5, rng.choice(DEFAULTS), rng.choice(extras)
            )
            for c in names
        )
        pk = tuple(rng.sample(names, rng.randint(0, min(3, len(names)))))
        indexes = tuple(
            IndexSchema(
                f"ix{k}_{rng.choice(NAMES)}",
                tuple(
                    rng.sample(names, rng.randint(1, min(3, len(names))))
                    + (
                        ["(lower(x))"]
                        if engine is not Engine.MARIADB and rng.random() < 0.2
                        else []
                    )
                ),
                rng.random() < 0.4,
            )
            for k in range(rng.randint(0, 3))
        )
        fks = tuple(_random_fk(rng, k, names) for k in range(rng.randint(0, 2)))
        out.append(TableSchema(f"t{ti}_{rng.choice(NAMES)}", columns, pk, indexes, fks))
    seen: set[str] = set()
    return [t for t in out if not (t.name in seen or seen.add(t.name))]


def sorted_expected(tables: list[TableSchema]) -> list[TableSchema]:
    """Orden canónico del snapshot: tablas, índices y claves por nombre; columnas por posición."""
    return sorted(
        (
            TableSchema(
                t.name,
                t.columns,
                t.primary_key,
                tuple(sorted(t.indexes, key=lambda i: i.name)),
                tuple(sorted(t.foreign_keys, key=lambda f: f.name)),
            )
            for t in tables
        ),
        key=lambda t: t.name,
    )


def shuffle_rows(rng: random.Random, srv: Any) -> None:
    """Baraja las filas programadas y duplica algunas: el mapeo no puede depender del orden."""
    for res in srv.script.values():
        if isinstance(res, Result) and len(res.rows) > 1:
            res.rows = res.rows + [r for r in res.rows if rng.random() < 0.2]
            rng.shuffle(res.rows)

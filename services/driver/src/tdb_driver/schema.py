# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Mapeo puro de filas de information_schema / pg_catalog a SchemaSnapshot (sin red, determinista).
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from tdb_contracts import (
    ColumnSchema,
    Engine,
    ForeignKeySchema,
    IndexSchema,
    SchemaSnapshot,
    TableSchema,
)

Rows = Iterable[Sequence[Any]]

VIEW_KINDS = frozenset({"view", "materialized view"})
MYSQL_KINDS = {"VIEW": "view", "SYSTEM VIEW": "view"}
PG_RELKINDS = {
    "r": "table",
    "p": "table",
    "f": "foreign table",
    "v": "view",
    "m": "materialized view",
}


@dataclass(frozen=True, slots=True)
class TableDetail(TableSchema):
    """TableSchema de una sola tabla más su clase: `table`, `view`, `materialized view`,
    `foreign table` (PostgreSQL) o `collection` (MongoDB). Las vistas no traen índices ni FK."""

    kind: str = "table"

    @property
    def is_view(self) -> bool:
        return self.kind in VIEW_KINDS


def detail(table: TableSchema, kind: str) -> TableDetail:
    return TableDetail(
        table.name, table.columns, table.primary_key, table.indexes, table.foreign_keys, kind
    )


PG_ACTIONS = {
    "a": "NO ACTION",
    "r": "RESTRICT",
    "c": "CASCADE",
    "n": "SET NULL",
    "d": "SET DEFAULT",
}
PG_IDENTITY = {"a": "identity always", "d": "identity by default"}
PG_GENERATED = {"s": "generated stored", "v": "generated virtual"}
_STORED = re.compile(r"\bSTORED\s+GENERATED\b", re.I)
_VIRTUAL = re.compile(r"\bVIRTUAL\s+GENERATED\b", re.I)


def _s(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", "replace")
    return str(value)


def text(value: Any) -> str:
    return _s(value) or ""


def _flag(value: Any) -> bool:
    return str(_s(value)).strip().lower() in ("1", "true", "t", "yes")


def _ord(value: Any) -> int:
    return int(value) if value is not None else 0


def _ordered(items: dict[int, str]) -> tuple[str, ...]:
    return tuple(items[k] for k in sorted(items))


def _mysql_extra(extra: Any) -> tuple[str, bool]:
    raw = text(extra)
    generated = bool(_STORED.search(raw) or _VIRTUAL.search(raw))
    raw = _VIRTUAL.sub("generated", _STORED.sub("generated stored", raw))
    return " ".join(raw.split()), generated


def _mysql_ref(schema: str, ref_schema: str, ref_table: str) -> str:
    return ref_table if ref_schema == schema else f"{ref_schema}.{ref_table}"


def _finish(
    engine: Engine,
    database: str,
    columns: dict[str, dict[str, tuple[int, ColumnSchema]]],
    pks: dict[str, dict[int, str]],
    indexes: dict[str, dict[str, tuple[bool, dict[int, str]]]],
    fks: dict[str, dict[str, dict[str, Any]]],
) -> SchemaSnapshot:
    tables = []
    for name in sorted(columns):
        cols = tuple(c for _, c in sorted(columns[name].values(), key=lambda p: (p[0], p[1].name)))
        idx = tuple(
            IndexSchema(n, _ordered(cols_by_seq), unique)
            for n, (unique, cols_by_seq) in sorted(indexes.get(name, {}).items())
            if cols_by_seq
        )
        fkeys = []
        for n, fk in sorted(fks.get(name, {}).items()):
            keys = sorted(fk["cols"])
            fkeys.append(
                ForeignKeySchema(
                    name=n,
                    columns=tuple(fk["cols"][k][0] for k in keys),
                    ref_table=fk["ref_table"],
                    ref_columns=tuple(fk["cols"][k][1] for k in keys),
                    on_delete=fk["on_delete"],
                    on_update=fk["on_update"],
                )
            )
        tables.append(TableSchema(name, cols, _ordered(pks.get(name, {})), idx, tuple(fkeys)))
    return SchemaSnapshot(engine, database, tuple(tables))


def build_mysql_snapshot(
    engine: Engine,
    database: str,
    tables: Rows,
    columns: Rows,
    indexes: Rows,
    fks: Rows,
    *,
    mariadb: bool = False,
) -> SchemaSnapshot:
    """Filas (ver SQL de MySqlDriver): solo las tablas de `tables` entran al snapshot."""
    known = {text(r[0]) for r in tables}
    cols: dict[str, dict[str, tuple[int, ColumnSchema]]] = {t: {} for t in known}
    for r in columns:
        t, cname = text(r[0]), text(r[1])
        if t not in known or cname in cols[t]:
            continue
        extra, generated = _mysql_extra(r[6])
        default = _s(r[5])
        if generated:
            default = _s(r[7]) or None
        elif mariadb and default == "NULL":
            default = None
        cols[t][cname] = (
            _ord(r[2]),
            ColumnSchema(cname, text(r[3]), text(r[4]).upper() != "NO", default, extra),
        )
    pks: dict[str, dict[int, str]] = {}
    idx: dict[str, dict[str, tuple[bool, dict[int, str]]]] = {}
    for r in indexes:
        t, iname = text(r[0]), text(r[1])
        if t not in known:
            continue
        col = _s(r[4])
        if col is None:
            col = "(" + text(r[5]) + ")"
        if iname == "PRIMARY":
            pks.setdefault(t, {}).setdefault(_ord(r[3]), col)
            continue
        unique, by_seq = idx.setdefault(t, {}).setdefault(iname, (not _flag(r[2]), {}))
        by_seq.setdefault(_ord(r[3]), col)
    fk_map: dict[str, dict[str, dict[str, Any]]] = {}
    for r in fks:
        t, fname = text(r[0]), text(r[1])
        if t not in known:
            continue
        fk = fk_map.setdefault(t, {}).setdefault(
            fname,
            {
                "cols": {},
                "ref_table": _mysql_ref(database, text(r[4]), text(r[5])),
                "on_delete": text(r[7]).upper() or None,
                "on_update": text(r[8]).upper() or None,
            },
        )
        fk["cols"].setdefault(_ord(r[2]), (text(r[3]), text(r[6])))
    return _finish(engine, database, cols, pks, idx, fk_map)


def build_pg_snapshot(
    database: str,
    columns: Rows,
    indexes: Rows,
    pks: Rows,
    fks: Rows,
) -> SchemaSnapshot:
    """Filas (ver SQL de PgDriver). `columns` trae una fila por tabla aunque no tenga columnas."""
    cols: dict[str, dict[str, tuple[int, ColumnSchema]]] = {}
    for r in columns:
        t = text(r[0])
        bucket = cols.setdefault(t, {})
        cname = _s(r[1])
        if cname is None or cname in bucket:
            continue
        extra = PG_IDENTITY.get(text(r[6])) or PG_GENERATED.get(text(r[7]), "")
        bucket[cname] = (
            _ord(r[2]),
            ColumnSchema(cname, text(r[3]), not _flag(r[4]), _s(r[5]), extra),
        )
    known = set(cols)
    pk_map: dict[str, dict[int, str]] = {}
    for r in pks:
        t = text(r[0])
        if t in known:
            pk_map.setdefault(t, {}).setdefault(_ord(r[1]), text(r[2]))
    idx: dict[str, dict[str, tuple[bool, dict[int, str]]]] = {}
    for r in indexes:
        t = text(r[0])
        if t not in known:
            continue
        unique, by_seq = idx.setdefault(t, {}).setdefault(text(r[1]), (_flag(r[2]), {}))
        by_seq.setdefault(_ord(r[3]), text(r[4]))
    fk_map: dict[str, dict[str, dict[str, Any]]] = {}
    for r in fks:
        t = text(r[0])
        if t not in known:
            continue
        ref_schema, ref_table = text(r[4]), text(r[5])
        fk = fk_map.setdefault(t, {}).setdefault(
            text(r[1]),
            {
                "cols": {},
                "ref_table": ref_table if ref_schema == database else f"{ref_schema}.{ref_table}",
                "on_delete": PG_ACTIONS.get(text(r[7]), text(r[7]).upper() or None),
                "on_update": PG_ACTIONS.get(text(r[8]), text(r[8]).upper() or None),
            },
        )
        fk["cols"].setdefault(_ord(r[2]), (text(r[3]), text(r[6])))
    return _finish(Engine.POSTGRESQL, database, cols, pk_map, idx, fk_map)


def build_mysql_table(
    engine: Engine,
    database: str,
    table: str,
    table_type: str,
    columns: Rows,
    indexes: Rows,
    fks: Rows,
    *,
    mariadb: bool = False,
) -> TableDetail:
    """Una sola tabla (o vista) con las filas ya filtradas por nombre; reutiliza el snapshot."""
    snap = build_mysql_snapshot(
        engine, database, [(table,)], columns, indexes, fks, mariadb=mariadb
    )
    return detail(snap.tables[0], MYSQL_KINDS.get(table_type.upper(), "table"))


def build_pg_table(
    database: str, table: str, columns: Rows, indexes: Rows, pks: Rows, fks: Rows
) -> TableDetail:
    """Una sola tabla; `columns` trae `relkind` en la posición 8 (no vacío: existe la relación)."""
    rows = list(columns)
    snap = build_pg_snapshot(database, rows, indexes, pks, fks)
    kind = PG_RELKINDS.get(text(rows[0][8]), "table") if rows else "table"
    found = next((t for t in snap.tables if t.name == table), None)
    if found is None:
        raise LookupError(table)
    return detail(found, kind)

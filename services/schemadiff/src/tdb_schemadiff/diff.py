# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Núcleo del diff de esquemas: empareja tablas, columnas, claves primarias, índices y FKs.
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable
from typing import Any

from tdb_contracts import (
    ChangeKind,
    ColumnSchema,
    Engine,
    ForeignKeySchema,
    IndexSchema,
    SchemaChange,
    SchemaDiff,
    SchemaSnapshot,
    TableSchema,
)

from tdb_schemadiff.normalize import (
    normalize_action,
    normalize_default,
    normalize_extra,
    normalize_type,
)

K = ChangeKind
_ORDER = {kind: i for i, kind in enumerate(ChangeKind)}


class SchemaDiffError(ValueError):
    pass


def _by_name(items: Iterable[Any], what: str, where: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items:
        if item.name in out:
            raise SchemaDiffError(f"{what} repetido {item.name!r} en {where}")
        out[item.name] = item
    return out


def _flat(text: str) -> str:
    return text.replace("\n", "\\n")


def _cols(names: tuple[str, ...]) -> str:
    return "(" + ", ".join(names) + ")"


def is_rename(change: SchemaChange) -> bool:
    return (
        change.kind in (K.INDEX_CHANGED, K.FOREIGN_KEY_CHANGED)
        and change.left is not None
        and not change.left.startswith("(")
    )


def _col_parts(engine: Engine, c: ColumnSchema, shown: Collection[str], *, changed: bool) -> str:
    default = normalize_default(c.default)
    extra = normalize_extra(c.extra)
    parts: list[str] = []
    if "type" in shown:
        parts.append(normalize_type(engine, c.type_name))
    if "null" in shown:
        parts.append("NULL" if c.nullable else "NOT NULL")
    if "default" in shown:
        if default is not None:
            parts.append(f"DEFAULT {default}")
        elif changed:
            parts.append("sin default")
    if "extra" in shown:
        if extra:
            parts.append(extra)
        elif changed:
            parts.append("sin extra")
    return _flat(" ".join(parts))


def _col_diff(
    engine: Engine, a: ColumnSchema, b: ColumnSchema, ignore_extra: bool
) -> tuple[str, ...]:
    out = []
    if normalize_type(engine, a.type_name) != normalize_type(engine, b.type_name):
        out.append("type")
    if a.nullable != b.nullable:
        out.append("null")
    if normalize_default(a.default) != normalize_default(b.default):
        out.append("default")
    if not ignore_extra and normalize_extra(a.extra) != normalize_extra(b.extra):
        out.append("extra")
    return tuple(out)


def _diff_named(
    table: str,
    lmap: dict[str, Any],
    rmap: dict[str, Any],
    sig: Callable[[Any], Any],
    text: Callable[[Any], str],
    kinds: tuple[ChangeKind, ChangeKind, ChangeKind],
    out: list[SchemaChange],
) -> None:
    only_l, only_r, changed = kinds
    for name in lmap.keys() & rmap.keys():
        if sig(lmap[name]) != sig(rmap[name]):
            out.append(SchemaChange(changed, table, name, text(lmap[name]), text(rmap[name])))
    lgroups: dict[Any, list[str]] = {}
    rgroups: dict[Any, list[str]] = {}
    for name in sorted(lmap.keys() - rmap.keys()):
        lgroups.setdefault(sig(lmap[name]), []).append(name)
    for name in sorted(rmap.keys() - lmap.keys()):
        rgroups.setdefault(sig(rmap[name]), []).append(name)
    for s, lnames in lgroups.items():
        rnames = rgroups.get(s, [])
        for ln, rn in zip(lnames, rnames, strict=False):
            out.append(SchemaChange(changed, table, ln, ln, rn))
        paired = min(len(lnames), len(rnames))
        for ln in lnames[paired:]:
            out.append(SchemaChange(only_l, table, ln, text(lmap[ln])))
        if paired < len(rnames):
            rgroups[s] = rnames[paired:]
        else:
            rgroups.pop(s, None)
    for rnames in rgroups.values():
        for rn in rnames:
            out.append(SchemaChange(only_r, table, rn, None, text(rmap[rn])))


def _diff_table(
    engine: Engine,
    name: str,
    lt: TableSchema,
    rt: TableSchema,
    ignore_extra: bool,
    out: list[SchemaChange],
) -> None:
    lcols = _by_name(lt.columns, "columna", f"tabla {name!r}")
    rcols = _by_name(rt.columns, "columna", f"tabla {name!r}")
    allattrs = ("type", "null", "default") + (() if ignore_extra else ("extra",))
    for cn in lcols.keys() - rcols.keys():
        out.append(
            SchemaChange(
                K.COLUMN_ONLY_LEFT, name, cn, _col_parts(engine, lcols[cn], allattrs, changed=False)
            )
        )
    for cn in rcols.keys() - lcols.keys():
        out.append(
            SchemaChange(
                K.COLUMN_ONLY_RIGHT,
                name,
                cn,
                None,
                _col_parts(engine, rcols[cn], allattrs, changed=False),
            )
        )
    for cn in lcols.keys() & rcols.keys():
        if lcols[cn] == rcols[cn]:
            continue
        diff = _col_diff(engine, lcols[cn], rcols[cn], ignore_extra)
        if diff:
            out.append(
                SchemaChange(
                    K.COLUMN_CHANGED,
                    name,
                    cn,
                    _col_parts(engine, lcols[cn], diff, changed=True),
                    _col_parts(engine, rcols[cn], diff, changed=True),
                )
            )
    if lt.primary_key != rt.primary_key:
        out.append(
            SchemaChange(
                K.PRIMARY_KEY_CHANGED,
                name,
                None,
                _cols(lt.primary_key) if lt.primary_key else "(ninguna)",
                _cols(rt.primary_key) if rt.primary_key else "(ninguna)",
            )
        )

    def idx_sig(i: IndexSchema) -> tuple[tuple[str, ...], bool]:
        return (i.columns, i.unique)

    def idx_text(i: IndexSchema) -> str:
        return _cols(i.columns) + (" UNIQUE" if i.unique else "")

    _diff_named(
        name,
        _by_name(lt.indexes, "índice", f"tabla {name!r}"),
        _by_name(rt.indexes, "índice", f"tabla {name!r}"),
        idx_sig,
        idx_text,
        (K.INDEX_ONLY_LEFT, K.INDEX_ONLY_RIGHT, K.INDEX_CHANGED),
        out,
    )

    def fk_sig(f: ForeignKeySchema) -> tuple[Any, ...]:
        return (
            f.columns,
            f.ref_table,
            f.ref_columns,
            normalize_action(engine, f.on_delete),
            normalize_action(engine, f.on_update),
        )

    def fk_text(f: ForeignKeySchema) -> str:
        return (
            f"{_cols(f.columns)} -> {f.ref_table}{_cols(f.ref_columns)}"
            f" ON DELETE {normalize_action(engine, f.on_delete)}"
            f" ON UPDATE {normalize_action(engine, f.on_update)}"
        )

    _diff_named(
        name,
        _by_name(lt.foreign_keys, "clave foránea", f"tabla {name!r}"),
        _by_name(rt.foreign_keys, "clave foránea", f"tabla {name!r}"),
        fk_sig,
        fk_text,
        (K.FOREIGN_KEY_ONLY_LEFT, K.FOREIGN_KEY_ONLY_RIGHT, K.FOREIGN_KEY_CHANGED),
        out,
    )


def diff_snapshots(
    left: SchemaSnapshot,
    right: SchemaSnapshot,
    *,
    left_label: str = "izquierda",
    right_label: str = "derecha",
    ignore_tables: Collection[str] = (),
    ignore_extra: bool = False,
) -> SchemaDiff:
    if left.engine != right.engine:
        raise SchemaDiffError(
            f"motores distintos: {left_label} es {left.engine.value} y "
            f"{right_label} es {right.engine.value}; solo se comparan esquemas del mismo motor"
        )
    engine = left.engine
    ignored = frozenset(ignore_tables)
    ltabs = _by_name(left.tables, "tabla", left_label)
    rtabs = _by_name(right.tables, "tabla", right_label)
    out: list[SchemaChange] = []
    for tn in ltabs.keys() | rtabs.keys():
        if tn in ignored:
            continue
        if tn not in rtabs:
            out.append(SchemaChange(K.TABLE_ONLY_LEFT, tn))
        elif tn not in ltabs:
            out.append(SchemaChange(K.TABLE_ONLY_RIGHT, tn))
        elif ltabs[tn] != rtabs[tn]:
            _diff_table(engine, tn, ltabs[tn], rtabs[tn], ignore_extra, out)
    out.sort(key=lambda c: (c.table, _ORDER[c.kind], c.name or "", c.left or "", c.right or ""))
    return SchemaDiff(left_label, right_label, engine, tuple(out))


def summarize(diff: SchemaDiff) -> dict[str, int]:
    counts = Counter(c.kind for c in diff.changes)
    return {kind.value: counts.get(kind, 0) for kind in ChangeKind}

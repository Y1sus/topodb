# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contratos de esquema: instantánea de una base (tablas, columnas, índices, claves) y su diff.
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from tdb_contracts._validate import (
    at,
    check_keys,
    expect_mapping,
    get_bool,
    get_enum,
    get_str,
    join,
)
from tdb_contracts.connection import Engine
from tdb_contracts.errors import ContractError
from tdb_contracts.version import SCHEMA_VERSION


def _names(d: Any, key: str, path: str, *, allow_empty: bool = True) -> tuple[str, ...]:
    raw = d.get(key, [])
    if not isinstance(raw, (list, tuple)):
        raise ContractError(join(path, key), "se esperaba una lista")
    out: list[str] = []
    for i, item in enumerate(raw):
        where = at(join(path, key), i)
        if not isinstance(item, str) or not item or "\x00" in item or "\n" in item:
            raise ContractError(where, "se esperaba un nombre no vacío")
        out.append(item)
    if not allow_empty and not out:
        raise ContractError(join(path, key), "no puede estar vacío")
    return tuple(out)


def _items(d: Any, key: str, path: str, cls: Any) -> tuple[Any, ...]:
    raw = d.get(key, [])
    if not isinstance(raw, (list, tuple)):
        raise ContractError(join(path, key), "se esperaba una lista")
    out = tuple(cls.from_dict(item, at(join(path, key), i)) for i, item in enumerate(raw))
    seen: set[str] = set()
    for i, item in enumerate(out):
        if item.name in seen:
            raise ContractError(at(join(path, key), i), f"nombre repetido {item.name!r}")
        seen.add(item.name)
    return out


@dataclass(frozen=True, slots=True)
class ColumnSchema:
    name: str
    type_name: str
    nullable: bool = True
    default: str | None = None
    extra: str = ""

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> ColumnSchema:
        d = expect_mapping(data, path)
        check_keys(d, path, ["name", "type_name"], ["nullable", "default", "extra"])
        return cls(
            name=get_str(d, "name", path),
            type_name=get_str(d, "type_name", path),
            nullable=get_bool(d, "nullable", path, default=True),
            default=get_str(d, "default", path, allow_empty=True, multiline=True, default=None),
            extra=get_str(d, "extra", path, allow_empty=True, default=""),
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "type_name": self.type_name,
            "nullable": self.nullable,
            "extra": self.extra,
        }
        if self.default is not None:
            out["default"] = self.default
        return out


@dataclass(frozen=True, slots=True)
class IndexSchema:
    name: str
    columns: tuple[str, ...]
    unique: bool = False

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> IndexSchema:
        d = expect_mapping(data, path)
        check_keys(d, path, ["name", "columns"], ["unique"])
        return cls(
            name=get_str(d, "name", path),
            columns=_names(d, "columns", path, allow_empty=False),
            unique=get_bool(d, "unique", path, default=False),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "columns": list(self.columns), "unique": self.unique}


@dataclass(frozen=True, slots=True)
class ForeignKeySchema:
    name: str
    columns: tuple[str, ...]
    ref_table: str
    ref_columns: tuple[str, ...]
    on_delete: str | None = None
    on_update: str | None = None

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> ForeignKeySchema:
        d = expect_mapping(data, path)
        check_keys(
            d,
            path,
            ["name", "columns", "ref_table", "ref_columns"],
            ["on_delete", "on_update"],
        )
        columns = _names(d, "columns", path, allow_empty=False)
        ref_columns = _names(d, "ref_columns", path, allow_empty=False)
        if len(columns) != len(ref_columns):
            raise ContractError(
                join(path, "ref_columns"), "debe tener tantas columnas como columns"
            )
        return cls(
            name=get_str(d, "name", path),
            columns=columns,
            ref_table=get_str(d, "ref_table", path),
            ref_columns=ref_columns,
            on_delete=get_str(d, "on_delete", path, default=None),
            on_update=get_str(d, "on_update", path, default=None),
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "columns": list(self.columns),
            "ref_table": self.ref_table,
            "ref_columns": list(self.ref_columns),
        }
        for key in ("on_delete", "on_update"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        return out


@dataclass(frozen=True, slots=True)
class TableSchema:
    name: str
    columns: tuple[ColumnSchema, ...]
    primary_key: tuple[str, ...] = ()
    indexes: tuple[IndexSchema, ...] = ()
    foreign_keys: tuple[ForeignKeySchema, ...] = ()

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> TableSchema:
        d = expect_mapping(data, path)
        check_keys(d, path, ["name", "columns"], ["primary_key", "indexes", "foreign_keys"])
        columns = _items(d, "columns", path, ColumnSchema)
        primary_key = _names(d, "primary_key", path)
        known = {c.name for c in columns}
        for i, col in enumerate(primary_key):
            if col not in known:
                raise ContractError(at(join(path, "primary_key"), i), "columna inexistente")
        return cls(
            name=get_str(d, "name", path),
            columns=columns,
            primary_key=primary_key,
            indexes=_items(d, "indexes", path, IndexSchema),
            foreign_keys=_items(d, "foreign_keys", path, ForeignKeySchema),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "columns": [c.to_dict() for c in self.columns],
            "primary_key": list(self.primary_key),
            "indexes": [i.to_dict() for i in self.indexes],
            "foreign_keys": [f.to_dict() for f in self.foreign_keys],
        }


@dataclass(frozen=True, slots=True)
class SchemaSnapshot:
    engine: Engine
    database: str
    tables: tuple[TableSchema, ...] = ()

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> SchemaSnapshot:
        d = expect_mapping(data, path)
        check_keys(d, path, ["engine", "database"], ["tables"], versioned=True)
        return cls(
            engine=get_enum(d, "engine", path, Engine),
            database=get_str(d, "database", path),
            tables=_items(d, "tables", path, TableSchema),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "engine": self.engine.value,
            "database": self.database,
            "tables": [t.to_dict() for t in self.tables],
        }


class ChangeKind(StrEnum):
    TABLE_ONLY_LEFT = "table_only_left"
    TABLE_ONLY_RIGHT = "table_only_right"
    COLUMN_ONLY_LEFT = "column_only_left"
    COLUMN_ONLY_RIGHT = "column_only_right"
    COLUMN_CHANGED = "column_changed"
    PRIMARY_KEY_CHANGED = "primary_key_changed"
    INDEX_ONLY_LEFT = "index_only_left"
    INDEX_ONLY_RIGHT = "index_only_right"
    INDEX_CHANGED = "index_changed"
    FOREIGN_KEY_ONLY_LEFT = "foreign_key_only_left"
    FOREIGN_KEY_ONLY_RIGHT = "foreign_key_only_right"
    FOREIGN_KEY_CHANGED = "foreign_key_changed"


@dataclass(frozen=True, slots=True)
class SchemaChange:
    kind: ChangeKind
    table: str
    name: str | None = None
    left: str | None = None
    right: str | None = None

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> SchemaChange:
        d = expect_mapping(data, path)
        check_keys(d, path, ["kind", "table"], ["name", "left", "right"])
        return cls(
            kind=get_enum(d, "kind", path, ChangeKind),
            table=get_str(d, "table", path),
            name=get_str(d, "name", path, default=None),
            left=get_str(d, "left", path, allow_empty=True, multiline=True, default=None),
            right=get_str(d, "right", path, allow_empty=True, multiline=True, default=None),
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind.value, "table": self.table}
        for key in ("name", "left", "right"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        return out


@dataclass(frozen=True, slots=True)
class SchemaDiff:
    left: str
    right: str
    engine: Engine
    changes: tuple[SchemaChange, ...] = ()

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> SchemaDiff:
        d = expect_mapping(data, path)
        check_keys(d, path, ["left", "right", "engine"], ["changes"], versioned=True)
        raw = d.get("changes", [])
        if not isinstance(raw, (list, tuple)):
            raise ContractError(join(path, "changes"), "se esperaba una lista")
        return cls(
            left=get_str(d, "left", path),
            right=get_str(d, "right", path),
            engine=get_enum(d, "engine", path, Engine),
            changes=tuple(
                SchemaChange.from_dict(c, at(join(path, "changes"), i)) for i, c in enumerate(raw)
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "left": self.left,
            "right": self.right,
            "engine": self.engine.value,
            "changes": [c.to_dict() for c in self.changes],
        }

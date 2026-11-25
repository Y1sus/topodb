# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contrato QueryResult: columnas y una página de filas con cursor del servidor.
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tdb_contracts._validate import (
    at,
    check_keys,
    expect_mapping,
    get_bool,
    get_str,
    join,
)
from tdb_contracts.errors import ContractError
from tdb_contracts.version import SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    type_name: str

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> Column:
        d = expect_mapping(data, path)
        check_keys(d, path, ["name", "type_name"])
        return cls(
            name=get_str(d, "name", path, allow_empty=True),
            type_name=get_str(d, "type_name", path, allow_empty=True),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "type_name": self.type_name}


@dataclass(frozen=True, slots=True)
class QueryResult:
    columns: tuple[Column, ...]
    rows: tuple[tuple[Any, ...], ...] = ()
    cursor: str | None = None
    has_more: bool = False

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> QueryResult:
        d = expect_mapping(data, path)
        check_keys(d, path, ["columns"], ["rows", "cursor", "has_more"], versioned=True)
        raw_cols = d["columns"]
        if not isinstance(raw_cols, (list, tuple)):
            raise ContractError(join(path, "columns"), "se esperaba una lista")
        columns = tuple(
            Column.from_dict(c, at(join(path, "columns"), i)) for i, c in enumerate(raw_cols)
        )
        raw_rows = d.get("rows", [])
        if not isinstance(raw_rows, (list, tuple)):
            raise ContractError(join(path, "rows"), "se esperaba una lista")
        rows = []
        for i, row in enumerate(raw_rows):
            where = at(join(path, "rows"), i)
            if not isinstance(row, (list, tuple)):
                raise ContractError(where, "cada fila debe ser una lista")
            if len(row) != len(columns):
                raise ContractError(where, f"se esperaban {len(columns)} valores")
            rows.append(tuple(row))
        cursor = get_str(d, "cursor", path, default=None)
        has_more = get_bool(d, "has_more", path, default=False)
        if has_more and cursor is None:
            raise ContractError(join(path, "cursor"), "requerido cuando has_more es verdadero")
        return cls(columns=columns, rows=tuple(rows), cursor=cursor, has_more=has_more)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "columns": [c.to_dict() for c in self.columns],
            "rows": [list(r) for r in self.rows],
            "has_more": self.has_more,
        }
        if self.cursor is not None:
            out["cursor"] = self.cursor
        return out

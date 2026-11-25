# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contrato Statement: sentencia SQL con su tipo, rango en el script, tablas y riesgos.
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from tdb_contracts._validate import (
    at,
    check_keys,
    expect_mapping,
    get_enum,
    get_int,
    get_str,
    join,
)
from tdb_contracts.errors import ContractError
from tdb_contracts.risk import Risk
from tdb_contracts.version import SCHEMA_VERSION

MAX_OFFSET = 2**31


class StatementKind(StrEnum):
    SELECT = "select"
    INSERT = "insert"
    UPDATE = "update"
    DELETE = "delete"
    DDL = "ddl"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Statement:
    text: str
    kind: StatementKind = StatementKind.OTHER
    start: int = 0
    end: int | None = None
    tables: tuple[str, ...] = ()
    risks: tuple[Risk, ...] = ()

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> Statement:
        d = expect_mapping(data, path)
        check_keys(d, path, ["text"], ["kind", "start", "end", "tables", "risks"], versioned=True)
        text = get_str(d, "text", path, multiline=True)
        if not text.strip():
            raise ContractError(join(path, "text"), "no puede estar vacío")
        kind = get_enum(d, "kind", path, StatementKind) if "kind" in d else StatementKind.OTHER
        start = get_int(d, "start", path, 0, MAX_OFFSET, default=0)
        end = get_int(d, "end", path, 0, MAX_OFFSET, default=None)
        if end is not None and end < start:
            raise ContractError(join(path, "end"), "no puede ser menor que start")
        return cls(
            text=text,
            kind=kind,
            start=start,
            end=end,
            tables=_str_list(d, "tables", path),
            risks=_risk_list(d, path),
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "text": self.text,
            "kind": self.kind.value,
            "start": self.start,
            "tables": list(self.tables),
            "risks": [r.value for r in self.risks],
        }
        if self.end is not None:
            out["end"] = self.end
        return out


def _list(d: Any, key: str, path: str) -> list[Any]:
    value = d.get(key, [])
    if not isinstance(value, (list, tuple)):
        raise ContractError(join(path, key), "se esperaba una lista")
    return list(value)


def _str_list(d: Any, key: str, path: str) -> tuple[str, ...]:
    items = _list(d, key, path)
    for i, item in enumerate(items):
        if not isinstance(item, str) or not item or "\x00" in item:
            raise ContractError(at(join(path, key), i), "se esperaba texto no vacío")
    return tuple(items)


def _risk_list(d: Any, path: str) -> tuple[Risk, ...]:
    items = _list(d, "risks", path)
    out: list[Risk] = []
    for i, item in enumerate(items):
        where = at(join(path, "risks"), i)
        try:
            risk = Risk(item)
        except ValueError:
            options = ", ".join(r.value for r in Risk)
            raise ContractError(where, f"riesgo inválido, opciones: {options}") from None
        if risk in out:
            raise ContractError(where, "riesgo repetido")
        out.append(risk)
    return tuple(out)

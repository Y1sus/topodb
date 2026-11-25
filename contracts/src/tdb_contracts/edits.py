# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contrato de edición de filas del grid: RowChange y ChangeSet con valores acotados.
from __future__ import annotations

import base64
import binascii
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from tdb_contracts._validate import at, check_keys, expect_mapping, get_enum, get_str, join
from tdb_contracts.errors import ContractError

MAX_CHANGES = 5000
MAX_NAME_LEN = 128
MAX_VALUE_BYTES = 1 << 20
MAX_COLUMNS = 1024
INT_MIN, INT_MAX = -(1 << 63), (1 << 64) - 1
BYTES_TAG = "$b64"
NAME_RE = re.compile(r"^[^\x00-\x1f\x7f]+$")

type Value = None | bool | int | float | str | bytes


class EditKind(StrEnum):
    UPDATE = "update"
    INSERT = "insert"
    DELETE = "delete"


def _fail(path: str, message: str) -> ContractError:
    return ContractError(path, message)


def _check_name(name: Any, path: str) -> None:
    if not isinstance(name, str) or not name:
        raise _fail(path, "se esperaba un nombre no vacío")
    if len(name) > MAX_NAME_LEN:
        raise _fail(path, f"nombre demasiado largo (máximo {MAX_NAME_LEN})")
    if not NAME_RE.fullmatch(name):
        raise _fail(path, "caracteres de control no permitidos")


def _check_value(value: Any, path: str) -> None:
    kind = type(value)
    if value is None or kind is bool:
        return
    if kind is int:
        if not INT_MIN <= value <= INT_MAX:
            raise _fail(path, "entero fuera de rango de 64 bits")
    elif kind is float:
        if not math.isfinite(value):
            raise _fail(path, "NaN e infinito no permitidos")
    elif kind is str:
        try:
            size = len(value.encode("utf-8"))
        except UnicodeEncodeError:
            raise _fail(path, "texto no codificable en UTF-8") from None
        if size > MAX_VALUE_BYTES:
            raise _fail(path, f"texto de más de {MAX_VALUE_BYTES} bytes")
    elif kind is bytes:
        if len(value) > MAX_VALUE_BYTES:
            raise _fail(path, f"binario de más de {MAX_VALUE_BYTES} bytes")
    else:
        raise _fail(path, f"tipo no soportado ({kind.__name__})")


def _check_mapping(data: Any, path: str, *, values: bool) -> dict[str, Any]:
    if not isinstance(data, Mapping):
        raise _fail(path, "se esperaba una tabla")
    if len(data) > MAX_COLUMNS:
        raise _fail(path, f"demasiadas columnas (máximo {MAX_COLUMNS})")
    out: dict[str, Any] = {}
    for name, value in data.items():
        where = join(path, name) if isinstance(name, str) else path
        _check_name(name, where)
        if values:
            _check_value(value, where)
        out[name] = value
    return out


def _encode(value: Value) -> Any:
    return {BYTES_TAG: base64.b64encode(value).decode("ascii")} if type(value) is bytes else value


def _decode(raw: Any, path: str) -> Value:
    if isinstance(raw, Mapping):
        if set(raw) != {BYTES_TAG} or not isinstance(raw[BYTES_TAG], str):
            raise _fail(path, f"tabla de valor inválida, solo {{{BYTES_TAG!r}: base64}}")
        text = raw[BYTES_TAG]
        if len(text) > MAX_VALUE_BYTES * 4 // 3 + 8:
            raise _fail(path, f"binario de más de {MAX_VALUE_BYTES} bytes")
        try:
            return base64.b64decode(text.encode("ascii"), validate=True)
        except (binascii.Error, UnicodeEncodeError):
            raise _fail(path, "base64 inválido") from None
    return raw


def _reroot(path: str, exc: ContractError) -> ContractError:
    return ContractError(join(path, exc.path) if exc.path else path, exc.message)


def _hashable(mapping: Mapping[str, Any]) -> tuple[tuple[str, Any], ...]:
    return tuple(sorted(mapping.items()))


@dataclass(frozen=True, slots=True)
class RowChange:
    """Un cambio de fila. `key` identifica la fila (clave primaria o única) y `values` lo nuevo.

    Los mapeos se copian al construir; tratarlos como inmutables.
    """

    kind: EditKind
    key: Mapping[str, Value]
    values: Mapping[str, Value]

    def __post_init__(self) -> None:
        if not isinstance(self.kind, EditKind):
            raise _fail("kind", "se esperaba EditKind")
        key = _check_mapping(self.key, "key", values=True)
        values = _check_mapping(self.values, "values", values=True)
        if self.kind is EditKind.INSERT:
            if key:
                raise _fail("key", "no permitido con kind=insert")
            if not values:
                raise _fail("values", "requerido con kind=insert")
        else:
            if not key:
                raise _fail("key", f"requerido con kind={self.kind.value}")
            for name, value in key.items():
                if value is None:
                    raise _fail(join("key", name), "la clave no admite NULL")
            if self.kind is EditKind.UPDATE and not values:
                raise _fail("values", "requerido con kind=update")
            if self.kind is EditKind.DELETE and values:
                raise _fail("values", "no permitido con kind=delete")
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "values", values)

    def __hash__(self) -> int:
        return hash((self.kind, _hashable(self.key), _hashable(self.values)))

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> RowChange:
        d = expect_mapping(data, path)
        check_keys(d, path, ["kind"], ["key", "values"])
        parts = {}
        for field in ("key", "values"):
            raw = d.get(field, {})
            where = join(path, field)
            if not isinstance(raw, Mapping):
                raise _fail(where, "se esperaba una tabla")
            parts[field] = {
                name: _decode(value, join(where, name) if isinstance(name, str) else where)
                for name, value in raw.items()
            }
        kind = get_enum(d, "kind", path, EditKind)
        try:
            return cls(kind=kind, **parts)
        except ContractError as exc:
            raise _reroot(path, exc) from None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "key": {k: _encode(v) for k, v in self.key.items()},
            "values": {k: _encode(v) for k, v in self.values.items()},
        }


@dataclass(frozen=True, slots=True)
class ChangeSet:
    """Cambios a aplicar en una tabla (y base opcional) dentro de una sola transacción."""

    table: str
    database: str | None
    changes: tuple[RowChange, ...]

    def __post_init__(self) -> None:
        _check_name(self.table, "table")
        if self.database is not None:
            _check_name(self.database, "database")
        if isinstance(self.changes, (str, bytes, Mapping)) or not isinstance(
            self.changes, Iterable
        ):
            raise _fail("changes", "se esperaba una lista")
        changes = tuple(self.changes)
        if not changes:
            raise _fail("changes", "al menos un cambio")
        if len(changes) > MAX_CHANGES:
            raise _fail("changes", f"demasiados cambios (máximo {MAX_CHANGES})")
        for i, change in enumerate(changes):
            if not isinstance(change, RowChange):
                raise _fail(at("changes", i), "se esperaba RowChange")
        object.__setattr__(self, "changes", changes)

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> ChangeSet:
        d = expect_mapping(data, path)
        check_keys(d, path, ["table", "changes"], ["database"])
        raw = d["changes"]
        if not isinstance(raw, (list, tuple)):
            raise _fail(join(path, "changes"), "se esperaba una lista")
        if len(raw) > MAX_CHANGES:
            raise _fail(join(path, "changes"), f"demasiados cambios (máximo {MAX_CHANGES})")
        changes = tuple(
            RowChange.from_dict(item, at(join(path, "changes"), i)) for i, item in enumerate(raw)
        )
        table = get_str(d, "table", path, allow_empty=True)
        database = get_str(d, "database", path, allow_empty=True, default=None)
        try:
            return cls(table=table, database=database, changes=changes)
        except ContractError as exc:
            raise _reroot(path, exc) from None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"table": self.table}
        if self.database is not None:
            out["database"] = self.database
        out["changes"] = [c.to_dict() for c in self.changes]
        return out

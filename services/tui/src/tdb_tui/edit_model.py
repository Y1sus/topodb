# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modelo puro de la edición de celdas: buffer de cambios, tipos y armado del ChangeSet.
"""Sin Textual. El buffer vive en la pestaña de datos y se descarta al recargar la página.

Los índices de fila son los de la página cargada; las filas nuevas siguen a las cargadas.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from tdb_contracts import ChangeSet, EditKind, RowChange, ServerText, TableSchema, Value
from tdb_contracts.edits import INT_MAX, INT_MIN

from tdb_tui.model import cell_text

MSG_NO_PK = "Sin clave primaria: solo lectura"
MSG_VIEW = "Vista: solo lectura"
MSG_READ_ONLY = "Ambiente de solo lectura"
MSG_NO_SCHEMA = "Sin estructura de la tabla: solo lectura"
MSG_KEY_HIDDEN = "La clave no está en las columnas mostradas: solo lectura"

_BOOL_TRUE = frozenset({"true", "t", "1", "si", "sí", "yes", "y", "verdadero"})
_BOOL_FALSE = frozenset({"false", "f", "0", "no", "n", "falso"})
_INT = re.compile(r"^(tiny|small|medium|big)?int(eger)?\b|^(small|big)?serial\b|^int[248]\b", re.I)
_FLOAT = re.compile(r"^(float[48]?|double|real)\b", re.I)
_DECIMAL = re.compile(r"^(numeric|decimal|number|money)\b", re.I)
_BOOL = re.compile(r"^bool(ean)?\b", re.I)
# `ServerText` (json y arreglos de PostgreSQL) es un `str`, pero se trata como un anidado
READ_ONLY_VALUES = (dict, list, tuple, bytes, bytearray, memoryview, ServerText)


def edit_block(
    schema: TableSchema | None,
    shown: tuple[str, ...],
    *,
    is_view: bool,
    read_only: bool,
) -> tuple[tuple[str, ...], str]:
    """(columnas de la clave, motivo de solo lectura). Con motivo vacío la tabla se puede editar.

    La clave es la primaria o, si falta, la primera única cuyas columnas son todas NOT NULL;
    debe estar completa entre las columnas mostradas.
    """
    if read_only:
        return (), MSG_READ_ONLY
    if is_view:
        return (), MSG_VIEW
    if schema is None:
        return (), MSG_NO_SCHEMA
    nullable = {c.name: c.nullable for c in schema.columns}
    key = schema.primary_key
    if not key:
        key = next(
            (
                ix.columns
                for ix in schema.indexes
                if ix.unique and ix.columns and not any(nullable.get(c, True) for c in ix.columns)
            ),
            (),
        )
    if not key:
        return (), MSG_NO_PK
    if any(c not in shown for c in key):
        return (), MSG_KEY_HIDDEN
    return tuple(key), ""


MONGO_FIXED = frozenset(
    {"object", "array", "date", "decimal", "objectId", "binData", "uuid", "regex", "timestamp"}
)
_MONGO_SCALARS = {"int": "int", "long": "int", "double": "float", "bool": "bool"}


def mongo_block(name: str, *types: str, new: bool = False) -> str:
    """Motivo por el que un campo de MongoDB no se edita ("" si se puede).

    Los anidados llegan a la cuadrícula como texto JSON y las fechas, decimales y ObjectId como
    cadenas: escribir texto cambiaría su tipo BSON, así que solo se editan los escalares simples.
    """
    if name.startswith("$") or "." in name:
        return "Campo no editable en MongoDB (empieza con $ o contiene punto)"
    if name == "_id" and not new:
        return "_id es inmutable en MongoDB"
    for type_name in types:
        for token in type_name.split("|"):
            if token.strip() in MONGO_FIXED:
                return f"Campo {token.strip()}: solo lectura en MongoDB"
    return ""


def mongo_kind(type_name: str, original: Any = None) -> str:
    """Tipo de conversión en MongoDB: manda el valor original y, si es NULL, el tipo único."""
    if isinstance(original, bool):
        return "bool"
    if isinstance(original, int):
        return "int"
    if isinstance(original, float):
        return "float"
    if original is not None:
        return "text"
    tokens = {t.strip() for t in type_name.split("|") if t.strip() and t.strip() != "null"}
    only = next(iter(tokens)) if len(tokens) == 1 else ""
    return _MONGO_SCALARS.get(only, "text")


def kind_of(type_name: str, original: Any = None, *, mongo: bool = False) -> str:
    """`bool`, `int`, `float`, `decimal` o `text`; sin tipo conocido decide el valor original."""
    if mongo:
        return mongo_kind(type_name, original)
    name = type_name.strip()
    if name.endswith("]"):  # arreglo: el texto lo valida el servidor
        return "text"
    if _BOOL.match(name):
        return "bool"
    if _INT.match(name):
        return "int"
    if _FLOAT.match(name):
        return "float"
    if _DECIMAL.match(name):
        return "decimal"
    if name and not re.match(r"^(mixed|any|unknown|object)\b", name, re.I):
        return "text"
    if isinstance(original, bool):
        return "bool"
    if isinstance(original, int):
        return "int"
    if isinstance(original, float):
        return "float"
    return "text"


def coerce(text: str, kind: str) -> Value:
    """Convierte el texto escrito al tipo de la columna; `ValueError` con el motivo si no cabe."""
    if kind == "text":
        return text
    raw = text.strip()
    if kind == "bool":
        low = raw.lower()
        if low in _BOOL_TRUE:
            return True
        if low in _BOOL_FALSE:
            return False
        raise ValueError("no es un booleano (true/false, 1/0, sí/no)")
    if kind == "int":
        try:
            number = int(raw)
        except ValueError:
            raise ValueError("no es un entero") from None
        if not INT_MIN <= number <= INT_MAX:
            raise ValueError("entero fuera de rango de 64 bits")
        return number
    if kind == "float":
        try:
            real = float(raw)
        except ValueError:
            raise ValueError("no es un número") from None
        if not math.isfinite(real):
            raise ValueError("NaN e infinito no permitidos")
        return real
    try:
        dec = Decimal(raw)
    except InvalidOperation:
        raise ValueError("no es un número decimal") from None
    if not dec.is_finite():
        raise ValueError("NaN e infinito no permitidos")
    return raw


def to_value(value: Any) -> Value:
    """Valor del contrato: lo que ya lo es pasa igual; el resto viaja como texto."""
    if value is None or type(value) in (bool, int, float, str, bytes):
        return value  # type: ignore[no-any-return]
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    return str(value)


def editable_value(value: Any) -> bool:
    return not isinstance(value, READ_ONLY_VALUES)


def same_value(new: Value, original: Any) -> bool:
    """El valor escrito equivale al original (texto idéntico al que se mostraba cuenta)."""
    if new is None or original is None:
        return new is None and original is None
    if type(new) is type(original) and new == original:
        return True
    return isinstance(new, str) and new == cell_text(original)


@dataclass
class EditBuffer:
    """Cambios locales pendientes de una pestaña de datos."""

    updates: dict[int, dict[str, Value]] = field(default_factory=dict)
    inserts: list[dict[str, Value]] = field(default_factory=list)
    deletes: set[int] = field(default_factory=set)

    @property
    def count(self) -> int:
        return len(self.updates) + len(self.inserts) + len(self.deletes)

    @property
    def empty(self) -> bool:
        return self.count == 0

    def clear(self) -> None:
        self.updates.clear()
        self.inserts.clear()
        self.deletes.clear()

    def set_cell(self, row: int, n_rows: int, col: str, value: Value, original: Any) -> bool:
        """Guarda el valor de una celda; `False` si no cambió nada (o la fila está borrada)."""
        if row >= n_rows:
            self.inserts[row - n_rows][col] = value
            return True
        if row in self.deletes:
            return False
        if same_value(value, original):
            return self.revert_cell(row, n_rows, col)
        self.updates.setdefault(row, {})[col] = value
        return True

    def revert_cell(self, row: int, n_rows: int, col: str) -> bool:
        if row >= n_rows:
            return self.inserts[row - n_rows].pop(col, _MISSING) is not _MISSING
        cols = self.updates.get(row)
        if not cols or col not in cols:
            return False
        del cols[col]
        if not cols:
            del self.updates[row]
        return True

    def add_insert(self) -> int:
        self.inserts.append({})
        return len(self.inserts) - 1

    def mark_delete(self, row: int, n_rows: int) -> bool:
        """Marca la fila para borrar; una fila nueva simplemente se descarta."""
        if row >= n_rows:
            del self.inserts[row - n_rows]
            return True
        self.updates.pop(row, None)
        self.deletes.add(row)
        return True

    def revert_row(self, row: int, n_rows: int) -> bool:
        if row >= n_rows:
            return False
        had = row in self.deletes or row in self.updates
        self.deletes.discard(row)
        self.updates.pop(row, None)
        return had


_MISSING = object()


def build_change_set(
    table: str,
    database: str | None,
    key_cols: tuple[str, ...],
    columns: tuple[str, ...],
    rows: list[tuple[Any, ...]],
    buf: EditBuffer,
) -> ChangeSet:
    """Arma el `ChangeSet`: la clave de cada fila es la ORIGINAL, nunca la editada.

    `ValueError` con un mensaje claro si falta algo; `ContractError` ya viene del contrato.
    """
    index = {name: i for i, name in enumerate(columns)}

    def key_of(row: int) -> dict[str, Value]:
        return {c: to_value(rows[row][index[c]]) for c in key_cols}

    changes: list[RowChange] = []
    for row in sorted(buf.updates):
        changes.append(RowChange(EditKind.UPDATE, key_of(row), dict(buf.updates[row])))
    for row in sorted(buf.deletes):
        changes.append(RowChange(EditKind.DELETE, key_of(row), {}))
    for n, values in enumerate(buf.inserts, 1):
        if not values:
            raise ValueError(f"la fila nueva {n} no tiene valores: edítala o quítala")
        changes.append(RowChange(EditKind.INSERT, {}, dict(values)))
    return ChangeSet(table, database, tuple(changes))

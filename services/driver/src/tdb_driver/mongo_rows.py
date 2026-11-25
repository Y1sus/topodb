# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Documentos BSON a columnas y filas estables: nested como JSON texto, tipos BSON a str/ISO.
from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Any

from bson import (
    Binary,
    Code,
    DBRef,
    Decimal128,
    Int64,
    MaxKey,
    MinKey,
    ObjectId,
    Timestamp,
)
from bson.datetime_ms import DatetimeMS
from bson.regex import Regex
from tdb_contracts import Column

from tdb_driver.values import to_stable

INT32_MAX = 2**31 - 1
INT32_MIN = -(2**31)


def _flag_letters(flags: Any) -> str:
    if isinstance(flags, str):
        return flags
    table = ((re.IGNORECASE, "i"), (re.MULTILINE, "m"), (re.DOTALL, "s"), (re.VERBOSE, "x"))
    return "".join(letter for bit, letter in table if int(flags) & bit)


def stable(value: Any) -> Any:
    """Valor BSON a un valor JSON-serializable (sin perder el tipo de los escalares)."""
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, Int64):
        return int(value)
    if isinstance(value, Decimal128):
        return str(value)
    if isinstance(value, Regex):
        return f"/{value.pattern}/{_flag_letters(value.flags)}"
    if isinstance(value, Timestamp):
        return f"Timestamp({value.time}, {value.inc})"
    if isinstance(value, MinKey):
        return "MinKey"
    if isinstance(value, MaxKey):
        return "MaxKey"
    if isinstance(value, Code):
        return str(value)
    if isinstance(value, DBRef):
        return {"$ref": value.collection, "$id": stable(value.id)}
    if isinstance(value, DatetimeMS):
        return str(int(value))
    if isinstance(value, Binary):
        return "0x" + bytes(value).hex()
    if isinstance(value, dict):
        return {str(k): stable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [stable(v) for v in value]
    return to_stable(value)


def cell(value: Any) -> Any:
    """Valor de una celda: escalares tal cual, documentos y listas como JSON texto."""
    if value is None:
        return None
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(stable(value), ensure_ascii=False, separators=(", ", ": "))
    return stable(value)


def type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, Int64):
        return "long"
    if isinstance(value, int):
        return "int" if INT32_MIN <= value <= INT32_MAX else "long"
    if isinstance(value, float):
        return "double"
    if isinstance(value, str):
        return "string"
    if isinstance(value, ObjectId):
        return "objectId"
    if isinstance(value, (datetime, DatetimeMS)):
        return "date"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, (Decimal128, Decimal)):
        return "decimal"
    if isinstance(value, (Binary, bytes, bytearray)):
        return "binData"
    if isinstance(value, uuid.UUID):
        return "uuid"
    if isinstance(value, (Regex, re.Pattern)):
        return "regex"
    if isinstance(value, Timestamp):
        return "timestamp"
    return type(value).__name__.lower()


def infer(docs: Iterable[dict[str, Any]]) -> tuple[list[str], dict[str, list[str]], dict[str, int]]:
    """Claves de primer nivel (`_id` primero), sus tipos y cuántas veces no son nulas."""
    names: list[str] = []
    types: dict[str, list[str]] = {}
    present: dict[str, int] = {}
    total = 0
    for doc in docs:
        total += 1
        for key, val in doc.items():
            if key not in types:
                names.append(key)
                types[key] = []
            t = type_name(val)
            if t not in types[key]:
                types[key].append(t)
            if val is not None:
                present[key] = present.get(key, 0) + 1
    if "_id" in types:
        names.remove("_id")
        names.insert(0, "_id")
    present["__total__"] = total
    return names, types, present


def joined_type(types: list[str]) -> str:
    non_null = [t for t in types if t != "null"]
    if not non_null:
        return "null"
    return "|".join(non_null)


def columns_for(
    docs: list[dict[str, Any]], default: tuple[str, ...] = ("_id",)
) -> tuple[Column, ...]:
    names, types, _ = infer(docs)
    if not names:
        return tuple(Column(n, "") for n in default)
    return tuple(Column(n, joined_type(types[n])) for n in names)


def doc_row(doc: dict[str, Any], names: Iterable[str]) -> tuple[Any, ...]:
    return tuple(cell(doc.get(n)) for n in names)

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Conversión de valores del driver a celdas CSV y a valores JSON; nunca lanza por un tipo raro.
from __future__ import annotations

import base64
import json
import math
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from tdb_contracts import JsonText, ServerText

MAX_DEPTH = 32
BYTES_PREFIX = "base64:"
_BYTES = (bytes, bytearray, memoryview)
_JSON_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*+)(?:\.[0-9]++)?(?:[eE][+-]?[0-9]++)?")
_dumps = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode
# Tramos sin espacio en blanco, cadenas incluidas. Posesivo y con cierre opcional: siempre lineal.
_JSON_RUNS = re.compile(r'(?:[^" \t\n\r]++|"[^"\\]*+(?:\\.[^"\\]*+)*+"?)++', re.DOTALL)


class RawJson:
    """Fragmento JSON ya escrito. No es serializable: la fila se arma con `dumps_object`."""

    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        self.text = text


def compact_json(text: str) -> str:
    """JSON válido sin el espacio en blanco fuera de las cadenas; no relee ningún valor."""
    return "".join(_JSON_RUNS.findall(text))


def _int(v: int) -> int | str:
    try:
        str(v)
    except ValueError:
        return hex(v)
    return v


def _timedelta_text(v: timedelta) -> str:
    micros = (v.days * 86400 + v.seconds) * 1_000_000 + v.microseconds
    sign = "-" if micros < 0 else ""
    seconds, frac = divmod(abs(micros), 1_000_000)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    text = f"{sign}{hours}:{minutes:02d}:{secs:02d}"
    return f"{text}.{frac:06d}" if frac else text


def _fallback(v: Any) -> str:
    try:
        return str(v)
    except Exception:
        try:
            return repr(v)
        except Exception:
            return f"<{type(v).__name__}>"


def to_jsonable(v: Any, depth: int = 0) -> Any:
    """Valor listo para `dumps`, salvo un `JsonText` en la raíz, que sale como `RawJson`."""
    t = type(v)
    if v is None or t is bool or t is str:
        return v
    if t is int:
        return _int(v)
    if t is float:
        return v if math.isfinite(v) else None
    if depth > MAX_DEPTH:
        return _fallback(v)
    try:
        return _convert(v, depth)
    except Exception:
        return _fallback(v)


def _convert(v: Any, depth: int) -> Any:
    if isinstance(v, Enum):
        return to_jsonable(v.value, depth + 1)
    if isinstance(v, bool):
        return bool(v)
    if isinstance(v, int):
        return _int(int(v))
    if isinstance(v, float):
        return to_jsonable(float(v))
    if isinstance(v, str):
        if not isinstance(v, ServerText):
            return str.__str__(v)
        if depth == 0 and isinstance(v, JsonText):
            return RawJson(compact_json(v))
        return to_jsonable(v.nested(), depth)
    if isinstance(v, _BYTES):
        return BYTES_PREFIX + base64.b64encode(bytes(v)).decode("ascii")
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    if isinstance(v, timedelta):
        return _timedelta_text(v)
    if isinstance(v, UUID):
        return str(v)
    if isinstance(v, dict):
        return {_fallback(k): to_jsonable(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [to_jsonable(x, depth + 1) for x in v]
    if isinstance(v, (set, frozenset)):
        return sorted((to_jsonable(x, depth + 1) for x in v), key=repr)
    return _fallback(v)


def csv_cell(v: Any, guard: bool = False) -> str:
    t = type(v)
    if t is str:
        return "'" + v if guard and v and v[0] in "=+-@\t\r" else v
    if v is None:
        return ""
    if t is int:
        j = _int(v)
        return j if isinstance(j, str) else str(j)
    if t is bool:
        return "true" if v else "false"
    if t is float:
        return repr(v)
    if isinstance(v, _BYTES):
        return "0x" + bytes(v).hex()
    if isinstance(v, ServerText):
        text = str.__str__(v)
        number = isinstance(v, JsonText) and _JSON_NUMBER.fullmatch(text)
        return text if number else csv_cell(text, guard)
    j = to_jsonable(v)
    if isinstance(v, str):
        return csv_cell(j, guard)
    if isinstance(j, (list, dict)):
        try:
            return _dumps(j)
        except Exception:
            return _fallback(v)
    if isinstance(j, float | int | bool) or j is None:
        return csv_cell(j)
    return j


def unique_names(names: list[str]) -> list[str]:
    used: set[str] = set()
    out: list[str] = []
    for name in names:
        candidate, n = name, 2
        while candidate in used:
            candidate = f"{name}_{n}"
            n += 1
        used.add(candidate)
        out.append(candidate)
    return out


def dumps(obj: Any) -> str:
    return _dumps(obj)


def dumps_object(obj: dict[str, Any]) -> str:
    """Como `dumps` para una fila que trae fragmentos `RawJson`."""
    cells = (
        f"{_dumps(k)}:{v.text if isinstance(v, RawJson) else _dumps(v)}" for k, v in obj.items()
    )
    return "{" + ",".join(cells) + "}"

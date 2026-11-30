# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Conversión de valores del motor a tipos estables y serializables (JSON).
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from tdb_contracts import ServerText


def _timedelta_text(value: timedelta) -> str:
    micros = (value.days * 86400 + value.seconds) * 1_000_000 + value.microseconds
    sign = "-" if micros < 0 else ""
    micros = abs(micros)
    seconds, frac = divmod(micros, 1_000_000)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    text = f"{sign}{hours}:{minutes:02d}:{secs:02d}"
    return f"{text}.{frac:06d}" if frac else text


def to_stable(value: Any) -> Any:
    if value is None or type(value) in (bool, int, float, str) or isinstance(value, ServerText):
        return value
    if isinstance(value, Enum):
        return to_stable(value.value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "0x" + bytes(value).hex()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return _timedelta_text(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, bool):
        return bool(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return str(value)
    if isinstance(value, dict):
        return {str(k): to_stable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_stable(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((to_stable(v) for v in value), key=repr)
    return str(value)


def row_to_stable(row: Any) -> tuple[Any, ...]:
    return tuple(to_stable(v) for v in row)

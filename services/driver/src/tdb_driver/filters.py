# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Condición «columna entre estos valores» (SQL o filtro mongosh) que sí se ejecuta en el servidor.
# ruff: noqa: S608
from __future__ import annotations

import functools
import json
import math
import re
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from bson import Binary, Decimal128, ObjectId
from tdb_contracts import ArrayText, Engine, JsonText

from tdb_driver.edits import (
    _OBJECT_ID,
    BSON_INT_MAX,
    BSON_INT_MIN,
    _check_mongo_name,
    _mongo_literal,
)
from tdb_driver.errors import StatementRejected
from tdb_driver.identifiers import check_table_name, mongo_string, quote_mysql, quote_pg
from tdb_driver.mongo_script import _Parser
from tdb_driver.values import to_stable

MAX_FILTER_VALUES = 1000
MAX_NUMBER_BITS = 4096
MAX_DECIMAL_EXPONENT = 1000
_BINARY_TEXT = re.compile(r"0x(?:[0-9a-f]{2})*")
_ISO_UTC = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{3}000)?\+00:00", re.ASCII)
_UUID_TEXT = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_DECIMAL_TEXT = re.compile(r"-?\d+(?:\.\d+)?(?:E[+-]\d+)?", re.ASCII)
_BSON_TEXT = re.compile(r"MinKey|MaxKey|Timestamp\(\d+, \d+\)", re.ASCII)
_NO_ARRAY = "un arreglo no se puede comparar"
_PG_ESCAPES = {"\\": "\\\\", "'": "''", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


class _Unfit(Exception):
    """Motivo por el que un valor no se puede comparar fielmente (nunca cita el valor)."""


def _pg_char(c: str) -> str:
    if c in _PG_ESCAPES:
        return _PG_ESCAPES[c]
    if c.isprintable():
        return c
    code = ord(c)
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def _sql_string(engine: Engine, text: str) -> str:
    """Literal que se lee igual con cualquier `sql_mode` o `standard_conforming_strings`."""
    if "\\" not in text and text.isprintable():
        return "'" + text.replace("'", "''") + "'"
    if engine is Engine.POSTGRESQL:
        if "\x00" in text:
            raise _Unfit("PostgreSQL no admite el carácter NUL en un texto")
        return "E'" + "".join(map(_pg_char, text)) + "'"
    return f"_utf8mb4 X'{text.encode('utf-8').hex()}'"


def _is_json_container(text: str) -> bool:
    if not text.lstrip().startswith(("{", "[")):
        return False
    try:
        return isinstance(json.loads(text), (dict, list))
    except RecursionError:
        return True
    except ValueError:
        return False


def _check_text(text: str) -> str:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise _Unfit("el texto no es Unicode válido") from None
    if _BINARY_TEXT.fullmatch(text):
        raise _Unfit("un texto 0x… es como la cuadrícula muestra un binario: no se distingue")
    return text


def _check_number(value: Any) -> None:
    if isinstance(value, int) and value.bit_length() > MAX_NUMBER_BITS:
        raise _Unfit("entero demasiado grande")
    if isinstance(value, float) and not math.isfinite(value):
        raise _Unfit("NaN o infinito no se pueden comparar")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise _Unfit("NaN o infinito no se pueden comparar")
        exponent = value.as_tuple().exponent
        if max(abs(int(exponent)), abs(value.adjusted())) > MAX_DECIMAL_EXPONENT:
            raise _Unfit("decimal con un exponente demasiado grande")


def _sql_value(engine: Engine, value: Any) -> str:
    postgres = engine is Engine.POSTGRESQL
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float, Decimal)):
        _check_number(value)
        if isinstance(value, int):
            return int.__repr__(value)
        if isinstance(value, float):
            text = float.__repr__(value)
        else:
            text = Decimal.__format__(value, "f")
        # PostgreSQL: entre comillas toma el tipo de la columna (un real no iguala a un numeric).
        return f"'{text}'" if postgres else text
    if isinstance(value, ArrayText):
        raise _Unfit(_NO_ARRAY)
    if isinstance(value, JsonText):
        raise _Unfit("un documento JSON solo se compara en una columna json o jsonb")
    if isinstance(value, str):
        text = _check_text(str.__str__(value))
        if engine is Engine.MYSQL and _is_json_container(text):
            raise _Unfit("un documento JSON no se compara como texto en MySQL")
        return _sql_string(engine, text)
    if isinstance(value, (bytes, bytearray, memoryview)):
        hexed = bytes(value).hex()
        return f"E'\\\\x{hexed}'::bytea" if postgres else f"X'{hexed}'"
    if isinstance(value, (datetime, time)) and value.tzinfo is not None and not postgres:
        raise _Unfit("MySQL/MariaDB no comparan fielmente fechas u horas con zona")
    if isinstance(value, datetime):
        return _sql_string(engine, value.isoformat(sep=" "))
    if isinstance(value, (date, time, timedelta, uuid.UUID)):
        return _sql_string(engine, to_stable(value))
    raise _Unfit("tipo no comparable")


def _mongo_date(value: datetime) -> str:
    if value.microsecond % 1000:
        raise _Unfit("MongoDB guarda milisegundos: la fecha tiene microsegundos")
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value
    try:
        return f'ISODate("{aware.astimezone(UTC).isoformat()}")'
    except OverflowError:
        raise _Unfit("fecha fuera de rango") from None


def _mongo_decimal(value: Decimal | str) -> str:
    try:
        number = Decimal128(value)
    except Exception:  # noqa: BLE001
        raise _Unfit("decimal fuera de la precisión de Decimal128") from None
    return f'NumberDecimal("{number}")'


def _mongo_twins(text: str) -> list[str]:
    """Tipos BSON que la cuadrícula muestra con este mismo texto: se buscan todos."""
    if _OBJECT_ID.fullmatch(text):
        return [_mongo_literal(ObjectId(text), None)]
    if _UUID_TEXT.fullmatch(text):
        return [f'UUID("{text}")']
    if _ISO_UTC.fullmatch(text):
        try:
            return [_mongo_date(datetime.fromisoformat(text))]
        except ValueError:
            return []
    if _DECIMAL_TEXT.fullmatch(text):
        try:
            number = Decimal128(text)
        except Exception:  # noqa: BLE001
            return []
        return [f'NumberDecimal("{text}")'] if str(number) == text else []
    return []


def _mongo_values(value: Any) -> list[str]:
    if value is None or isinstance(value, bool):
        return [_mongo_literal(value, None)]
    if isinstance(value, (int, float, Decimal)):
        _check_number(value)
        if isinstance(value, Decimal):
            return [_mongo_decimal(value)]
        if isinstance(value, float):
            return [float.__repr__(value)]
        number = int.__int__(value)
        if not BSON_INT_MIN <= number <= BSON_INT_MAX:
            raise _Unfit("entero fuera del rango de 64 bits con signo")
        return [int.__repr__(number)]
    if isinstance(value, str):
        text = _check_text(str.__str__(value))
        if _is_json_container(text):
            raise _Unfit("un documento o una lista anidados no se pueden filtrar")
        if _BSON_TEXT.fullmatch(text):
            raise _Unfit("un tipo BSON mostrado como texto no se puede comparar")
        return [*_mongo_twins(text), mongo_string(text)]
    if isinstance(value, ObjectId):
        return [_mongo_literal(value, None)]
    if isinstance(value, Binary) and value.subtype:
        data = _mongo_literal(bytes(value), None)
        return [data.replace("BinData(0,", f"BinData({int(value.subtype)},", 1)]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return [_mongo_literal(bytes(value), None)]
    if isinstance(value, datetime):
        return [_mongo_date(value)]
    if isinstance(value, uuid.UUID):
        return [f'UUID("{uuid.UUID.__str__(value)}")']
    raise _Unfit("tipo no comparable")


def _column_name(engine: Engine, column: object) -> str:
    try:
        name = check_table_name(column, "el nombre de la columna")
    except ValueError as exc:
        raise StatementRejected(str(exc)) from None
    if not name.isprintable():
        raise StatementRejected("el nombre de la columna tiene caracteres de control o invisibles")
    if engine is Engine.MONGODB:
        _check_mongo_name(name)
    return name


def _typed(engine: Engine, ident: str, kind: str) -> tuple[str, Callable[[Any], str]]:
    """Lado izquierdo y literal según el tipo de la columna: sin esto, FLOAT y JSON de MySQL o
    `jsonb` de PostgreSQL devuelven cero filas o un error del servidor."""
    plain = functools.partial(_sql_value, engine)
    if engine is Engine.POSTGRESQL:
        if kind in ("json", "jsonb"):
            return f"{ident}::jsonb", _pg_json
        if kind.startswith("interval"):
            raise _Unfit("un intervalo no se puede comparar fielmente")
        if kind == "bytea":
            return ident, _shown_binary(engine)
    elif kind == "float":  # se compara lo que la cuadrícula muestra, no el valor en 32 bits
        return f"CONCAT({ident}) + 0e0", plain
    elif kind == "json":
        return f"CAST({ident} AS CHAR)", _json_text(engine)
    elif kind == "bit":
        return ident, _shown_bits
    return ident, plain


def _pg_json(value: Any) -> str:
    if isinstance(value, ArrayText):
        raise _Unfit(_NO_ARRAY)
    if isinstance(value, JsonText):  # ya es JSON: codificarlo otra vez no hallaría ninguna fila
        text = _check_text(str.__str__(value))
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            raise _Unfit("el documento no se puede volver a escribir como JSON") from None
    return _sql_string(Engine.POSTGRESQL, text)


def _json_text(engine: Engine) -> Callable[[Any], str]:
    def literal(value: Any) -> str:
        if not isinstance(value, str):
            raise _Unfit("tipo no comparable")
        return _sql_string(engine, value)

    return literal


def _shown_binary(engine: Engine) -> Callable[[Any], str]:
    """El binario llega como `0x…`; solo con el tipo de la columna se sabe que lo es."""

    def literal(value: Any) -> str:
        if isinstance(value, str):
            if not _BINARY_TEXT.fullmatch(value):
                raise _Unfit("binario mostrado a medias o con otro formato")
            value = bytes.fromhex(value[2:])
        return _sql_value(engine, value)

    return literal


def _shown_bits(value: Any) -> str:
    """BIT se compara como número: MariaDB no iguala una cadena hexadecimal con un BIT."""
    if isinstance(value, str) and _BINARY_TEXT.fullmatch(value) and len(value) <= 18:
        return str(int(value[2:] or "0", 16))
    if isinstance(value, (bytes, bytearray)) and len(value) <= 8:
        return str(int.from_bytes(value, "big"))
    raise _Unfit("bits mostrados a medias o con otro formato")


def render_filter(
    engine: Engine, column: str, values: Sequence[object], *, column_type: str = ""
) -> str:
    """Condición SQL (sin `WHERE`) o documento mongosh: la columna vale alguno de `values`.

    El texto se ejecuta: los literales no dependen de la configuración del servidor. Lo que no se
    puede comparar fielmente lanza `StatementRejected` (nombra columna y tipo, nunca el valor).
    """
    engine = Engine(engine)
    name = _column_name(engine, column)
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray, memoryview)):
        raise StatementRejected(f"los valores de {name!r} deben ser una lista")
    if not values:
        raise StatementRejected(f"no hay valores para filtrar la columna {name!r}")
    mongo = engine is Engine.MONGODB
    ident = "" if mongo else (quote_pg if engine is Engine.POSTGRESQL else quote_mysql)(name)
    distinct: dict[tuple[str, ...], None] = {}
    has_null = False
    for value in values:
        try:
            if mongo:
                literals = tuple(_mongo_values(value))
            elif value is None:
                has_null, literals = True, ()
            else:
                left, literal = _typed(engine, ident, column_type.strip().lower())
                literals = (literal(value),)
        except _Unfit as exc:
            raise StatementRejected(
                f"columna {name!r}, valor de tipo {type(value).__name__}: {exc}"
            ) from None
        if literals:
            distinct[literals] = None
        if len(distinct) + has_null > MAX_FILTER_VALUES:
            raise StatementRejected(
                f"columna {name!r}: más de {MAX_FILTER_VALUES} valores distintos"
            )
    flat = list(dict.fromkeys(text for group in distinct for text in group))
    if mongo:
        return f'{{{mongo_string(name)}: {{"$in": [{", ".join(flat)}]}}}}'
    parts = []
    if len(flat) == 1:
        parts.append(f"{left} = {flat[0]}")
    elif flat:
        parts.append(f"{left} IN ({', '.join(flat)})")
    if has_null:
        parts.append(f"{ident} IS NULL")
    return parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")"


def is_mongo_document(text: str) -> bool:
    """True si `text` es exactamente UN documento para el intérprete que lo ejecutará."""
    if not text.startswith("{"):
        return False
    parser = _Parser(text)
    try:
        value = parser.value()
    except Exception:  # noqa: BLE001
        return False
    return isinstance(value, dict) and parser.i == len(text)

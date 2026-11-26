# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Escape de identificadores (bases, tablas) con el mecanismo de cada motor.
from __future__ import annotations

import re

from psycopg import sql

MAX_NAME = 128
_MONGO_ESCAPE = re.compile(r'[\\"\x00-\x1f\x7f-\x9f\u2028\u2029]')


def _check(name: object) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError("el identificador debe ser un texto no vacío")
    if "\x00" in name:
        raise ValueError("el identificador no puede contener NUL")
    return name


def quote_mysql(name: str) -> str:
    return "`" + _check(name).replace("`", "``") + "`"


def quote_pg(name: str) -> str:
    return sql.Identifier(_check(name)).as_string()


def check_table_name(name: object, what: str = "el nombre") -> str:
    """Valida un nombre de tabla, colección o base; lanza ValueError si no sirve."""
    if not isinstance(name, str) or not name:
        raise ValueError(f"{what} debe ser un texto no vacío")
    if "\x00" in name:
        raise ValueError(f"{what} no puede contener NUL")
    if len(name) > MAX_NAME:
        raise ValueError(f"{what} excede {MAX_NAME} caracteres")
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{what} no es Unicode válido") from None
    return name


def _mongo_escape(m: re.Match[str]) -> str:
    c = m.group()
    return "\\" + c if c in '\\"' else f"\\u{ord(c):04x}"


def mongo_string(text: str) -> str:
    """Cadena mongosh entre comillas dobles: escapa `\\`, `"` y los caracteres de control."""
    return '"' + _MONGO_ESCAPE.sub(_mongo_escape, text) + '"'


def quote_mongo(name: str) -> str:
    """`mongo_string` para un identificador: no vacío y sin NUL."""
    return mongo_string(_check(name))

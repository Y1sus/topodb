# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Normalización de tipos, defaults, extras y acciones de FK para no reportar falsas diferencias.
from __future__ import annotations

import re
from functools import lru_cache

from tdb_contracts import Engine

MYSQL_FAMILY = frozenset({Engine.MYSQL, Engine.MARIADB})

_QUOTED = re.compile(r"('(?:[^']|'')*')")
_INT_WIDTH = re.compile(r"^(tinyint|smallint|mediumint|int|integer|bigint)\((\d+)\)")
_PG_BASE = re.compile(r"^(\w+)((?:\[\d*\])*)$")
_PG_ALIAS = {
    "int": "integer",
    "int4": "integer",
    "integer": "integer",
    "int2": "smallint",
    "smallint": "smallint",
    "int8": "bigint",
    "bigint": "bigint",
    "bool": "boolean",
    "boolean": "boolean",
}
_KEYWORDS = (
    "null|true|false|current_timestamp|current_date|current_time|localtime|localtimestamp"
    "|now|uuid|curdate|curtime"
)
_KEYWORD_DEFAULT = re.compile(rf"^({_KEYWORDS})(?:\(\s*(\d*)\s*\))?$")
_SQ_LITERAL = re.compile(r"^'(.*)'$", re.DOTALL)
_DQ_LITERAL = re.compile(r'^"(.*)"$', re.DOTALL)


def _squash(segment: str) -> str:
    seg = re.sub(r"\s+", " ", segment.lower())
    seg = re.sub(r"\s+\(", "(", seg)
    seg = re.sub(r"\(\s+", "(", seg)
    seg = re.sub(r"\s+\)", ")", seg)
    return re.sub(r"\s*,\s*", ",", seg)


@lru_cache(maxsize=4096)
def normalize_type(engine: Engine, type_name: str) -> str:
    parts = _QUOTED.split(type_name)
    for i in range(0, len(parts), 2):
        parts[i] = _squash(parts[i])
    text = "".join(parts).strip()
    if engine in MYSQL_FAMILY:
        m = _INT_WIDTH.match(text)
        if m and not (m.group(1) == "tinyint" and m.group(2) == "1"):
            text = m.group(1) + text[m.end() :]
        return re.sub(r"^integer\b", "int", text)
    m = _PG_BASE.match(text)
    if m and m.group(1) in _PG_ALIAS:
        return _PG_ALIAS[m.group(1)] + m.group(2)
    return text


@lru_cache(maxsize=4096)
def normalize_default(default: str | None) -> str | None:
    if default is None:
        return None
    text = default.strip()
    for pattern in (_SQ_LITERAL, _DQ_LITERAL):
        m = pattern.match(text)
        if m:
            return f"'{m.group(1)}'"
    text = re.sub(r"\s+", " ", text)
    m = _KEYWORD_DEFAULT.match(text.lower())
    if m:
        return m.group(1) + (f"({m.group(2)})" if m.group(2) else "")
    return text


def normalize_extra(extra: str) -> str:
    return " ".join(extra.lower().split())


def normalize_action(engine: Engine, action: str | None) -> str:
    text = " ".join((action or "NO ACTION").upper().split())
    if engine in MYSQL_FAMILY and text == "RESTRICT":
        return "NO ACTION"
    return text

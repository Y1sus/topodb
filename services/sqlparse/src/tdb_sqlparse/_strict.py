# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Tokenizador cerrado de MySQL/MariaDB: acepta solo formas inequívocas y reconoce las inertes.
from __future__ import annotations

import re

MAX_STRICT_CHARS = 512_000

_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]")
_TOKEN = re.compile(
    r"(?P<ws>[ \t\n\r\f\v]++)"
    r"|(?P<line>(?:\#|--(?=[ \t\n\r\f\v]|\Z))[^\n]*+)"
    r"|(?P<block>/\*(?![!+]|[Mm]!)(?:[^*]++|\*(?!/))*+\*/)"
    r"|(?P<bad>/\*)"
    r"|(?P<str>'(?:[^'\\]++|'')*+')"
    r"|(?P<num>[0-9]++(?:\.[0-9]++)?+(?![A-Za-z0-9_$@.]))"
    r"|(?P<word>[A-Za-z_][A-Za-z0-9_]*+(?![$@]))"
    r"|(?P<var>@[A-Za-z_][A-Za-z0-9_]*+(?![$@.]))"
    r"|(?P<op>:=|<=>|<>|!=|<=|>=|&&|\|\||<<|>>|[=<>+\-*/%(),!~^&|])",
    re.ASCII,
)
_SKIP = frozenset({"ws", "line", "block"})
_RESERVED_NAMES = frozenset({"immediate", "from", "using", "prepare"})
_INERT_WORDS = frozenset(
    {"NULL", "TRUE", "FALSE", "UNKNOWN", "AND", "OR", "XOR", "NOT", "IS", "DIV", "MOD"}
)

Token = tuple[str, str]


def tokens(text: str, heads: frozenset[str]) -> list[Token] | None:
    """Tokens sin espacios ni comentarios; None si hay ambigüedad o la cabeza no es de `heads`.

    Rechaza comentarios ejecutables y hints, barras invertidas fuera de comentarios, comillas
    dobles, backticks, caracteres de control y todo carácter no ASCII fuera de comillas simples
    y comentarios.
    """
    if len(text) > MAX_STRICT_CHARS or _CONTROL.search(text):
        return None
    out: list[Token] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if m is None or m.lastgroup == "bad":
            return None
        kind = m.lastgroup or ""
        if kind not in _SKIP:
            if not out and (kind != "word" or m.group().upper() not in heads):
                return None
            out.append((kind, m.group()))
        pos = m.end()
    return out or None


def statement_name(token: Token) -> str | None:
    """Nombre de sentencia preparada en minúsculas, o None si no es un nombre simple."""
    kind, value = token
    name = value.lower()
    return name if kind == "word" and name not in _RESERVED_NAMES else None


def is_word(token: Token, word: str) -> bool:
    return token[0] == "word" and token[1].upper() == word


def is_inert(text: str) -> bool:
    """`DO` de solo literales y operadores, o `DEALLOCATE|DROP PREPARE nombre` exacto."""
    found = tokens(text, frozenset({"DO", "DEALLOCATE", "DROP"}))
    if found is None or len(found) < 2:
        return False
    if is_word(found[0], "DO"):
        return all(_inert_token(t) for t in found[1:])
    return len(found) == 3 and is_word(found[1], "PREPARE") and statement_name(found[2]) is not None


def _inert_token(token: Token) -> bool:
    kind, value = token
    if kind in ("num", "str"):
        return True
    if kind == "op":
        return value != ":="
    return kind == "word" and value.upper() in _INERT_WORDS

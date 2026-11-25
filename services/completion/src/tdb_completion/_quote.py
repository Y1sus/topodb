# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Quoting de identificadores por dialecto: solo si el nombre lo exige o la comilla ya está abierta.
from __future__ import annotations

import re

from tdb_completion._words import reserved

_PLAIN_MY = re.compile(r"[^\W\d][\w$]*")


def needs_quote(name: str, pg: bool) -> bool:
    if not _PLAIN_MY.fullmatch(name) or (pg and name != name.lower()):
        return True
    return name.upper() in reserved(pg)


def quote(name: str, pg: bool, *, force: bool = False, closing: bool = True) -> str:
    if not force and not needs_quote(name, pg):
        return name
    q = '"' if pg else "`"
    return q + name.replace(q, q + q) + (q if closing else "")

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Construye de forma segura la consulta de búsqueda: filtros, rango de fechas y MATCH de FTS5.
from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime
from enum import Enum
from typing import Any

MAX_TERMS = 32
TS_PARTS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?Z$")
_TERM_RE = re.compile(r"([^\W_]+)(\*)?")


def ts_key(ts: str) -> str:
    m = TS_PARTS_RE.match(ts)
    if not m:
        return ts
    return f"{m.group(1)}.{(m.group(2) or '').ljust(6, '0')}Z"


def dt_key(dt: datetime) -> str:
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _bound(name: str, value: str) -> str:
    if not isinstance(value, str) or not TS_PARTS_RE.match(value):
        raise ValueError(f"{name} debe ser ISO-8601 UTC con Z")
    return ts_key(value)


def fts_query(query: str | None) -> str | None:
    """None si no hay filtro de texto; '' si hay texto pero ningún término buscable."""
    if query is None or not query.strip():
        return None
    terms: list[str] = []
    for m in _TERM_RE.finditer(unicodedata.normalize("NFKC", query)):
        if len(terms) >= MAX_TERMS:
            break
        terms.append(f'"{m.group(1)}"' + ("*" if m.group(2) else ""))
    return " ".join(terms)


def _val(x: Any) -> Any:
    return x.value if isinstance(x, Enum) else x


def build_where(
    *,
    query: str | None = None,
    connection_id: str | None = None,
    environment: str | None = None,
    outcome: Any = None,
    kind: Any = None,
    since: str | None = None,
    until: str | None = None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if connection_id is not None:
        clauses.append("e.connection_id = ?")
        params.append(connection_id)
    if environment is not None:
        clauses.append("e.environment = ?")
        params.append(environment)
    if outcome is not None:
        clauses.append("e.outcome = ?")
        params.append(_val(outcome))
    if kind is not None:
        clauses.append("e.kind = ?")
        params.append(_val(kind))
    if since is not None:
        clauses.append("e.ts_key >= ?")
        params.append(_bound("since", since))
    if until is not None:
        clauses.append("e.ts_key <= ?")
        params.append(_bound("until", until))
    match = fts_query(query)
    if match is not None:
        if not match:
            clauses.append("0")
        else:
            clauses.append("e.id IN (SELECT rowid FROM entries_fts WHERE entries_fts MATCH ?)")
            params.append(match)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

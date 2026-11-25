# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Núcleo puro de EXPLAIN: sentencia bajo el cursor o selección y texto EXPLAIN por motor.
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from tdb_contracts import Engine, Risk, Statement, StatementKind
from tdb_session.api import Scope, Session

EXPLAINABLE = frozenset({"select", "insert", "update", "delete"})
_WORD = re.compile(r"[A-Za-z]+")
_TAG = re.compile(r"\$[A-Za-z_]*\$")


def split_spans(text: str, engine: Engine = Engine.MYSQL) -> list[tuple[int, int]]:
    """Cortes léxicos por `;` fuera de cadenas, comentarios e identificadores entre comillas.

    Devuelve (inicio, fin) de cada trozo, con `fin` justo después del `;` o al final. Solo sirve
    para elegir qué texto precede a EXPLAIN: quien clasifica y ejecuta es siempre la sesión.
    """
    spans: list[tuple[int, int]] = []
    n, i, begin = len(text), 0, 0
    pg = engine is Engine.POSTGRESQL
    while i < n:
        c = text[i]
        if c in "'\"`":
            i = _skip_quoted(text, i, c, backslash=not pg and c != "`")
        elif c == "-" and text.startswith("--", i) or c == "#" and not pg:
            i = text.find("\n", i)
            i = n if i < 0 else i + 1
        elif text.startswith("/*", i):
            i = text.find("*/", i + 2)
            i = n if i < 0 else i + 2
        elif c == "$" and pg and (m := _TAG.match(text, i)):
            close = text.find(m.group(0), m.end())
            i = n if close < 0 else close + len(m.group(0))
        elif c == ";":
            spans.append((begin, i + 1))
            i += 1
            begin = i
        else:
            i += 1
    if begin < n:
        spans.append((begin, n))
    return spans


def _skip_quoted(text: str, i: int, quote: str, *, backslash: bool) -> int:
    n, j = len(text), i + 1
    while j < n:
        c = text[j]
        if backslash and c == "\\":
            j += 2
        elif c == quote:
            if text.startswith(quote, j + 1):
                j += 2
            else:
                return j + 1
        else:
            j += 1
    return n


def strip_leading(text: str) -> str:
    """Quita espacios y comentarios del inicio."""
    i, n = 0, len(text)
    while i < n:
        if text[i].isspace():
            i += 1
        elif text.startswith("--", i) or text[i] == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            break
    return text[i:]


def first_word(text: str) -> str:
    m = _WORD.match(strip_leading(text))
    return m.group(0).lower() if m else ""


def clean(chunk: str) -> str:
    """Quita `;` y espacios finales; vacío si solo hay comentarios o separadores."""
    body = chunk.strip().rstrip(";").strip()
    return body if strip_leading(body).strip(";").strip() else ""


@dataclass(frozen=True)
class Pick:
    text: str = ""
    error: str = ""
    kind: StatementKind | None = None
    risks: frozenset[Risk] = frozenset()


def pick_statement(
    script: str, start: int, end: int, cursor: int, engine: Engine = Engine.MYSQL
) -> Pick:
    """Sentencia de la selección (debe ser una sola) o la que contiene el cursor."""
    if start != end:
        found = [clean(script[start:end][a:b]) for a, b in split_spans(script[start:end], engine)]
        found = [t for t in found if t]
        if not found:
            return Pick(error="la selección no contiene ninguna sentencia")
        if len(found) > 1:
            return Pick(error="selecciona una sola sentencia")
        return Pick(found[0])
    spans = [(a, b) for a, b in split_spans(script, engine) if clean(script[a:b])]
    if not spans:
        return Pick(error="no hay ninguna sentencia")
    hit = [s for s in spans if s[0] <= cursor <= s[1]]
    before = [s for s in spans if s[1] <= cursor]
    a, b = (hit or before or spans)[0 if hit or not before else -1]
    return Pick(clean(script[a:b]))


def explain_text(engine: Engine, statement: str, *, analyze: bool) -> str:
    """`EXPLAIN <sql>`; con `analyze`: MySQL `EXPLAIN ANALYZE`, MariaDB `ANALYZE`, PG BUFFERS."""
    if not analyze:
        return f"EXPLAIN {statement}"
    if engine is Engine.MARIADB:
        return f"ANALYZE {statement}"
    if engine is Engine.POSTGRESQL:
        return f"EXPLAIN (ANALYZE, BUFFERS) {statement}"
    return f"EXPLAIN ANALYZE {statement}"


# ---------------------------------------------------------------- MongoDB

_MONGO_READ = re.compile(r"^db\b.*?\.(find|aggregate)\s*\(", re.DOTALL)
_MONGO_EXPLAIN = re.compile(r"\.\s*explain\s*\(")
_MONGO_TAIL = re.compile(r"\.\s*(toArray|pretty)\s*\(\s*\)\s*$")
_MONGO_BAD = frozenset({Risk.UNCLASSIFIED, Risk.WRITE, Risk.DDL, Risk.DROP, Risk.TRUNCATE})
MONGO_ONLY_READS = (
    "EXPLAIN en MongoDB solo aplica a find y aggregate de lectura (sin $out ni $merge)"
)


def mongo_body(text: str) -> str:
    """Sentencia sin comentarios `//` o `/* */` iniciales y finales ni `;` final."""
    i, n = 0, len(text)
    while i < n:
        if text[i].isspace():
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            break
    head, end = text[i:], 0
    k, m = 0, len(head)
    while k < m:
        c = head[k]
        if c in "'\"`":
            k = _skip_quoted(head, k, c, backslash=True)
            end = k
        elif head.startswith("//", k):
            j = head.find("\n", k)
            k = m if j < 0 else j + 1
        elif head.startswith("/*", k):
            j = head.find("*/", k + 2)
            k = m if j < 0 else j + 2
        else:
            k += 1
            if not c.isspace() and c != ";":
                end = k
    return head[:end].rstrip()


def mongo_explain_text(statement: str, *, analyze: bool) -> str:
    """Añade `.explain("queryPlanner"|"executionStats")`; vacío si no es find ni aggregate."""
    body = mongo_body(statement)
    if not _MONGO_READ.match(body) or _MONGO_EXPLAIN.search(body):
        return ""
    while (cut := _MONGO_TAIL.search(body)) is not None:
        body = body[: cut.start()].rstrip()
    mode = "executionStats" if analyze else "queryPlanner"
    return f'{body}.explain("{mode}")'


def _one(statements: Sequence[Statement]) -> Pick:
    if not statements:
        return Pick(error="no hay ninguna sentencia")
    if len(statements) > 1:
        return Pick(error="selecciona una sola sentencia")
    s = statements[0]
    return Pick(s.text, kind=s.kind, risks=frozenset(s.risks))


def pick_mongo(session: Session, script: str, start: int, end: int, cursor: int) -> Pick:
    """Sentencia de la selección o bajo el cursor según `session.statements` (mongoparse).

    Solo selección: no usa `plan()` para no dejar entradas BLOCKED falsas en el historial.
    """
    if start != end:
        return _one(session.statements(script, Scope.SELECTION, start=start, end=end))
    found = _one(session.statements(script, Scope.CURSOR, cursor=cursor))
    if found.text:
        return found
    first = session.statements(script, Scope.ALL)[:1]
    return _one(first) if first else found


def mongo_explain(
    session: Session, script: str, start: int, end: int, cursor: int, *, analyze: bool
) -> Pick:
    """Sentencia envuelta lista para ejecutar, o `error`. Bloqueante: llamar desde un worker.

    Solo lecturas `find`/`aggregate`. El texto envuelto se vuelve a analizar con la sesión y debe
    seguir siendo una sola lectura sin riesgos: si no, falla cerrado y no se ejecuta nada.
    """
    pick = pick_mongo(session, script, start, end, cursor)
    if pick.error:
        return pick
    if pick.kind is not StatementKind.SELECT or pick.risks & _MONGO_BAD:
        return Pick(error=MONGO_ONLY_READS)
    text = mongo_explain_text(pick.text, analyze=analyze)
    if not text:
        return Pick(error=MONGO_ONLY_READS)
    check = _one(session.statements(text, Scope.ALL))
    if check.error or check.kind is not StatementKind.SELECT or check.risks & _MONGO_BAD:
        return Pick(error="no se pudo construir un EXPLAIN seguro para esta sentencia")
    return Pick(text)

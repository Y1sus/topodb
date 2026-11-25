# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Análisis de una sentencia: cláusula en el cursor, tablas en alcance (alias) y calificador.
# ruff: noqa: E501
from __future__ import annotations

from dataclasses import dataclass

from tdb_completion._scan import Tok

EXPECT_KW = frozenset(
    "SELECT DISTINCT ALL FROM JOIN STRAIGHT_JOIN ON WHERE AND OR NOT IN IS LIKE ILIKE BETWEEN HAVING "
    "BY SET INTO UPDATE TABLE UNION INTERSECT EXCEPT WHEN THEN ELSE CASE USING EXISTS ANY SOME VALUES "
    "RETURNING WITH DELETE INSERT REPLACE USE DESCRIBE DESC EXPLAIN LIMIT OFFSET REGEXP RLIKE DIV MOD "
    "XOR ESCAPE LATERAL ONLY TRUNCATE SHOW DATABASE SCHEMA DROP CREATE ALTER".split()
)
STOP_ALIAS = frozenset(
    "WHERE ON USING JOIN INNER LEFT RIGHT FULL CROSS NATURAL OUTER STRAIGHT_JOIN GROUP ORDER HAVING "
    "LIMIT UNION INTERSECT EXCEPT SET VALUES SELECT WINDOW FOR RETURNING OFFSET FETCH PARTITION FORCE "
    "USE IGNORE WITH AS".split()
)
REF_TRIGGERS = frozenset("FROM JOIN STRAIGHT_JOIN UPDATE INTO TABLE DESCRIBE".split())
COL_CLAUSES = frozenset({"select", "where", "on", "group", "order", "having", "set"})
TABLE_CLAUSES = frozenset({"from", "into", "update", "table"})
FIRST_WORD_CLAUSE = {
    "DESCRIBE": "table",
    "DESC": "table",
    "TRUNCATE": "table",
    "EXPLAIN": "start",
    "USE": "use",
    "SHOW": "show",
}


@dataclass(frozen=True, slots=True)
class S:
    kind: str
    val: str
    up: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Ref:
    table: str | None
    db: str | None
    alias: str | None

    @property
    def name(self) -> str:
        return self.alias or self.table or ""


def unquote(text: str, t: Tok) -> str:
    q = text[t.start]
    body = text[t.start + 1 : t.end - 1 if t.closed else t.end]
    return body.replace(q + q, q)


def to_sig(text: str, toks: list[Tok]) -> list[S]:
    out: list[S] = []
    for t in toks:
        if t.kind == "c":
            continue
        if t.kind == "w":
            v = text[t.start : t.end]
            out.append(S("w", v, v.upper(), t.start, t.end))
        elif t.kind == "q":
            out.append(S("q", unquote(text, t), "", t.start, t.end))
        elif t.kind == "p":
            out.append(S("p", text[t.start], "", t.start, t.end))
        else:
            out.append(S(t.kind, "", "", t.start, t.end))
    return out


class _Lvl:
    __slots__ = ("chain", "clause", "join", "target")

    def __init__(self, clause: str | None):
        self.clause = clause
        self.join = False
        self.target: tuple[str, ...] = ()
        self.chain: list[str] = []


def clause_at(prev: list[S], has_update: bool) -> tuple[str | None, tuple[str, ...]]:
    stack = [_Lvl(None)]
    for i, s in enumerate(prev):
        lv = stack[-1]
        before = prev[i - 1] if i else None
        if s.kind == "p":
            if s.val == "(":
                nl = _Lvl(lv.clause)
                if lv.clause == "into" and lv.chain:
                    nl.clause, nl.target = "insert_cols", tuple(lv.chain)
                elif lv.clause == "table":
                    nl.clause = None
                stack.append(nl)
            elif s.val == ")" and len(stack) > 1:
                stack.pop()
            continue
        if (
            s.kind in "wq"
            and lv.clause == "into"
            and (not lv.chain or (before is not None and before.kind == "p" and before.val == "."))
            and not (s.kind == "w" and s.up in {"SELECT", "VALUES", "SET"})
        ):
            lv.chain.append(s.val)
            continue
        if s.kind != "w":
            continue
        up = s.up
        nxt = prev[i + 1] if i + 1 < len(prev) else None
        if i == 0 and up in FIRST_WORD_CLAUSE:
            lv.clause = FIRST_WORD_CLAUSE[up]
        elif i == 0 and up == "WITH":
            lv.clause = "with"
        elif up == "SELECT" or up == "RETURNING":
            lv.clause = "select"
        elif up == "FROM":
            lv.clause = "from"
            if before is not None and before.up == "TABLES" and prev[0].up == "SHOW":
                lv.clause = "use"
            lv.join = False
        elif up in ("JOIN", "STRAIGHT_JOIN"):
            lv.clause, lv.join = "from", True
        elif up == "ON":
            lv.clause = "set" if nxt is not None and nxt.up == "DUPLICATE" else "on"
        elif up == "USING":
            lv.clause = "on" if lv.join else "from"
        elif up == "WHERE":
            lv.clause = "where"
        elif up == "HAVING":
            lv.clause = "having"
        elif up == "BY" and before is not None and before.kind == "w":
            if before.up in ("GROUP", "PARTITION"):
                lv.clause = "group"
            elif before.up == "ORDER":
                lv.clause = "order"
        elif up == "SET":
            lv.clause = "set" if has_update else "other"
        elif up == "UPDATE":
            lv.clause = "set" if before is not None and before.up == "KEY" else "update"
        elif up == "INTO":
            lv.clause, lv.chain = "into", []
        elif up == "TABLE":
            lv.clause = "table"
        elif up in ("DATABASE", "SCHEMA"):
            lv.clause = "use"
        elif up == "VALUES":
            lv.clause = "values"
        elif up in ("LIMIT", "OFFSET", "FETCH"):
            lv.clause = "limit"
        elif up in ("UNION", "INTERSECT", "EXCEPT"):
            lv.clause = "start"
    top = stack[-1]
    return top.clause, top.target


def _skip_parens(sig: list[S], j: int) -> int:
    depth = 0
    while j < len(sig):
        if sig[j].kind == "p":
            if sig[j].val == "(":
                depth += 1
            elif sig[j].val == ")":
                depth -= 1
                if depth <= 0:
                    return j + 1
        j += 1
    return j


def _chain(sig: list[S], j: int) -> tuple[list[str], int]:
    parts: list[str] = []
    while j < len(sig) and sig[j].kind in "wq":
        parts.append(sig[j].val)
        j += 1
        if j < len(sig) and sig[j].kind == "p" and sig[j].val == ".":
            j += 1
            if j >= len(sig) or sig[j].kind not in "wq":
                return [], j
        else:
            break
    return parts, j


def scope_refs(sig: list[S]) -> tuple[list[Ref], list[str]]:
    """Tablas con alias referenciadas en toda la sentencia, y nombres de CTE."""
    refs: list[Ref] = []
    n = len(sig)
    i = 0
    while i < n:
        s = sig[i]
        if (
            s.kind == "w"
            and s.up in REF_TRIGGERS
            and not (s.up == "UPDATE" and i > 0 and sig[i - 1].up == "KEY")
        ):
            comma_ok = s.up in ("FROM", "UPDATE")
            j = i + 1
            while j < n:
                if j < n and sig[j].kind == "w" and sig[j].up in ("ONLY", "LATERAL"):
                    j += 1
                parts: list[str] = []
                if j < n and sig[j].kind == "p" and sig[j].val == "(":
                    j = _skip_parens(sig, j)
                else:
                    parts, j = _chain(sig, j)
                    if not parts:
                        break
                alias = None
                k = j
                if k < n and sig[k].kind == "w" and sig[k].up == "AS":
                    k += 1
                if k < n and (
                    sig[k].kind == "q" or (sig[k].kind == "w" and sig[k].up not in STOP_ALIAS)
                ):
                    alias = sig[k].val
                    j = k + 1
                if parts or alias:
                    refs.append(
                        Ref(
                            parts[-1] if parts else None,
                            parts[-2] if len(parts) > 1 else None,
                            alias,
                        )
                    )
                if comma_ok and j < n and sig[j].kind == "p" and sig[j].val == ",":
                    j += 1
                    continue
                break
            i = max(j, i + 1)
            continue
        i += 1
    return refs, _ctes(sig)


def _ctes(sig: list[S]) -> list[str]:
    if not sig or sig[0].up != "WITH":
        return []
    out: list[str] = []
    for i in range(1, len(sig) - 2):
        s = sig[i]
        if (
            s.kind in "wq"
            and sig[i + 1].up == "AS"
            and sig[i + 2].kind == "p"
            and sig[i + 2].val == "("
            and (sig[i - 1].up in ("WITH", "RECURSIVE") or sig[i - 1].val == ",")
        ):
            out.append(s.val)
    return out


def qualifier(prev: list[S]) -> list[str] | None:
    """Partes del calificador si el cursor sigue a un `.`; None si no hay punto; [] si es inválido."""
    if not prev or prev[-1].kind != "p" or prev[-1].val != ".":
        return None
    parts: list[str] = []
    k = len(prev) - 2
    while k >= 0 and prev[k].kind in "wq":
        parts.insert(0, prev[k].val)
        if k - 1 >= 0 and prev[k - 1].kind == "p" and prev[k - 1].val == ".":
            k -= 2
        else:
            break
    return parts


def expecting_operand(prev: list[S]) -> bool:
    if not prev:
        return True
    s = prev[-1]
    if s.kind == "p":
        if s.val == ")":
            return False
        if s.val == "*":
            b = prev[-2] if len(prev) >= 2 else None
            if b is None or (b.kind == "w" and b.up in ("SELECT", "DISTINCT")):
                return False
            if b.kind == "p" and b.val in ".,(":
                return False
        return True
    if s.kind == "w":
        return s.up in EXPECT_KW
    return False

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Separa un script en sentencias, detecta ambigüedad léxica y arma los Statement.
from __future__ import annotations

import bisect
import re

import sqlglot
from sqlglot.tokens import TokenType
from tdb_contracts import Engine, Risk, Statement, StatementKind

from tdb_sqlparse._classify import MAX_PARSE_CHARS, Result, classify, implied_risks
from tdb_sqlparse._lexer import WS, Mode, Scan, Seg, scan

CHUNK_CHARS = 256_000
_EXEC_ANY = re.compile(r"/\*M?!")


def parse_script(sql: str, engine: Engine) -> tuple[Statement, ...]:
    """Separa `sql` en sentencias y las clasifica. Falla cerrado: ante duda, UNCLASSIFIED.

    Invariante: `Statement.text == sql[start:end]`; rangos en orden y sin solaparse.
    """
    if not isinstance(sql, str):
        raise TypeError(f"sql debe ser str, no {type(sql).__name__}")
    engine = Engine(engine)
    if engine is Engine.MONGODB:
        raise ValueError("MongoDB no es SQL: usa tdb_mongoparse")
    pg = engine is Engine.POSTGRESQL
    try:
        return _parse(sql, pg)
    except Exception:  # noqa: BLE001
        return _whole(sql)


def _whole(sql: str) -> tuple[Statement, ...]:
    a, b = len(sql) - len(sql.lstrip(WS)), len(sql.rstrip(WS))
    if a >= b:
        return ()
    return (_statement(sql, a, b, Result(StatementKind.OTHER, implied_risks(sql[a:b]))),)


def _statement(sql: str, a: int, b: int, res: Result) -> Statement:
    risks = tuple(r for r in Risk if r in res.risks)
    return Statement(sql[a:b], res.kind, a, b, res.tables, risks)


def _parse(sql: str, pg: bool) -> tuple[Statement, ...]:
    primary = Mode(backslash=not pg)
    sc = scan(sql, pg, primary)
    alts = _alternates(sql, pg, primary)
    alt_scans = [scan(sql, pg, m) for m in alts]
    disputes = _disputes(sc, alt_scans) + _crosscheck(sql, sc, pg)
    if not disputes:
        return tuple(_segment(sql, pg, s) for s in sc.segs)
    return _with_regions(sql, pg, sc, alt_scans, disputes)


def _segment(sql: str, pg: bool, seg: Seg) -> Statement:
    res = classify(sql[seg.start : seg.end], pg, seg.custom)
    if seg.unterminated:
        res = Result(res.kind, res.risks | {Risk.UNCLASSIFIED}, res.tables)
    return _statement(sql, seg.start, seg.end, res)


def _alternates(sql: str, pg: bool, primary: Mode) -> list[Mode]:
    alts: list[Mode] = []
    has_bs = "\\" in sql
    if has_bs:
        alts.append(Mode(backslash=not primary.backslash))
    if not pg and _EXEC_ANY.search(sql):
        alts.append(Mode(backslash=primary.backslash, exec_tokens=True))
        if has_bs:
            alts.append(Mode(backslash=not primary.backslash, exec_tokens=True))
    return alts


def _disputes(sc: Scan, alts: list[Scan]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    base_spans = set(sc.spans)
    base_segs = {(s.start, s.end) for s in sc.segs}
    for alt in alts:
        out += [(a, b) for a, b, _ in base_spans ^ set(alt.spans)]
        out += list(base_segs ^ {(s.start, s.end) for s in alt.segs})
    return out


def _crosscheck(sql: str, sc: Scan, pg: bool) -> list[tuple[int, int]]:
    """Compara los `;` del escáner con los del tokenizador de sqlglot, por bloques."""
    dialect = "postgres" if pg else "mysql"
    exempt = sorted(sc.custom + sc.directives)
    starts = [a for a, _ in exempt]

    def is_exempt(p: int) -> bool:
        k = bisect.bisect_right(starts, p) - 1
        return k >= 0 and exempt[k][0] <= p < exempt[k][1]

    segs = [s for s in sc.segs if s.end - s.start <= MAX_PARSE_CHARS]
    out: list[tuple[int, int]] = []
    i = 0
    while i < len(segs):
        j = i
        while j + 1 < len(segs) and segs[j + 1].end - segs[i].start <= CHUNK_CHARS:
            j += 1
        a, b = segs[i].start, segs[j].end
        out += _check_chunk(sql, sc, dialect, a, b, segs[i : j + 1], is_exempt)
        i = j + 1
    return out


def _check_chunk(sql, sc, dialect, a, b, segs, is_exempt) -> list[tuple[int, int]]:
    try:
        tokens = sqlglot.tokenize(sql[a:b], read=dialect)
    except Exception:  # noqa: BLE001
        return _check_each(sql, dialect, segs, is_exempt)
    theirs = {a + t.start for t in tokens if t.token_type == TokenType.SEMICOLON}
    theirs = {p for p in theirs if not is_exempt(p)}
    lo, hi = bisect.bisect_right(sc.semis, a), bisect.bisect_left(sc.semis, b)
    mine = set(sc.semis[lo:hi])
    return [_around(sql, p) for p in sorted(theirs ^ mine)]


def _check_each(sql, dialect, segs, is_exempt) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for s in segs:
        try:
            tokens = sqlglot.tokenize(sql[s.start : s.end], read=dialect)
        except Exception:  # noqa: BLE001
            out.append((s.start, s.end))
            continue
        if any(
            t.token_type == TokenType.SEMICOLON and not is_exempt(s.start + t.start) for t in tokens
        ):
            out.append((s.start, s.end))
    return out


def _around(sql: str, p: int) -> tuple[int, int]:
    a = p
    while a > 0 and sql[a - 1] in WS:
        a -= 1
    b = p + 1
    while b < len(sql) and sql[b] in WS:
        b += 1
    return a, min(b + 1, len(sql))


class _Index:
    """Segmentos de un escaneo (ordenados, sin solaparse) con búsqueda por solape."""

    def __init__(self, segs: list[tuple[int, int]]) -> None:
        self.starts = [a for a, _ in segs]
        self.ends = [b for _, b in segs]

    def overlapping(self, a: int, b: int) -> list[tuple[int, int]]:
        lo = bisect.bisect_left(self.ends, a)
        hi = bisect.bisect_right(self.starts, b)
        return [(self.starts[k], self.ends[k]) for k in range(lo, hi)]


def _with_regions(sql, pg, sc, alt_scans, disputes) -> tuple[Statement, ...]:
    indexes = [_Index([(s.start, s.end) for s in x.segs]) for x in [sc, *alt_scans]]
    regions = _merge(sorted((a, max(b, a)) for a, b in disputes))
    changed = True
    while changed:
        changed = False
        for k, (a, b) in enumerate(regions):
            for idx in indexes:
                for s, e in idx.overlapping(a, b):
                    if s < a or e > b:
                        a, b = min(a, s), max(b, e)
                        changed = True
            regions[k] = (a, b)
        merged = _merge(regions)
        if merged != regions:
            regions, changed = merged, True
    inside = _Index(regions)
    items: list[tuple[int, int, Seg | None]] = [
        (s.start, s.end, s)
        for s in sc.segs
        if not any(a <= s.start and s.end <= b for a, b in inside.overlapping(s.start, s.end))
    ]
    items += [(a, b, None) for a, b in regions]
    out: list[Statement] = []
    for a, b, seg in sorted(items, key=lambda x: (x[0], x[1])):
        if seg is not None:
            out.append(_segment(sql, pg, seg))
            continue
        while a < b and sql[a] in WS:
            a += 1
        while b > a and sql[b - 1] in WS:
            b -= 1
        if a < b:
            out.append(_statement(sql, a, b, _region(sql, pg, a, b, indexes)))
    return tuple(out)


def _merge(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _region(sql: str, pg: bool, a: int, b: int, indexes: list[_Index]) -> Result:
    risks: set[Risk] = {Risk.UNCLASSIFIED}
    tables: set[str] = set()
    inner = {seg for idx in indexes for seg in idx.overlapping(a, b) if a <= seg[0] and seg[1] <= b}
    for s, e in inner:
        r = classify(sql[s:e], pg, False)
        risks |= r.risks
        tables |= set(r.tables)
    return Result(StatementKind.OTHER, frozenset(risks), tuple(sorted(tables)))

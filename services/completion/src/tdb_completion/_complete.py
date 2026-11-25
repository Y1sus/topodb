# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Orquesta el autocompletado: ventana, sentencia, contexto, candidatos, ranking y quoting.
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from tdb_contracts import Engine

from tdb_completion import _words
from tdb_completion._analyze import (
    COL_CLAUSES,
    TABLE_CLAUSES,
    Ref,
    S,
    clause_at,
    expecting_operand,
    qualifier,
    scope_refs,
    to_sig,
)
from tdb_completion._quote import quote
from tdb_completion._scan import Tok, scan
from tdb_completion._types import Catalog, Completion, CompletionKind

WINDOW = 20_000
K = CompletionKind
_AFTER_FIRST = {
    "INSERT": ("INTO",),
    "REPLACE": ("INTO",),
    "DELETE": ("FROM",),
    "CREATE": ("TABLE", "DATABASE", "INDEX", "VIEW"),
    "DROP": ("TABLE", "DATABASE", "INDEX", "VIEW"),
    "ALTER": ("TABLE",),
}
_JOIN_MODS = {
    "LEFT": ("JOIN", "OUTER JOIN"),
    "RIGHT": ("JOIN", "OUTER JOIN"),
    "FULL": ("JOIN", "OUTER JOIN"),
    "INNER": ("JOIN",),
    "CROSS": ("JOIN",),
    "OUTER": ("JOIN",),
    "NATURAL": ("JOIN", "LEFT JOIN", "INNER JOIN"),
}
_SHOW = (
    "TABLES",
    "DATABASES",
    "COLUMNS FROM",
    "INDEX FROM",
    "CREATE TABLE",
    "STATUS",
    "VARIABLES",
    "PROCESSLIST",
    "FULL PROCESSLIST",
)
_KIND_RANK = {
    "cols": {K.COLUMN: 0, K.TABLE: 1, K.FUNCTION: 2, K.KEYWORD: 3, K.DATABASE: 4},
    "tables": {K.TABLE: 0, K.DATABASE: 1, K.KEYWORD: 2, K.COLUMN: 3, K.FUNCTION: 4},
    "dbs": {K.DATABASE: 0, K.TABLE: 1, K.KEYWORD: 2, K.COLUMN: 3, K.FUNCTION: 4},
    "kw": {K.KEYWORD: 0, K.FUNCTION: 1, K.COLUMN: 2, K.TABLE: 3, K.DATABASE: 4},
}


@dataclass(slots=True)
class _Cand:
    name: str
    kind: CompletionKind
    detail: str = ""
    prio: int = 0


class _Safe:
    """Envoltura del catálogo: ignora excepciones, None, no-str y duplicados; cachea por llamada."""

    def __init__(self, cat: Catalog):
        self.cat = cat
        self.memo: dict[tuple, list[str]] = {}

    def _call(self, key: tuple, fn: Callable[[], Iterable[object]]) -> list[str]:
        if key in self.memo:
            return self.memo[key]
        out: list[str] = []
        try:
            seen: set[str] = set()
            for x in fn() or ():
                if isinstance(x, str) and x and x not in seen:
                    seen.add(x)
                    out.append(x)
        except Exception:  # noqa: BLE001, S110
            pass
        self.memo[key] = out
        return out

    def databases(self) -> list[str]:
        return self._call(("d",), lambda: self.cat.databases())

    def tables(self, db: str | None = None) -> list[str]:
        return self._call(("t", db), lambda: self.cat.tables(db))

    def columns(self, table: str, db: str | None = None) -> list[str]:
        canon = self._canon(table, self.tables(db))
        return self._call(("c", canon, db), lambda: self.cat.columns(canon, db))

    @staticmethod
    def _canon(name: str, known: list[str]) -> str:
        if name in known:
            return name
        low = name.lower()
        hits = [k for k in known if k.lower() == low]
        return hits[0] if len(hits) == 1 else name

    def canon_db(self, name: str) -> str | None:
        dbs = self.databases()
        if name in dbs:
            return name
        hits = [d for d in dbs if d.lower() == name.lower()]
        return hits[0] if len(hits) == 1 else None


def _match_class(name: str, p: str) -> int | None:
    n = name.lower()
    if not p:
        return 1
    if n == p:
        return 0
    if n.startswith(p):
        return 1
    if p in n:
        return 2
    it = iter(n)
    return 3 if all(c in it for c in p) else None


def complete(
    text: str, cursor: int, catalog: Catalog, engine: Engine, *, limit: int = 30
) -> list[Completion]:
    try:
        return _complete(text, cursor, catalog, engine, limit)
    except Exception:  # noqa: BLE001
        return []


def _complete(
    text: str, cursor: int, catalog: Catalog, engine: Engine, limit: int
) -> list[Completion]:
    if (
        not isinstance(text, str)
        or isinstance(limit, bool)
        or not isinstance(limit, int)
        or limit <= 0
    ):
        return []
    pg = Engine(engine) == Engine.POSTGRESQL
    n = len(text)
    cursor = max(0, min(int(cursor), n))
    base = 0
    if n > 2 * WINDOW:
        lo = max(0, cursor - WINDOW)
        nl = text.find("\n", lo, lo + 5000)
        base = nl + 1 if nl >= 0 else lo
        text = text[base : cursor + WINDOW]
        cursor -= base
    if Engine(engine) == Engine.MONGODB:
        from tdb_completion._mongo import complete_mongo

        return complete_mongo(text, cursor, _Safe(catalog), limit, base)
    sc = scan(text, pg)
    lo, hi = 0, len(text)
    for s, e in sc.seps:
        if e <= cursor:
            lo = max(lo, e)
        elif s >= cursor:
            hi = min(hi, s)
            break
        else:
            return []
    toks = [t for t in sc.toks if t.start >= lo and t.end <= hi]
    cur = _locate(toks, cursor)
    if cur is None:
        return []
    ptok, opened = cur
    qstart, qch, close_follows = None, "", False
    if opened and ptok is not None:
        qstart, qch = ptok.start, text[ptok.start]
        close_follows = ptok.closed and ptok.end - 1 == cursor
        if not ptok.closed:
            text = text[:qstart] + " " + text[qstart + 1 :]
            toks = [t for t in scan(text, pg).toks if t.start >= lo and t.end <= hi]
            ptok = (_locate(toks, cursor) or (None, False))[0]
    if qstart is not None:
        prefix, rstart = text[qstart + 1 : cursor].replace(qch + qch, qch), qstart
    elif ptok is not None:
        prefix, rstart = text[ptok.start : cursor], ptok.start
    else:
        prefix, rstart = "", cursor
    bound = qstart if qstart is not None else (ptok.start if ptok else cursor)
    prev = to_sig(text, [t for t in toks if t.end <= bound and t.start < bound])
    drop = {ptok.start if ptok is not None else -1, qstart if qstart is not None else -1}
    sig = to_sig(text, [t for t in toks if t.start not in drop])
    cands, mode = _candidates(prev, sig, _Safe(catalog), pg, opened)
    out = _rank(cands, mode, prefix.lower(), pg, bool(opened), close_follows, limit, rstart + base)
    return out


def _locate(toks: list[Tok], cursor: int) -> tuple[Tok | None, bool] | None:
    """None si el cursor está en un literal/comentario o número; (token_prefijo, abierto)."""
    for t in toks:
        if t.start >= cursor:
            break
        inside = cursor < t.end or (not t.closed and cursor <= t.end)
        if t.kind in "scd":
            if inside:
                return None
        elif t.kind == "q":
            if inside:
                return t, True
        elif t.kind in "wn" and cursor <= t.end:
            return (t, False) if t.kind == "w" else None
    return None, False


def _candidates(
    prev: list[S], sig: list[S], cat: _Safe, pg: bool, opened: bool
) -> tuple[list[_Cand], str]:
    qual = qualifier(prev)
    has_update = any(
        s.up == "UPDATE" and not (i and sig[i - 1].up == "KEY") for i, s in enumerate(sig)
    )
    clause, target = clause_at(prev, has_update)
    refs, ctes = scope_refs(sig)
    if qual is not None:
        return _qualified(qual, clause, refs, cat), "tables" if clause in TABLE_CLAUSES else "cols"
    if prev and prev[-1].kind == "w" and prev[-1].up == "AS":
        return [], "kw"
    op = expecting_operand(prev)
    if not prev:
        return _kw(_words.start_statements(pg), pg, opened), "kw"
    if not op:
        mod = prev[-1].up if prev[-1].kind == "w" else ""
        if clause == "from" and mod in _JOIN_MODS:
            return _kw(_JOIN_MODS[mod], pg, opened), "kw"
        return _kw(_words.FOLLOW.get(clause, ()), pg, opened), "kw"
    if clause in COL_CLAUSES or clause == "insert_cols":
        return _columns(clause, target, refs, ctes, cat, pg, opened, prev), "cols"
    if clause in TABLE_CLAUSES:
        return _tables(cat, ctes, opened), "tables"
    if clause == "use":
        return [_Cand(d, K.DATABASE) for d in cat.databases()], "dbs"
    if clause in ("start", "with"):
        return _kw(_words.start_statements(pg), pg, opened), "kw"
    if clause == "values":
        return _kw(_words.OPERAND_KEYWORDS, pg, opened) + _funcs(pg, opened), "cols"
    if clause == "show":
        return _kw(_SHOW, pg, opened), "kw"
    if clause == "limit":
        return [], "kw"
    if clause is None and prev[-1].kind == "w" and prev[-1].up in _AFTER_FIRST:
        return _kw(_AFTER_FIRST[prev[-1].up], pg, opened), "kw"
    return _kw((), pg, opened), "kw"


def _kw(priority: Iterable[str], pg: bool, opened: bool) -> list[_Cand]:
    if opened:
        return []
    pri = list(priority)
    out = [_Cand(w, K.KEYWORD, prio=i) for i, w in enumerate(pri)]
    seen = set(pri)
    out += [_Cand(w, K.KEYWORD, prio=1000) for w in _words.keywords(pg) if w not in seen]
    return out


def _funcs(pg: bool, opened: bool) -> list[_Cand]:
    if opened:
        return []
    return [_Cand(f, K.FUNCTION) for f in _words.functions(pg)]


def _tables(cat: _Safe, ctes: list[str], opened: bool) -> list[_Cand]:
    out = [_Cand(t, K.TABLE) for t in cat.tables()]
    out += [_Cand(c, K.TABLE, "CTE") for c in ctes]
    out += [_Cand(d, K.DATABASE) for d in cat.databases()]
    return out


def _columns(
    clause: str | None,
    target: tuple[str, ...],
    refs: list[Ref],
    ctes: list[str],
    cat: _Safe,
    pg: bool,
    opened: bool,
    prev: list[S],
) -> list[_Cand]:
    out: list[_Cand] = []
    if clause == "insert_cols":
        if target:
            db = target[-2] if len(target) > 1 else None
            out = [_Cand(c, K.COLUMN, target[-1]) for c in cat.columns(target[-1], db)]
        return out
    for r in refs:
        if r.table is None:
            continue
        for c in cat.columns(r.table, r.db):
            out.append(_Cand(c, K.COLUMN, r.table))
    for r in refs:
        if r.table is not None or r.alias:
            out.append(
                _Cand(r.name, K.TABLE, f"alias de {r.table}" if r.alias and r.table else "tabla")
            )
    out += [_Cand(c, K.TABLE, "CTE") for c in ctes]
    if not opened:
        pri = list(_words.OPERAND_KEYWORDS) + (["DISTINCT"] if clause == "select" else [])
        out += _kw(pri, pg, opened) + _funcs(pg, opened)
    return out


def _qualified(parts: list[str], clause: str | None, refs: list[Ref], cat: _Safe) -> list[_Cand]:
    if not parts or len(parts) > 2:
        return []
    table_ctx = clause in TABLE_CLAUSES
    if len(parts) == 2:
        db = cat.canon_db(parts[0]) or parts[0]
        return [_Cand(c, K.COLUMN, parts[1]) for c in cat.columns(parts[1], db)]
    name = parts[0]
    low = name.lower()
    if table_ctx:
        db = cat.canon_db(name)
        return [_Cand(t, K.TABLE, f"tabla de {db}") for t in cat.tables(db)] if db else []
    for r in refs:
        if r.alias and r.alias.lower() == low:
            return (
                [_Cand(c, K.COLUMN, r.table or "") for c in cat.columns(r.table, r.db)]
                if r.table
                else []
            )
    for r in refs:
        if r.table and not r.alias and r.table.lower() == low:
            return [_Cand(c, K.COLUMN, r.table) for c in cat.columns(r.table, r.db)]
    for r in refs:
        if r.table and r.table.lower() == low:
            return [_Cand(c, K.COLUMN, r.table) for c in cat.columns(r.table, r.db)]
    db = cat.canon_db(name)
    if db:
        return [_Cand(t, K.TABLE, f"tabla de {db}") for t in cat.tables(db)]
    if name in cat.tables() or low in {t.lower() for t in cat.tables()}:
        return [_Cand(c, K.COLUMN, name) for c in cat.columns(name)]
    return []


def _rank(
    cands: list[_Cand],
    mode: str,
    p: str,
    pg: bool,
    opened: bool,
    close_follows: bool,
    limit: int,
    rstart: int,
) -> list[Completion]:
    ranks = _KIND_RANK[mode]
    best: dict[tuple[CompletionKind, str], tuple[tuple, _Cand]] = {}
    for c in cands:
        if opened and c.kind in (K.KEYWORD, K.FUNCTION):
            continue
        cls = _match_class(c.name, p)
        if cls is None:
            continue
        key = (cls, ranks[c.kind], c.prio, len(c.name), c.name.lower(), c.name)
        k = (c.kind, c.name)
        if k not in best or key < best[k][0]:
            best[k] = (key, c)
    ordered = sorted(best.values(), key=lambda x: x[0])
    out: list[Completion] = []
    for _, c in ordered[:limit]:
        if c.kind in (K.KEYWORD, K.FUNCTION):
            ins = c.name
        else:
            ins = quote(c.name, pg, force=opened, closing=not close_follows)
        out.append(Completion(c.name, ins, c.kind, c.detail, rstart))
    return out

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Clasifica una sentencia (kind, riesgos, tablas) con el AST de sqlglot y una tabla propia.
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from functools import lru_cache

import sqlglot
from sqlglot import exp
from tdb_contracts import Risk, StatementKind

from tdb_sqlparse._lexer import Mode, Prepared, prepare, scan
from tdb_sqlparse._predicate import always_true
from tdb_sqlparse._strict import is_inert

logging.getLogger("sqlglot").setLevel(logging.CRITICAL)

MAX_PARSE_CHARS = 512_000
MAX_NESTING = 8

K = StatementKind
R = Risk
UNC = frozenset({R.UNCLASSIFIED})
WRITE = frozenset({R.WRITE})
DDL_RISKS = frozenset({R.DDL, R.WRITE})


@dataclass(frozen=True, slots=True)
class Result:
    kind: StatementKind
    risks: frozenset[Risk]
    tables: tuple[str, ...] = ()


_AST_FIRST = {
    "SELECT", "WITH", "VALUES", "TABLE", "(", "INSERT", "UPDATE", "DELETE", "MERGE", "CREATE",
    "ALTER", "DROP", "TRUNCATE", "COMMENT",
}  # fmt: skip
_MAINTENANCE = {"VACUUM", "OPTIMIZE", "REPAIR", "REINDEX", "CLUSTER", "REFRESH", "FLUSH", "CHECK"}
_TXN = {"COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE", "END", "ABORT"}
_BEGIN_SAFE = {
    "WORK", "TRANSACTION", "ISOLATION", "LEVEL", "READ", "WRITE", "ONLY", "COMMITTED",
    "UNCOMMITTED", "SERIALIZABLE", "REPEATABLE", "DEFERRABLE", "NOT", "NO", "WITH", "CONSISTENT",
    "SNAPSHOT",
}  # fmt: skip
_EXPLAIN_BODY = {
    "SELECT", "WITH", "INSERT", "UPDATE", "DELETE", "REPLACE", "TABLE", "VALUES", "MERGE",
    "CREATE", "EXECUTE", "DECLARE", "FOR",
}  # fmt: skip
_ANALYZE_BODY = {"SELECT", "UPDATE", "DELETE", "INSERT", "REPLACE", "WITH"}

_FIRST = re.compile(r"[\s(]*([A-Za-z_]+)")
_EXPLAIN_OPT = re.compile(
    r"\s*(?:(\([^)]*\))|(ANALY[SZ]E|VERBOSE|EXTENDED|PARTITIONS)\b|(FORMAT\s*=\s*\w+))", re.I
)
_SIMPLE_NAME = re.compile(r"[`\"]?[\w$]+[`\"]?(?:\.[`\"]?[\w$]+[`\"]?)?")
_LOAD_TABLE = re.compile(r"\bINTO\s+TABLE\s+((?:[`\"]?[\w$]+[`\"]?\.)?[`\"]?[\w$]+[`\"]?)", re.I)
_COMPOUND = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:DEFINER\s*=\s*\S+\s+)?(?:AGGREGATE\s+)?"
    r"(?:PROCEDURE|FUNCTION|TRIGGER|EVENT)\b",
    re.I,
)
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*|@")
_WORD_DEPTH = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*|@|[()]")

_STATEMENT_ONLY = tuple(
    getattr(exp, n)
    for n in (
        "Command",
        "Describe",
        "Show",
        "Use",
        "Set",
        "Transaction",
        "Commit",
        "Rollback",
        "Analyze",
        "Kill",
        "Copy",
        "Pragma",
    )  # fmt: skip
    if hasattr(exp, n)
)
_DDL_NODES = tuple(
    getattr(exp, n)
    for n in ("Create", "Alter", "Comment", "Grant", "Revoke", "TruncateTable")
    if hasattr(exp, n)
)
_READ_ROOTS = (exp.Select, exp.SetOperation, exp.Subquery, exp.Values)


_IMPLIED = {
    "DELETE": {R.WRITE, R.DELETE_WITHOUT_WHERE},
    "UPDATE": {R.WRITE, R.UPDATE_WITHOUT_WHERE},
    "DROP": {R.DROP, R.DDL, R.WRITE},
    "TRUNCATE": {R.TRUNCATE, R.DDL, R.WRITE},
    "CREATE": DDL_RISKS,
    "ALTER": DDL_RISKS,
    "GRANT": DDL_RISKS,
    "REVOKE": DDL_RISKS,
    "RENAME": DDL_RISKS,
    "INSERT": WRITE,
    "REPLACE": WRITE,
    "MERGE": WRITE,
    "LOAD": WRITE,
    "COPY": WRITE,
    "INTO": WRITE,
}
_IMPLIED_RE = re.compile(r"\b(" + "|".join(_IMPLIED) + r")\b", re.IGNORECASE | re.ASCII)
CACHE_MAX_CHARS = 4096


def implied_risks(raw: str) -> frozenset[Risk]:
    """Riesgos por palabra clave sin analizar nada (no puede fallar). Sobre-marca a propósito."""
    out: set[Risk] = {R.UNCLASSIFIED}
    for word in set(_IMPLIED_RE.findall(raw[: MAX_PARSE_CHARS * 4])):
        out |= _IMPLIED[word.upper()]
    return frozenset(out)


def classify(text: str, pg: bool, custom: bool = False, level: int = 0) -> Result:
    """Clasifica el texto de una sentencia. Nunca lanza: ante dudas devuelve UNCLASSIFIED.

    `level` es la anidación de partida (una sentencia preparada se analiza con 1).
    """
    try:
        if len(text) > CACHE_MAX_CHARS:
            return _classify.__wrapped__(text, pg, custom, level)
        return _classify(text, pg, custom, level)
    except Exception:  # noqa: BLE001
        return Result(K.OTHER, implied_risks(text))


KIND_ORDER = [K.SELECT, K.OTHER, K.INSERT, K.UPDATE, K.DELETE, K.DDL]
_EXEC_RE = re.compile(r"/\*M?!")


def _readings(text: str, pg: bool) -> list[tuple[Prepared, bool]]:
    """Lecturas: ejecutables desenvueltos o inertes (versión / MariaDB frente a MySQL)."""
    has_exec = not pg and _EXEC_RE.search(text) is not None
    out: list[tuple[Prepared, bool]] = []
    seen: set[tuple[str, bool, bool, bool]] = set()
    for inert in (False, True) if has_exec else (False,):
        prep = prepare(text, pg, inert=inert)
        key = (prep.clean, prep.uncertain, prep.too_deep, inert)
        if key not in seen and not (inert and prep.clean == out[0][0].clean and not out[0][1]):
            seen.add(key)
            out.append((prep, inert))
    return out


@lru_cache(maxsize=4096)
def _classify(text: str, pg: bool, custom: bool, level: int) -> Result:
    if not pg and is_inert(text):
        return Result(K.OTHER, frozenset())
    results = [
        Result(K.SELECT, frozenset())
        if inert and not prep.clean
        else _reading(prep, text, pg, custom, level)
        for prep, inert in _readings(text, pg)
    ]
    if len(results) == 1:
        return results[0]
    risks = frozenset().union(*(r.risks for r in results))
    if any(r.risks != results[0].risks for r in results):
        risks |= UNC
    kind = max((r.kind for r in results), key=KIND_ORDER.index)
    tables = tuple(sorted({t for r in results for t in r.tables}))
    return Result(kind, risks, tables)


def _reading(prep: Prepared, text: str, pg: bool, custom: bool, level: int) -> Result:
    extra = UNC if prep.uncertain else frozenset()
    clean = prep.clean
    if not clean:
        return Result(K.OTHER, implied_risks(text))
    if prep.too_deep or len(clean) > MAX_PARSE_CHARS:
        res = _fallback(clean, pg)
        return Result(res.kind, res.risks | UNC, ())
    sc = scan(clean, pg, Mode(backslash=not pg))
    pieces = [clean[s.start : s.end] for s in sc.segs]
    extra |= UNC if sc.unterminated else frozenset()
    if not pieces:
        return Result(K.OTHER, UNC)
    if len(pieces) > 1:
        if custom and _COMPOUND.match(clean) and _ends_with_end(clean, pg):
            return Result(K.DDL, DDL_RISKS | extra)
        risks, tables = set(UNC | extra), set()
        for piece in pieces:
            r = _piece(piece, pg, level)
            risks |= r.risks
            tables |= set(r.tables)
        return Result(K.OTHER, frozenset(risks), tuple(sorted(tables)))
    res = _piece(pieces[0], pg, level)
    return Result(res.kind, res.risks | extra, res.tables)


def _ends_with_end(clean: str, pg: bool) -> bool:
    words = _code_words(clean, pg)
    return bool(words) and (words[-1] == "END" or (len(words) > 1 and words[-2] == "END"))


def _code_words(piece: str, pg: bool, depth: bool = False) -> list[str]:
    """Palabras en mayúsculas del código (sin strings ni identificadores entrecomillados)."""
    spans = scan(piece, pg, Mode(backslash=not pg), split=False).spans
    chars = list(piece) if spans else None
    if chars is not None:
        for a, b, _ in spans:
            chars[a:b] = " " * (b - a)
        piece = "".join(chars)
    return [w.upper() for w in (_WORD_DEPTH if depth else _WORD).findall(piece)]


def first_word(piece: str) -> str:
    if piece.startswith("("):
        return "("
    m = _FIRST.match(piece)
    return m.group(1).upper() if m else ""


def _piece(piece: str, pg: bool, level: int) -> Result:
    if level > MAX_NESTING:
        return Result(K.OTHER, implied_risks(piece))
    first = first_word(piece)
    if first in {"CREATE", "ALTER", "DROP"} and _code_words(piece, pg)[1:2] in (["USER"], ["ROLE"]):
        return Result(K.DDL, DDL_RISKS | ({R.DROP} if first == "DROP" else frozenset()))
    if first in _AST_FIRST:
        return _ast(piece, pg, first)
    if first == "SHOW":
        return Result(K.SELECT, frozenset())
    if first in {"EXPLAIN", "DESCRIBE", "DESC"}:
        return _explain(piece, pg, level)
    if first == "ANALYZE":
        return _analyze_stmt(piece, pg, level)
    if first == "USE":
        return Result(K.OTHER, frozenset())
    if first == "SET":
        found = _code_words(piece, pg)
        if not pg and found[1:2] == ["STATEMENT"]:  # MariaDB: ejecuta lo que siga a FOR
            return Result(K.OTHER, implied_risks(piece))
        words = set(found)
        hot = words & {"GLOBAL", "PERSIST", "PERSIST_ONLY", "PASSWORD"}
        return Result(K.OTHER, WRITE if hot else frozenset())
    if first == "BEGIN":
        rest = set(_code_words(piece, pg)[1:])
        return Result(K.OTHER, frozenset() if rest <= _BEGIN_SAFE else UNC)
    if first == "START":
        words = _code_words(piece, pg)
        return Result(K.OTHER, frozenset() if words[1:2] == ["TRANSACTION"] else UNC)
    if first in _TXN:
        return Result(K.OTHER, frozenset())
    if first in _MAINTENANCE:
        return Result(K.OTHER, WRITE)
    if first in {"GRANT", "REVOKE", "RENAME"}:
        return Result(K.DDL, DDL_RISKS)
    if first == "LOAD":
        return _load(piece, pg)
    if first == "COPY":
        return _copy(piece, pg)
    if first == "REPLACE":
        return _replace(piece, pg)
    return Result(K.OTHER, UNC)


def _strip_options(rest: str) -> tuple[str, bool, bool]:
    """Quita opciones de EXPLAIN/ANALYZE en cualquier orden: (resto, analyze, hubo_format)."""
    analyze = formatted = False
    while m := _EXPLAIN_OPT.match(rest):
        if m.group(1):
            analyze |= bool(re.search(r"ANALY[SZ]E", m.group(1), re.I))
            formatted |= bool(re.search(r"FORMAT", m.group(1), re.I))
        elif m.group(2):
            analyze |= m.group(2).upper().startswith("ANALY")
        else:
            formatted = True
        rest = rest[m.end() :]
    return rest.strip(), analyze, formatted


def _explain(piece: str, pg: bool, level: int) -> Result:
    rest = piece[len(_FIRST.match(piece).group(0)) :]  # type: ignore[union-attr]
    rest, analyze, _ = _strip_options(rest)
    if not rest:
        return Result(K.OTHER, UNC)
    if analyze:
        return _piece(rest, pg, level + 1)
    body = first_word(rest)
    if body in _EXPLAIN_BODY or rest.startswith("("):
        tables = _piece(rest, pg, level + 1).tables if body in _AST_FIRST else ()
        return Result(K.SELECT, frozenset(), tables)
    if _SIMPLE_NAME.fullmatch(rest.split()[0]) and len(rest.split()) <= 2:
        return Result(K.SELECT, frozenset(), (rest.split()[0].replace("`", "").replace('"', ""),))
    return Result(K.OTHER, UNC)


def _analyze_stmt(piece: str, pg: bool, level: int) -> Result:
    rest, _, formatted = _strip_options(piece[len("ANALYZE") :])
    if first_word(rest) in _ANALYZE_BODY:
        return _piece(rest, pg, level + 1)
    if formatted:
        return Result(K.OTHER, UNC)
    return Result(K.OTHER, WRITE)


def _load(piece: str, pg: bool) -> Result:
    words = _code_words(piece, pg)
    if words[1:2] in (["DATA"], ["XML"]):
        m = _LOAD_TABLE.search(piece)
        tables = (m.group(1).replace("`", "").replace('"', ""),) if m else ()
        return Result(K.INSERT, WRITE, tables)
    return Result(K.OTHER, UNC)


def _copy(piece: str, pg: bool) -> Result:
    words = _code_words(piece, pg, depth=True)
    direction, depth = None, 0
    for w in words:
        if w == "(":
            depth += 1
        elif w == ")":
            depth -= 1
        elif depth == 0 and w in {"FROM", "TO"} and direction is None:
            direction = w
    if "PROGRAM" in words or direction != "FROM":
        return Result(K.OTHER, WRITE | UNC)
    return Result(K.INSERT, WRITE, _tables_only(piece, pg))


def _replace(piece: str, pg: bool) -> Result:
    rewritten = "INSERT" + piece[len("REPLACE") :]
    res = _ast(rewritten, pg, "INSERT")
    return Result(K.INSERT, res.risks | WRITE, res.tables)


def _tables_only(piece: str, pg: bool) -> tuple[str, ...]:
    try:
        roots = sqlglot.parse(piece, read="postgres" if pg else "mysql")
        return _tables(roots[0]) if len(roots) == 1 and roots[0] is not None else ()
    except Exception:  # noqa: BLE001
        return ()


def _fallback(piece: str, pg: bool) -> Result:
    """Sin AST confiable: riesgos implícitos por palabra clave más UNCLASSIFIED."""
    first = first_word(piece)
    words = _code_words(piece[:MAX_PARSE_CHARS], pg)
    risks = set(UNC)
    kind = K.OTHER
    if first == "INSERT":
        kind, risks = K.INSERT, risks | WRITE
    elif first == "UPDATE":
        kind = K.UPDATE
    elif first == "DELETE":
        kind = K.DELETE
    elif first in {"CREATE", "ALTER", "COMMENT"}:
        kind, risks = K.DDL, risks | DDL_RISKS
    elif first == "DROP":
        kind, risks = K.DDL, risks | DDL_RISKS | {R.DROP}
    elif first == "TRUNCATE":
        kind, risks = K.DDL, risks | DDL_RISKS | {R.TRUNCATE}
    elif first == "MERGE":
        risks |= WRITE
    for i, w in enumerate(words):
        if w == "DELETE" and not (i and words[i - 1] == "ON"):
            risks |= {R.WRITE, R.DELETE_WITHOUT_WHERE}
        elif w == "UPDATE" and not (i and words[i - 1] in {"FOR", "KEY", "DO", "ON"}):
            risks |= {R.WRITE, R.UPDATE_WITHOUT_WHERE}
        elif w in {"INSERT", "MERGE", "REPLACE"} and first != "(":
            risks.add(R.WRITE)
        elif w == "INTO" and words[i + 1 : i + 2] != ["@"]:
            risks.add(R.WRITE)
    if first == "UPDATE":
        risks |= {R.WRITE, R.UPDATE_WITHOUT_WHERE}
    if first == "DELETE":
        risks |= {R.WRITE, R.DELETE_WITHOUT_WHERE}
    if first in {"SELECT", "WITH", "VALUES", "TABLE", "("} and "FROM" in words:
        if not {"LIMIT", "FETCH", "TOP"} & set(words):
            risks.add(R.SELECT_WITHOUT_WHERE_OR_LIMIT)
    return Result(kind, frozenset(risks))


def _ast(piece: str, pg: bool, first: str) -> Result:
    try:
        roots = sqlglot.parse(piece, read="postgres" if pg else "mysql")
        res = _analyze(roots[0], pg, mysql=not pg) if len(roots) == 1 and roots[0] else None
    except Exception:  # noqa: BLE001
        res = None
    return res if res is not None else _fallback(piece, pg)


def _kind_of(node: exp.Expr) -> StatementKind:
    if isinstance(node, exp.Insert | exp.Into):
        return K.INSERT
    if isinstance(node, exp.Update):
        return K.UPDATE
    if isinstance(node, exp.Delete):
        return K.DELETE
    if isinstance(node, exp.Merge):
        return K.OTHER
    return K.DDL


def _no_effective_where(node: exp.Expr, mysql: bool) -> bool:
    where = node.args.get("where")
    return where is None or always_true(where.this, mysql)


def _analyze(root: exp.Expr, pg: bool, mysql: bool) -> Result | None:
    if not isinstance(root, (*_READ_ROOTS, exp.Insert, exp.Update, exp.Delete, exp.Merge)) and not (
        isinstance(root, (*_DDL_NODES, exp.Drop))
    ):
        return None
    risks: set[Risk] = set()
    first_write: exp.Expr | None = None

    def write(node: exp.Expr) -> None:
        nonlocal first_write
        risks.add(R.WRITE)
        if first_write is None:
            first_write = node

    for node in root.walk():
        if isinstance(node, _STATEMENT_ONLY):
            risks.add(R.UNCLASSIFIED)
        elif isinstance(node, exp.Delete | exp.Update | exp.Insert):
            if node.find_ancestor(exp.When):
                continue
            write(node)
            if isinstance(node, exp.Delete) and _no_effective_where(node, mysql):
                risks.add(R.DELETE_WITHOUT_WHERE)
            elif isinstance(node, exp.Update) and _no_effective_where(node, mysql):
                risks.add(R.UPDATE_WITHOUT_WHERE)
        elif isinstance(node, exp.Merge):
            write(node)
            _merge_risks(node, risks, mysql)
        elif isinstance(node, exp.Drop):
            if not node.find_ancestor(exp.Alter):
                write(node)
                risks |= {R.DROP, R.DDL}
        elif isinstance(node, exp.TruncateTable):
            write(node)
            risks |= {R.TRUNCATE, R.DDL}
        elif isinstance(node, _DDL_NODES):
            write(node)
            risks.add(R.DDL)
        elif isinstance(node, exp.Into):
            target = node.this
            is_var = isinstance(target, exp.Table) and isinstance(target.this, exp.Parameter)
            if not is_var:
                write(node)
    if isinstance(root, _READ_ROOTS):
        if _unbounded(root, mysql):
            risks.add(R.SELECT_WITHOUT_WHERE_OR_LIMIT)
        kind = K.SELECT if first_write is None else _kind_of(first_write)
    else:
        kind = _kind_of(root)
    return Result(kind, frozenset(risks), _tables(root))


def _merge_risks(node: exp.Merge, risks: set[Risk], mysql: bool) -> None:
    on = node.args.get("on")
    if on is None or not always_true(on, mysql):
        return
    for when in node.find_all(exp.When):
        then = when.args.get("then")
        if isinstance(then, exp.Update):
            risks.add(R.UPDATE_WITHOUT_WHERE)
        elif isinstance(then, exp.Var) and then.name.upper() == "DELETE":
            risks.add(R.DELETE_WITHOUT_WHERE)


def _limited(node: exp.Expr) -> bool:
    limit = node.args.get("limit")
    if limit is None:
        return False
    if isinstance(limit, exp.Fetch):
        return limit.args.get("count") is not None
    value = limit.args.get("expression")
    if value is None or isinstance(value, exp.Null):
        return False
    return not (isinstance(value, exp.Var) and value.name.upper() == "ALL")


def _unbounded(node: exp.Expr, mysql: bool) -> bool:
    if isinstance(node, exp.Subquery):
        return not _limited(node) and _unbounded(node.this, mysql)
    if isinstance(node, exp.SetOperation):
        return not _limited(node) and (
            _unbounded(node.this, mysql) or _unbounded(node.expression, mysql)
        )
    if isinstance(node, exp.Select):
        source = node.args.get("from_")
        if source is None:
            return False
        table = source.this
        if isinstance(table, exp.Table) and table.name.upper() == "DUAL" and not table.db:
            return False
        return not _limited(node) and _no_effective_where(node, mysql)
    return False


def _tables(root: exp.Expr) -> tuple[str, ...]:
    ctes = {c.alias.lower() for c in root.find_all(exp.CTE) if c.alias}
    names: set[str] = set()
    for t in root.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier) or not t.name or "\x00" in t.name:
            continue
        if t.name.lower() in ctes and not t.db:
            continue
        parts = [p for p in (t.catalog, t.db, t.name) if p]
        names.add(".".join(parts))
    return tuple(sorted(n for n in names if "\x00" not in n))

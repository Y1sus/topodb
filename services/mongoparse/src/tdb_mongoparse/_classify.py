# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Clasificación de una sentencia mongosh ya parseada: kind, riesgos y colecciones (falla cerrado).
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from tdb_contracts import Risk, StatementKind

from tdb_mongoparse._values import UNDEFINED, Helper, ParseError, parse_statement

_MISSING = object()
CODE_KEYS = frozenset({"$where", "$function", "$accumulator", "__proto__"})
FILTER_OPS = frozenset({"$expr", "$text", "$comment", "$where"})
CURSOR_MODS = frozenset(
    {
        "sort",
        "limit",
        "skip",
        "projection",
        "project",
        "hint",
        "collation",
        "maxTimeMS",
        "batchSize",
        "comment",
        "allowDiskUse",
        "pretty",
        "min",
        "max",
    }
)
CURSOR_END = frozenset({"toArray", "count", "size", "itcount", "explain"})
RUN_READ = frozenset(
    {
        "ping",
        "listCollections",
        "listDatabases",
        "dbStats",
        "collStats",
        "count",
        "find",
        "aggregate",
    }
)
_WRITE = (Risk.WRITE,)
_DDL = (Risk.DDL, Risk.WRITE)
_DROP = (Risk.DROP, Risk.DDL, Risk.WRITE)


@dataclass
class Ctx:
    kind: StatementKind = StatementKind.OTHER
    risks: set[Risk] = field(default_factory=set)
    tables: set[str] = field(default_factory=set)
    unclassified: bool = False

    def fail(self) -> None:
        self.unclassified = True

    def set(self, kind: StatementKind, *risks: Risk) -> None:
        self.kind = kind
        self.risks.update(risks)


def _qualify(db: str | None, name: str) -> str:
    return f"{db}.{name}" if db else name


def _is_num(v: Any) -> bool:
    if isinstance(v, bool):
        return False
    return isinstance(v, (int, float)) or (
        isinstance(v, Helper)
        and v.name in ("NumberInt", "NumberLong")
        and len(v.args) == 1
        and _is_num(v.args[0])
    )


def _num(v: Any) -> float:
    if isinstance(v, Helper):
        return _num(v.args[0])
    return float(v)


def _truthy_literal(v: Any) -> bool:
    """Constante verdadera en MQL: true, número no cero (NaN cuenta), string, array, objeto."""
    if v is True:
        return True
    if isinstance(v, bool) or v is None or v is UNDEFINED:
        return False
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, Helper):
        return _num(v.args[0]) != 0 if _is_num(v) else v.name != "MinKey"
    if isinstance(v, str):
        return not v.startswith("$") or (v.startswith("$$") and v != "$$REMOVE")
    if isinstance(v, list):
        return True
    if isinstance(v, dict):
        if len(v) == 1 and "$literal" in v:
            return _truthy_literal(v["$literal"])
        return not any(k.startswith("$") for k in v)
    return False


def always_true(f: Any) -> bool:
    """Filtro vacío o claramente verdadero para todo documento (`{}`, `$expr: true`, `$or:[{}]`)."""
    if f is None or f is UNDEFINED:
        return True
    if not isinstance(f, dict):
        return False
    for key, v in f.items():
        if key == "$comment":
            ok = True
        elif key == "$expr":
            ok = _truthy_literal(v)
        elif key == "$and":
            ok = isinstance(v, list) and bool(v) and all(always_true(e) for e in v)
        elif key == "$or":
            ok = isinstance(v, list) and any(always_true(e) for e in v)
        else:
            ok = False
        if not ok:
            return False
    return True


def _walk(v: Any):
    stack = [v]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            for k, y in x.items():
                yield k, y
                stack.append(y)
        elif isinstance(x, list):
            stack.extend(x)
        elif isinstance(x, Helper):
            stack.extend(x.args)


def _scan_args(args: list[Any], ctx: Ctx) -> None:
    """Código en el servidor (`$where`, `$function`, `$accumulator`) no es clasificable."""
    for k, _ in _walk(args):
        if k in CODE_KEYS:
            ctx.fail()
            return


def _check_filter(f: Any, ctx: Ctx) -> None:
    """Operadores de filtro desconocidos o `$and/$or/$nor` mal formados fallan cerrado."""
    stack = [f]
    while stack:
        x = stack.pop()
        if not isinstance(x, dict):
            continue
        for k, v in x.items():
            if k in ("$and", "$or", "$nor"):
                if not isinstance(v, list) or not v or not all(isinstance(e, dict) for e in v):
                    ctx.fail()
                    return
                stack.extend(v)
            elif k.startswith("$") and k not in FILTER_OPS:
                ctx.fail()
                return


def _filter(args: list[Any], idx: int, ctx: Ctx) -> bool:
    """True si el filtro `idx` es vacío o siempre verdadero. No-objeto: falla y sobre-marca."""
    f = args[idx] if idx < len(args) else None
    if f is not None and f is not UNDEFINED and not isinstance(f, dict):
        ctx.fail()
        return True
    _check_filter(f, ctx)
    return always_true(f)


def _arity(args: list[Any], lo: int, hi: int, ctx: Ctx) -> None:
    if not lo <= len(args) <= hi:
        ctx.fail()


def _shape(args: list[Any], idx: int, ctx: Ctx, *types: type) -> None:
    if idx < len(args) and args[idx] is not None and not isinstance(args[idx], types):
        ctx.fail()


def _is_pipeline(v: Any) -> bool:
    return isinstance(v, list) and all(
        isinstance(s, dict) and len(s) == 1 and next(iter(s)).startswith("$") for s in v
    )


def _out_targets(args: Any, db: str | None) -> tuple[bool, list[str], bool]:
    """(hay $out o $merge, colecciones destino, destino ilegible) en los argumentos."""
    found, bad = False, False
    tables: list[str] = []
    for k, v in _walk(args):
        if k not in ("$out", "$merge"):
            continue
        found = True
        target = v.get("into") if k == "$merge" and isinstance(v, dict) else v
        if isinstance(target, str) and target:
            tables.append(_qualify(db, target))
        elif (
            isinstance(target, dict)
            and isinstance(target.get("coll"), str)
            and isinstance(target.get("db"), str)
        ):
            tables.append(_qualify(target["db"], target["coll"]))
        elif isinstance(target, dict) and isinstance(target.get("coll"), str) and k == "$out":
            tables.append(_qualify(db, target["coll"]))
        else:
            bad = True
    return found, tables, bad


def _cursor(rest: list[tuple[str, Any]], ctx: Ctx) -> bool:
    """Valida `.sort().limit()...` tras find/aggregate. Devuelve True si queda acotado por limit."""
    limited = False
    i = 0
    while i < len(rest):
        if i + 1 >= len(rest) or rest[i][0] != "m" or rest[i + 1][0] != "c":
            ctx.fail()
            return limited
        name, cargs = rest[i][1], rest[i + 1][1]
        _scan_args(cargs, ctx)
        i += 2
        if name == "limit":
            n = _num(cargs[0]) if len(cargs) == 1 and _is_num(cargs[0]) else math.nan
            if math.isfinite(n) and n == int(n):
                limited = n != 0
            else:
                ctx.fail()
                limited = False
        elif name in ("skip", "batchSize", "maxTimeMS"):
            if len(cargs) != 1 or not _is_num(cargs[0]):
                ctx.fail()
        elif name in ("sort", "projection", "project", "collation", "min", "max"):
            if len(cargs) != 1 or not isinstance(cargs[0], dict):
                ctx.fail()
        elif name in CURSOR_MODS or name in CURSOR_END:
            if len(cargs) > 1:
                ctx.fail()
        else:
            ctx.fail()
            return limited
        if name in CURSOR_END and i < len(rest):
            ctx.fail()
            return limited
    return limited


def _no_rest(rest: list[tuple[str, Any]], ctx: Ctx) -> None:
    if rest:
        ctx.fail()


def _find(args: list[Any], ctx: Ctx, rest: list[tuple[str, Any]], table: str, db: str | None):
    ctx.set(StatementKind.SELECT)
    _arity(args, 0, 2, ctx)
    _shape(args, 1, ctx, dict)
    empty = _filter(args, 0, ctx)
    if not _cursor(rest, ctx) and empty:
        ctx.risks.add(Risk.SELECT_WITHOUT_WHERE_OR_LIMIT)


def _read(lo: int, hi: int):
    def handler(args, ctx, rest, table, db):
        ctx.set(StatementKind.SELECT)
        _arity(args, lo, hi, ctx)
        if args and not isinstance(args[0], (dict, type(None), str)):
            ctx.fail()
        _check_filter(args[0] if args else None, ctx)
        _no_rest(rest, ctx)

    return handler


def _distinct(args, ctx, rest, table, db):
    ctx.set(StatementKind.SELECT)
    _arity(args, 1, 3, ctx)
    if not args or not isinstance(args[0], str):
        ctx.fail()
    _shape(args, 1, ctx, dict)
    _check_filter(args[1] if len(args) > 1 else None, ctx)
    _no_rest(rest, ctx)


def _aggregate(args, ctx, rest, table, db):
    ctx.set(StatementKind.SELECT)
    _arity(args, 1, 2, ctx)
    if not args or not _is_pipeline(args[0]):
        ctx.fail()
    _shape(args, 1, ctx, dict)
    found, targets, bad = _out_targets(args, db)
    if found:
        ctx.kind = StatementKind.OTHER
        ctx.risks.update(_DDL)
        ctx.tables.update(targets)
        if bad:
            ctx.fail()
    _cursor(rest, ctx)


def _explain(args, ctx, rest, table, db):
    ctx.set(StatementKind.SELECT)
    _arity(args, 0, 1, ctx)
    inner = {"find": _find, "aggregate": _aggregate, "count": _read(0, 2), "distinct": _distinct}
    if len(rest) < 2 or rest[0][0] != "m" or rest[1][0] != "c" or rest[0][1] not in inner:
        ctx.fail()
        return
    iargs = rest[1][1]
    _scan_args(iargs, ctx)
    inner[rest[0][1]](iargs, ctx, rest[2:], table, db)


def _insert(many: bool):
    def handler(args, ctx, rest, table, db):
        ctx.set(StatementKind.INSERT, *_WRITE)
        _arity(args, 1, 2, ctx)
        if not args or not (
            isinstance(args[0], list) and all(isinstance(d, dict) for d in args[0])
            if many
            else isinstance(args[0], dict)
        ):
            ctx.fail()
        _shape(args, 1, ctx, dict)
        _no_rest(rest, ctx)

    return handler


def _update(second: type | tuple[type, ...]):
    def handler(args, ctx, rest, table, db):
        ctx.set(StatementKind.UPDATE, *_WRITE)
        _arity(args, 2, 3, ctx)
        if len(args) < 2 or not isinstance(args[1], second):
            ctx.fail()
        if _filter(args, 0, ctx):
            ctx.risks.add(Risk.UPDATE_WITHOUT_WHERE)
        _shape(args, 2, ctx, dict)
        _no_rest(rest, ctx)

    return handler


def _delete(args, ctx, rest, table, db):
    ctx.set(StatementKind.DELETE, *_WRITE)
    _arity(args, 0, 2, ctx)
    if _filter(args, 0, ctx):
        ctx.risks.add(Risk.DELETE_WITHOUT_WHERE)
    _no_rest(rest, ctx)


_BULK_OPS = {
    "insertOne": "insert",
    "updateOne": "update",
    "updateMany": "update",
    "replaceOne": "update",
    "deleteOne": "delete",
    "deleteMany": "delete",
}


def _bulk(args, ctx, rest, table, db):
    ctx.set(StatementKind.UPDATE, *_WRITE)
    _arity(args, 1, 2, ctx)
    _shape(args, 1, ctx, dict)
    ops = args[0] if args else None
    if not isinstance(ops, list):
        ctx.fail()
        ops = []
    for op in ops:
        if not isinstance(op, dict) or len(op) != 1 or next(iter(op)) not in _BULK_OPS:
            ctx.fail()
            continue
        name, body = next(iter(op.items()))
        if not isinstance(body, dict):
            ctx.fail()
            continue
        sub = _BULK_OPS[name]
        if sub == "insert":
            continue
        empty = _filter([body.get("filter")], 0, ctx)
        if sub == "update" and empty:
            ctx.risks.add(Risk.UPDATE_WITHOUT_WHERE)
        elif sub == "delete" and empty:
            ctx.risks.add(Risk.DELETE_WITHOUT_WHERE)
    _no_rest(rest, ctx)


def _ddl(lo: int, hi: int, *risks: Risk):
    def handler(args, ctx, rest, table, db):
        ctx.set(StatementKind.DDL, *risks)
        _arity(args, lo, hi, ctx)
        _no_rest(rest, ctx)

    return handler


def _rename(args, ctx, rest, table, db):
    ctx.set(StatementKind.DDL, *_DDL)
    _arity(args, 1, 2, ctx)
    if args and isinstance(args[0], str) and args[0]:
        ctx.tables.add(_qualify(db, args[0]))
    else:
        ctx.fail()
    if len(args) > 1 and args[1] is not False and args[1] is not None:
        ctx.risks.update(_DROP)
    _no_rest(rest, ctx)


COLLECTION_METHODS = {
    "find": _find,
    "findOne": _read(0, 3),
    "count": _read(0, 2),
    "countDocuments": _read(0, 2),
    "estimatedDocumentCount": _read(0, 1),
    "distinct": _distinct,
    "aggregate": _aggregate,
    "getIndexes": _read(0, 0),
    "stats": _read(0, 1),
    "explain": _explain,
    "insertOne": _insert(False),
    "insertMany": _insert(True),
    "updateOne": _update((dict, list)),
    "updateMany": _update((dict, list)),
    "replaceOne": _update(dict),
    "findOneAndUpdate": _update((dict, list)),
    "findOneAndReplace": _update(dict),
    "bulkWrite": _bulk,
    "deleteOne": _delete,
    "deleteMany": _delete,
    "findOneAndDelete": _delete,
    "remove": _delete,
    "drop": _ddl(0, 1, *_DROP),
    "dropIndex": _ddl(1, 1, *_DROP),
    "dropIndexes": _ddl(0, 1, *_DROP),
    "createIndex": _ddl(1, 2, *_DDL),
    "createIndexes": _ddl(1, 2, *_DDL),
    "renameCollection": _rename,
    "collMod": _ddl(0, 1, *_DDL),
    "convertToCapped": _ddl(1, 1, *_DDL),
}


def _run_command(name: str, args, ctx: Ctx, db: str | None) -> None:
    _arity(args, 1, 2, ctx)
    doc = args[0] if args else None
    if isinstance(doc, str):
        doc = {doc: 1}
    if not isinstance(doc, dict) or not doc or any(k.isdigit() for k in doc):
        ctx.fail()
        return
    command = next(iter(doc))
    if command not in RUN_READ:
        ctx.fail()
        return
    ctx.set(StatementKind.SELECT)
    target = doc[command]
    if (
        isinstance(target, str)
        and target
        and command in ("count", "find", "aggregate", "collStats")
    ):
        ctx.tables.add(_qualify(db, target))
    elif command in ("count", "find", "collStats") or (command == "aggregate" and target != 1):
        ctx.fail()
    if command == "find":
        flt = doc.get("filter")
        if flt is not None and not isinstance(flt, dict):
            ctx.fail()
        _check_filter(flt, ctx)
        limit = doc.get("limit")
        if always_true(flt) and not (
            _is_num(limit) and math.isfinite(_num(limit)) and _num(limit) != 0
        ):
            ctx.risks.add(Risk.SELECT_WITHOUT_WHERE_OR_LIMIT)
    elif command == "aggregate":
        if not _is_pipeline(doc.get("pipeline")):
            ctx.fail()
        found, targets, bad = _out_targets(doc, db)
        if found:
            ctx.kind = StatementKind.OTHER
            ctx.risks.update(_DDL)
            ctx.tables.update(targets)
            if bad:
                ctx.fail()


def _db_method(name: str, args, ctx: Ctx, db: str | None, rest) -> None:
    _no_rest(rest, ctx)
    if name == "runCommand":
        _run_command(name, args, ctx, db)
    elif name == "adminCommand":
        _run_command(name, args, ctx, "admin")
    elif name == "dropDatabase":
        ctx.set(StatementKind.DDL, *_DROP)
        _arity(args, 0, 1, ctx)
    elif name in ("createCollection", "createView"):
        ctx.set(StatementKind.DDL, *_DDL)
        if args and isinstance(args[0], str) and args[0]:
            ctx.tables.add(_qualify(db, args[0]))
        else:
            ctx.fail()
    elif name in ("getCollectionNames", "getCollectionInfos", "stats"):
        ctx.set(StatementKind.SELECT)
        _arity(args, 0, 2, ctx)
    else:
        ctx.fail()


def _interpret(ops: list[tuple[str, Any]], ctx: Ctx) -> None:
    db: str | None = None
    coll: list[str] | None = None
    i = 0
    n = len(ops)
    while i < n:
        kind, name = ops[i]
        if kind != "m":
            ctx.fail()
            return
        call = ops[i + 1][1] if i + 1 < n and ops[i + 1][0] == "c" else None
        if call is None:
            if coll is None:
                coll = [name]
            else:
                coll.append(name)
            i += 1
            continue
        i += 2
        _scan_args(call, ctx)
        rest = ops[i:]
        if coll is None:
            if name == "getSiblingDB":
                if len(call) == 1 and isinstance(call[0], str) and call[0]:
                    db = call[0]
                    continue
                ctx.fail()
                return
            if name == "getCollection":
                if len(call) == 1 and isinstance(call[0], str) and call[0]:
                    coll = [call[0]]
                    continue
                ctx.fail()
                return
            _db_method(name, call, ctx, db, rest)
            return
        table = _qualify(db, ".".join(coll))
        ctx.tables.add(table)
        handler = COLLECTION_METHODS.get(name)
        if handler is None:
            ctx.fail()
            return
        handler(call, ctx, rest, table, db)
        return
    ctx.fail()


@dataclass(frozen=True, slots=True)
class Result:
    kind: StatementKind
    risks: frozenset[Risk]
    tables: tuple[str, ...]


_UNICODE_ESC = re.compile(r"\\u\{([0-9a-fA-F]{1,6})\}|\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})")
_IMPLIED = [
    (re.compile(p), r)
    for p, r in (
        (r"delete|remove", (Risk.DELETE_WITHOUT_WHERE, Risk.WRITE)),
        (r"update|replace|bulkwrite|findandmodify|save", (Risk.UPDATE_WITHOUT_WHERE, Risk.WRITE)),
        (r"insert|mapreduce|compact|shutdown|setparameter|fsync|killop", _WRITE),
        (r"drop", _DROP),
        (r"create|rename|collmod|convertto|ensureindex|reindex|shard|\$out|\$merge", _DDL),
        (r"eval|(?<!\$)function|=>|require|load\s*\(", _WRITE),
    )
]


def _decode_escape(m: re.Match[str]) -> str:
    code = int(next(g for g in m.groups() if g), 16)
    return chr(code) if code <= 0x10FFFF else ""


def implied_risks(text: str) -> frozenset[Risk]:
    """Riesgos por palabra clave, sin análisis: sobre-marca si no se pudo clasificar."""
    low = _UNICODE_ESC.sub(_decode_escape, text).lower()
    out: set[Risk] = set()
    for rx, risks in _IMPLIED:
        if rx.search(low):
            out.update(risks)
    return frozenset(out)


def classify(text: str) -> Result:
    """Clasifica una sentencia; si falla suma UNCLASSIFIED y los riesgos por palabra clave."""
    ctx = Ctx()
    try:
        head, payload = parse_statement(text)
        if head == "show":
            if payload in ("dbs", "databases", "collections", "tables"):
                ctx.set(StatementKind.SELECT)
            else:
                ctx.fail()
        elif head == "db":
            _interpret(payload, ctx)
        else:
            ctx.fail()
    except (ParseError, RecursionError):
        ctx = Ctx(unclassified=True)
    risks = set(ctx.risks)
    kind = ctx.kind
    if ctx.unclassified:
        risks.add(Risk.UNCLASSIFIED)
        risks |= implied_risks(text)
        if kind is StatementKind.SELECT:
            kind = StatementKind.OTHER
    return Result(kind, frozenset(risks), tuple(sorted(ctx.tables)))

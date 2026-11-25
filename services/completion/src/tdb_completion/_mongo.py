# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Autocompletado de MongoDB (estilo mongosh): escáner, posición en la cadena db.* y roles de objeto.
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from tdb_completion import _mongo_words as W
from tdb_completion._types import Completion, CompletionKind

if TYPE_CHECKING:
    from tdb_completion._complete import _Safe

K = CompletionKind
_WORD = re.compile(r"[\w$]+")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PATH = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_OPEN = {"(": ")", "[": "]", "{": "}"}
_CLOSE = {v: k for k, v in _OPEN.items()}
_REGEX_AFTER = frozenset("(,:[{")
_NL = "\n\r  "

# (tipo de llamada, método) -> {índice de argumento: {apertura: rol}}
_OBJ_FILTER = {0: {"{": "filter"}}
CALL_ARGS: dict[tuple[str, str], dict[int, dict[str, str]]] = {
    ("coll", "find"): {0: {"{": "filter"}, 1: {"{": "fields"}},
    ("coll", "findOne"): {0: {"{": "filter"}, 1: {"{": "fields"}},
    ("coll", "count"): _OBJ_FILTER,
    ("coll", "countDocuments"): _OBJ_FILTER,
    ("coll", "distinct"): {1: {"{": "filter"}},
    ("coll", "deleteOne"): _OBJ_FILTER,
    ("coll", "deleteMany"): _OBJ_FILTER,
    ("coll", "findOneAndDelete"): _OBJ_FILTER,
    ("coll", "replaceOne"): {0: {"{": "filter"}, 1: {"{": "fields"}},
    ("coll", "updateOne"): {0: {"{": "filter"}, 1: {"{": "update", "[": "pipeline"}},
    ("coll", "updateMany"): {0: {"{": "filter"}, 1: {"{": "update", "[": "pipeline"}},
    ("coll", "findOneAndUpdate"): {0: {"{": "filter"}, 1: {"{": "update", "[": "pipeline"}},
    ("coll", "findOneAndReplace"): {0: {"{": "filter"}, 1: {"{": "fields"}},
    ("coll", "insertOne"): {0: {"{": "fields"}},
    ("coll", "insertMany"): {0: {"[": "docs"}},
    ("coll", "createIndex"): {0: {"{": "fields"}},
    ("coll", "aggregate"): {0: {"[": "pipeline"}},
    ("cursor", "sort"): {0: {"{": "fields"}},
    ("cursor", "projection"): {0: {"{": "fields"}},
    ("cursor", "project"): {0: {"{": "fields"}},
    ("cursor", "hint"): {0: {"{": "fields"}},
}
_STAGE_BODY = {
    "$match": "filter",
    "$sort": "fields",
    "$project": "pfields",
    "$addFields": "pfields",
    "$set": "pfields",
    "$group": "group",
    "$lookup": "lookup",
    "$facet": "facet",
}
_ELEM_OBJ = {"pipeline": "stage", "filters": "filter", "docs": "fields", "exprlist": "expr"}
_KEY_OPS = {
    "filter": (W.FILTER_TOP, "operador de consulta"),
    "fieldops": (W.FIELD_OPS, "operador de consulta"),
    "elem": (W.ELEM_OPS, "operador de consulta"),
    "update": (W.UPDATE_OPS, "operador de actualización"),
    "stage": (W.STAGES, "etapa de agregación"),
    "accum": (W.ACCUMULATORS, "acumulador"),
    "expr": (W.EXPR_OPS, "operador de agregación"),
    "lookup": (W.LOOKUP_KEYS, "opción de $lookup"),
    "group": (("_id",), "clave de $group"),
}
_FIELD_ROLES = frozenset({"filter", "fields", "pfields"})


@dataclass(slots=True)
class Tok:
    kind: str  # w palabra, s string, r regex, p puntuación u operador
    val: str
    start: int
    end: int


@dataclass(slots=True)
class Frame:
    ch: str
    open: int  # índice del token de apertura en `toks`
    pcommas: int  # comas del marco padre al abrir este
    commas: int = 0
    role: tuple | None = field(default=None)


def _lex(text: str) -> tuple[list[Tok], list[Frame], bool] | None:
    """Tokens de la sentencia bajo el cursor (el texto termina en el cursor) y paréntesis abiertos.
    `pending` es verdadero si un salto de línea a profundidad 0 abre sentencia nueva. None si
    el cursor cae en un string, comentario o regex, o si los paréntesis no cuadran."""
    toks: list[Tok] = []
    frames: list[Frame] = []
    n, i, pending = len(text), 0, False

    def push(t: Tok) -> None:
        nonlocal pending
        if pending and not frames and not (t.kind == "p" and t.val in ".(["):
            toks.clear()
        pending = False
        toks.append(t)

    while i < n:
        c = text[i]
        if c in _NL:
            if not frames and toks:
                last = toks[-1]
                pending = not (last.kind == "p" and last.val not in ")]}")
            i += 1
        elif c.isspace() or c == "\ufeff":
            i += 1
        elif c == "/" and text.startswith("//", i):
            j = next((k for k in range(i, n) if text[k] in _NL), -1)
            if j < 0:
                return None
            i = j
        elif c == "/" and text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                return None
            i = j + 2
        elif c in "'\"`":
            j, closed = i + 1, False
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == c:
                    closed = True
                    break
                if text[j] in _NL and c != "`":
                    break
                j += 1
            if j >= n and not closed:
                return None
            end = j + 1 if closed else j
            push(Tok("s", text[i:end], i, end))
            i = end
        elif c == "/" and (not toks or (toks[-1].kind == "p" and toks[-1].val in _REGEX_AFTER)):
            j, cls = i + 1, False
            while j < n and text[j] not in _NL:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "[":
                    cls = True
                elif text[j] == "]":
                    cls = False
                elif text[j] == "/" and not cls:
                    break
                j += 1
            if j >= n:
                return None
            if text[j] == "/":
                j += 1
                while j < n and text[j].isalpha():
                    j += 1
                push(Tok("r", text[i:j], i, j))
                i = j
            else:
                push(Tok("p", c, i, i + 1))
                i += 1
        elif m := _WORD.match(text, i):
            push(Tok("w", m.group(), i, m.end()))
            i = m.end()
        else:
            if c == ";" and not frames:
                toks.clear()
                pending = False
            elif c in _OPEN:
                push(Tok("p", c, i, i + 1))
                frames.append(Frame(c, len(toks) - 1, frames[-1].commas if frames else 0))
            elif c in _CLOSE:
                if not frames or frames[-1].ch != _CLOSE[c]:
                    return None
                frames.pop()
                push(Tok("p", c, i, i + 1))
            else:
                if c == "," and frames:
                    frames[-1].commas += 1
                push(Tok("p", c, i, i + 1))
            i += 1
    return toks, frames, pending


Step = tuple[str, object]


def _steps(toks: list[Tok]) -> list[Step] | None:
    """Accesos y llamadas de una cadena `.a.b(...)["c"]` ya balanceada; None si no es válida."""
    out: list[Step] = []
    i, n = 0, len(toks)
    while i < n:
        t = toks[i]
        if t.kind == "p" and t.val == "." and i + 1 < n and toks[i + 1].kind == "w":
            if not _IDENT.fullmatch(toks[i + 1].val):
                return None
            out.append(("a", toks[i + 1].val))
            i += 2
        elif t.kind == "p" and t.val == "[":
            if i + 2 < n and toks[i + 1].kind == "s" and toks[i + 2].val == "]":
                name = _string(toks[i + 1])
                if name is None:
                    return None
                out.append(("a", name))
                i += 3
            else:
                return None
        elif t.kind == "p" and t.val == "(":
            depth, j = 0, i
            while j < n:
                if toks[j].kind == "p" and toks[j].val in _OPEN:
                    depth += 1
                elif toks[j].kind == "p" and toks[j].val in _CLOSE:
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= n:
                return None
            out.append(("c", toks[i + 1 : j]))
            i = j + 1
        else:
            return None
    return out


def _string(t: Tok) -> str | None:
    if t.kind != "s" or "\\" in t.val or t.val[0] == "`" or t.val[-1] != t.val[0] or len(t.val) < 2:
        return None
    return t.val[1:-1]


def _str_arg(args: object) -> str | None:
    return _string(args[0]) if isinstance(args, list) and len(args) == 1 else None


def _position(steps: list[Step]) -> tuple | None:
    """Dónde cae el siguiente `.`: ('db', base), ('coll', base, col), ('explain', base, col) o
    ('cursor', base, col, método, con_explain, encadenados)."""
    n, i, db = len(steps), 0, None
    while True:
        if i == n:
            return ("db", db)
        if steps[i][0] != "a":
            return None
        j = i
        while j < n and steps[j][0] == "a":
            j += 1
        names = [str(s[1]) for s in steps[i:j]]
        if j == n:
            return ("coll", db, ".".join(names))
        method, prefix, args = names[-1], names[:-1], steps[j][1]
        if not prefix and method == "getSiblingDB":
            name = _str_arg(args)
            if name is None:
                return None
            db, i = name, j + 1
            continue
        if not prefix and method == "getCollection":
            coll = _str_arg(args)
            if coll is None:
                return None
            k = j + 1
            if k == n:
                return ("coll", db, coll)
            m = k
            while m < n and steps[m][0] == "a":
                m += 1
            if m == k:
                return None
            names2 = [str(s[1]) for s in steps[k:m]]
            if m == n:
                return ("coll", db, ".".join([coll, *names2]))
            return _after_call(db, ".".join([coll, *names2[:-1]]), names2[-1], steps, m + 1)
        return _after_call(db, ".".join(prefix) or None, method, steps, j + 1)


def _after_call(db: str | None, coll: str | None, method: str, steps: list[Step], k: int):
    n, expl = len(steps), False
    if coll is not None and method == "explain":
        expl = True
        if k == n:
            return ("explain", db, coll)
        if k + 1 < n and steps[k][0] == "a" and steps[k + 1][0] == "c":
            method, k = str(steps[k][1]), k + 2
        else:
            return None
    chain: list[str] = []
    while k < n:
        if k + 1 < n and steps[k][0] == "a" and steps[k + 1][0] == "c":
            chain.append(str(steps[k][1]))
            k += 2
        else:
            return None
    return ("cursor", db, coll, method, expl, tuple(chain))


def _cursor_names(pos: tuple) -> tuple[str, ...]:
    _, _, coll, method, expl, chain = pos
    if coll is None or any(c in W.CURSOR_TERMINALS for c in chain):
        return ()
    names = {"find": W.CURSOR_FIND, "aggregate": W.CURSOR_AGGREGATE}.get(method, ())
    return tuple(x for x in names if not (expl and x in W.CURSOR_EXPLAIN_BANNED))


def _key_token(toks: list[Tok], open_idx: int) -> str | None:
    """Clave del valor que abre en `open_idx`: `<clave> : {`."""
    if open_idx >= 2 and toks[open_idx - 1].val == ":" and toks[open_idx - 1].kind == "p":
        t = toks[open_idx - 2]
        if t.kind == "w":
            return t.val
        if t.kind == "s":
            return _string(t)
    return None


def _prev_is(toks: list[Tok], idx: int, *vals: str) -> bool:
    return idx >= 1 and toks[idx - 1].kind == "p" and toks[idx - 1].val in vals


def _child_role(parent: Frame, pr: tuple, child: Frame, toks: list[Tok]) -> tuple | None:
    name, ctx = pr
    ch = child.ch
    if ch == "(":
        return None
    if parent.ch == "(":
        _, kind, method = name.split(":", 2)
        arg = CALL_ARGS.get((kind, method), {}).get(child.pcommas, {}).get(ch)
        return (arg, ctx) if arg else None
    if parent.ch == "[":
        if not _prev_is(toks, child.open, "[", ","):
            return None
        if ch == "{":
            r = _ELEM_OBJ.get(name)
            return (r, ctx) if r else None
        return ("exprlist", ctx) if ch == "[" and name == "exprlist" else None
    key = _key_token(toks, child.open)
    if key is None:
        return None
    role = _value_role(name, key, ch)
    return (role, ctx) if role else None


def _value_role(name: str, key: str, ch: str) -> str | None:
    if name == "filter":
        if key in ("$and", "$or", "$nor"):
            return "filters" if ch == "[" else None
        if key == "$expr":
            return "expr" if ch == "{" else None
        return "fieldops" if ch == "{" and not key.startswith("$") else None
    if name in ("fieldops", "elem"):
        if key == "$elemMatch" and ch == "{":
            return "elem"
        return "fieldops" if key == "$not" and ch == "{" else None
    if name == "update":
        return "fields" if ch == "{" and key in W.UPDATE_OPS else None
    if name == "stage":
        return _STAGE_BODY.get(key) if ch == "{" else None
    if name in ("pfields", "accum", "expr"):
        return "expr" if ch == "{" else "exprlist"
    if name == "group":
        if ch != "{":
            return None
        return "expr" if key == "_id" else "accum"
    if name in ("lookup", "facet"):
        return "pipeline" if ch == "[" and (name == "facet" or key == "pipeline") else None
    return None


def _resolve_roles(toks: list[Tok], frames: list[Frame]) -> None:
    """Rellena `frame.role` de afuera hacia adentro; None si el rol no se conoce."""
    if not frames:
        return
    first = frames[0]
    if (
        first.ch == "("
        and first.open >= 2
        and toks[0].val == "db"
        and toks[first.open - 1].kind == "w"
    ):
        if toks[first.open - 2].val == ".":
            steps = _steps(toks[1 : first.open - 2])
            pos = _position(steps) if steps is not None else None
            if pos and pos[0] in ("coll", "explain") and pos[2]:
                first.role = (f"call:coll:{toks[first.open - 1].val}", (pos[1], pos[2]))
            elif pos and pos[0] == "cursor" and pos[2] and pos[3] == "find":
                first.role = (f"call:cursor:{toks[first.open - 1].val}", (pos[1], pos[2]))
    for prev, cur in zip(frames, frames[1:], strict=False):
        if prev.role is not None:
            cur.role = _child_role(prev, prev.role, cur, toks)


def _fields(cat: _Safe, ctx: tuple) -> list[str]:
    db, coll = ctx
    return cat.columns(coll, db) if coll else []


def _quote_key(name: str) -> str:
    if _IDENT.fullmatch(name):
        return name
    esc = name.replace("\\", "\\\\").replace('"', '\\"')
    for a, b in (("\n", "\\n"), ("\r", "\\r"), ("\t", "\\t")):
        esc = esc.replace(a, b)
    esc = re.sub(r"[\x00-\x1f  ]", lambda m: f"\\u{ord(m.group()):04x}", esc)
    return f'"{esc}"'


@dataclass(slots=True)
class _C:
    label: str
    insert: str
    kind: CompletionKind
    detail: str
    prio: int


def _words(names: tuple[str, ...], kind: CompletionKind, detail: str) -> list[_C]:
    return [_C(w, w, kind, detail, i) for i, w in enumerate(names)]


def _key_candidates(frame: Frame, toks: list[Tok], cat: _Safe) -> list[_C]:
    if frame.role is None:
        return []
    name, ctx = frame.role
    out: list[_C] = []
    if name in _FIELD_ROLES:
        out += [
            _C(f, _quote_key(f), K.COLUMN, ctx[1] or "", i) for i, f in enumerate(_fields(cat, ctx))
        ]
    if name in _KEY_OPS:
        names, detail = _KEY_OPS[name]
        out += _words(names, K.KEYWORD, detail)
    return out


def _chain_candidates(toks: list[Tok], cat: _Safe) -> list[_C]:
    """Candidatos tras `db...` con los paréntesis cerrados y un `.` al final."""
    if toks[-1].val != "." or toks[-1].kind != "p":
        return []
    steps = _steps(toks[1:-1])
    pos = _position(steps) if steps is not None else None
    if pos is None:
        return []
    kind = pos[0]
    if kind == "db":
        out = [
            _C(t, t, K.TABLE, "colección", i)
            for i, t in enumerate(cat.tables(pos[1]))
            if _PATH.fullmatch(t)
        ]
        return out + _words(W.DB_METHODS, K.FUNCTION, "método de base")
    if kind == "coll":
        return _words(W.COLL_METHODS, K.FUNCTION, "método de colección")
    if kind == "explain":
        return _words(W.EXPLAIN_TARGETS, K.FUNCTION, "método tras explain")
    return _words(_cursor_names(pos), K.FUNCTION, "modificador de cursor")


def _candidates(toks: list[Tok], frames: list[Frame], cat: _Safe) -> list[_C]:
    if not frames:
        if not toks:
            return _words(W.START, K.KEYWORD, "sentencia")
        head = toks[0]
        if head.kind != "w":
            return []
        if head.val == "show":
            return _words(W.SHOW_TARGETS, K.KEYWORD, "show") if len(toks) == 1 else []
        return _chain_candidates(toks, cat) if head.val == "db" and len(toks) > 1 else []
    _resolve_roles(toks, frames)
    top = frames[-1]
    if top.ch == "{" and (toks[-1].val in ("{", ",") and toks[-1].kind == "p"):
        return _key_candidates(top, toks, cat)
    return []


def complete_mongo(text: str, cursor: int, cat: _Safe, limit: int, base: int) -> list[Completion]:
    """`text` ya recortado a la ventana; `base` es su desplazamiento en el texto original."""
    from tdb_completion._complete import _match_class

    lexed = _lex(text[:cursor])
    if lexed is None:
        return []
    toks, frames, pending = lexed
    prefix, rstart = "", cursor
    if toks and toks[-1].kind == "w" and toks[-1].end == cursor:
        last = toks.pop()
        if last.val[0].isdigit():
            return []
        prefix, rstart = last.val, last.start
    elif toks and toks[-1].kind in "sr" and toks[-1].end == cursor:
        return []
    if pending:
        toks.clear()
    cands = _candidates(toks, frames, cat)
    p = prefix.lower()
    rank = {K.COLUMN: 0, K.TABLE: 0, K.DATABASE: 0, K.KEYWORD: 1, K.FUNCTION: 1}
    best: dict[tuple[CompletionKind, str], tuple[tuple, _C]] = {}
    for c in cands:
        cls = _match_class(c.label, p)
        if cls is None:
            continue
        key = (cls, rank[c.kind], c.prio, len(c.label), c.label.lower(), c.label)
        k = (c.kind, c.insert)
        if k not in best or key < best[k][0]:
            best[k] = (key, c)
    ordered = sorted(best.values(), key=lambda x: x[0])
    return [
        Completion(c.label, c.insert, c.kind, c.detail, rstart + base) for _, c in ordered[:limit]
    ]

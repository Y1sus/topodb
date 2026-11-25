# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Escáner léxico propio: corta sentencias y localiza strings, identificadores y comentarios.
from __future__ import annotations

import re
from dataclasses import dataclass, field

WS = " \t\r\n\f\v"
MAX_DEPTH = 200
MAX_EXEC_NESTING = 8

_EXEC_MARK = re.compile(r"/\*M?!(\d*)")
_DELIM_LINE = re.compile(r"delimiter[ \t]+(\S+)[ \t]*(?:\r?\n|\Z)", re.IGNORECASE)
_DOLLAR_TAG = re.compile(r"\$(?:[A-Za-z_\u0080-\U0010ffff][A-Za-z0-9_\u0080-\U0010ffff]*)?\$")
_NESTED = re.compile(r"/\*|\*/")
_EXEC_SCAN = re.compile(r"\*/|'|\"|`")
_LINE_MY = re.compile(r"[^\n]*")
_LINE_PG = re.compile(r"[^\n\r]*")

_QUOTED = {
    ("'", True): re.compile(r"'(?:[^'\\]++|\\.|'')*+'", re.DOTALL),
    ("'", False): re.compile(r"'(?:[^']++|'')*+'"),
    ('"', True): re.compile(r'"(?:[^"\\]++|\\.|"")*+"', re.DOTALL),
    ('"', False): re.compile(r'"(?:[^"]++|"")*+"'),
    ("`", False): re.compile(r"`(?:[^`]++|``)*+`"),
}

_PLAIN_CACHE: dict[tuple[bool, str], re.Pattern[str]] = {}


@dataclass(frozen=True, slots=True)
class Mode:
    backslash: bool
    exec_tokens: bool = False


@dataclass(frozen=True, slots=True)
class Seg:
    start: int
    end: int
    custom: bool = False
    unterminated: bool = False


@dataclass(slots=True)
class Scan:
    segs: list[Seg] = field(default_factory=list)
    spans: list[tuple[int, int, str]] = field(default_factory=list)
    semis: list[int] = field(default_factory=list)
    custom: list[tuple[int, int]] = field(default_factory=list)
    directives: list[tuple[int, int]] = field(default_factory=list)
    unterminated: bool = False


def is_ident_char(c: str) -> bool:
    return c.isascii() and (c.isalnum() or c in "_$") or c >= "\x80"


def _plain(pg: bool, delim: str) -> re.Pattern[str]:
    key = (pg, delim[0])
    pat = _PLAIN_CACHE.get(key)
    if pat is None:
        chars = set("'\"-/$") | {delim[0]} | (set() if pg else set("`#"))
        pat = re.compile(r"[^ \t\r\n\f\v" + "".join(re.escape(c) for c in sorted(chars)) + r"]+")
        _PLAIN_CACHE[key] = pat
    return pat


def _quoted_end(sql: str, i: int, quote: str, backslash: bool) -> tuple[int, bool]:
    pat = _QUOTED[(quote, backslash and quote != "`")]
    m = pat.match(sql, i)
    return (m.end(), False) if m else (len(sql), True)


def _exec_end(sql: str, i: int, mode: Mode, backslash: bool) -> tuple[int, bool]:
    """Fin de un comentario ejecutable: al primer `*/` o, con exec_tokens, fuera de comillas."""
    mark = _EXEC_MARK.match(sql, i)
    pos = mark.end() if mark else i + 3
    if not mode.exec_tokens:
        j = sql.find("*/", i + 2)
        return (j + 2, False) if j >= 0 else (len(sql), True)
    while True:
        m = _EXEC_SCAN.search(sql, pos)
        if m is None:
            return len(sql), True
        if m.group() == "*/":
            return m.end(), False
        pos, bad = _quoted_end(sql, m.start(), m.group(), backslash)
        if bad:
            return len(sql), True


def _block_end(sql: str, i: int, pg: bool) -> tuple[int, bool]:
    if not pg:
        j = sql.find("*/", i + 2)
        return (j + 2, False) if j >= 0 else (len(sql), True)
    depth = 1
    pos = i + 2
    while depth:
        m = _NESTED.search(sql, pos)
        if m is None:
            return len(sql), True
        depth += 1 if m.group() == "/*" else -1
        pos = m.end()
    return pos, False


def _valid_delimiter(arg: str) -> bool:
    if any(c in arg for c in "'\"`\\#") or arg.startswith(("--", "/*")):
        return False
    return not any(c in WS for c in arg)


def _line_start(sql: str, i: int) -> bool:
    k = sql.rfind("\n", 0, i) + 1
    return not sql[k:i].strip(WS)


def scan(sql: str, pg: bool, mode: Mode, *, split: bool = True) -> Scan:
    """Recorre `sql` y devuelve segmentos (sentencias no vacías) y spans léxicos.

    Un segmento `[start, end)` excluye espacio inicial/final y el delimitador. Los comentarios
    ejecutables de MySQL cuentan como contenido. Con `split=False` solo se calculan los spans.
    """
    n = len(sql)
    out = Scan()
    delim = ";"
    plain = _plain(pg, delim)
    first: int | None = None
    content = False
    custom_from: int | None = None
    i = 0
    while i < n:
        ch = sql[i]
        if ch in WS:
            i += 1
            while i < n and sql[i] in WS:
                i += 1
            continue
        if split and ch == delim[0] and sql.startswith(delim, i):
            if delim == ";":
                out.semis.append(i)
            if content and first is not None:
                end = i
                while end > first and sql[end - 1] in WS:
                    end -= 1
                out.segs.append(Seg(first, end, delim != ";"))
            first, content = None, False
            i += len(delim)
            continue
        if first is None:
            first = i
        if ch == "-" and sql.startswith("--", i):
            nxt = sql[i + 2] if i + 2 < n else " "
            if pg or nxt in WS or nxt < " ":
                end = (_LINE_PG if pg else _LINE_MY).match(sql, i).end()  # type: ignore[union-attr]
                out.spans.append((i, end, "c"))
                i = end
                continue
        elif ch == "#" and not pg:
            end = _LINE_MY.match(sql, i).end()  # type: ignore[union-attr]
            out.spans.append((i, end, "c"))
            i = end
            continue
        elif ch == "/" and sql.startswith("/*", i):
            if not pg and _EXEC_MARK.match(sql, i):
                end, bad = _exec_end(sql, i, mode, mode.backslash)
                out.spans.append((i, end, "x"))
                content = True
            else:
                end, bad = _block_end(sql, i, pg)
                out.spans.append((i, end, "c"))
            out.unterminated |= bad
            i = end
            continue
        elif ch in "'\"" or (ch == "`" and not pg):
            bs = mode.backslash
            if pg and ch == "'":
                bs = bs or (
                    i > 0 and sql[i - 1] in "eE" and (i < 2 or not is_ident_char(sql[i - 2]))
                )
            elif pg:
                bs = False
            end, bad = _quoted_end(sql, i, ch, bs)
            out.spans.append((i, end, "s" if ch == "'" else "q"))
            out.unterminated |= bad
            content = True
            i = end
            continue
        elif ch == "$" and pg and not (i > 0 and is_ident_char(sql[i - 1])):
            m = _DOLLAR_TAG.match(sql, i)
            if m:
                tag = m.group()
                j = sql.find(tag, m.end())
                end, bad = (j + len(tag), False) if j >= 0 else (n, True)
                out.spans.append((i, end, "d"))
                out.unterminated |= bad
                content = True
                i = end
                continue
        elif not content and not pg and ch in "dD" and _line_start(sql, i):
            m = _DELIM_LINE.match(sql, i)
            if m and _valid_delimiter(m.group(1)):
                if split:
                    out.directives.append((i, m.end()))
                    new = m.group(1)
                    if new != ";" and delim == ";":
                        custom_from = i
                    elif new == ";" and custom_from is not None:
                        out.custom.append((custom_from, m.end()))
                        custom_from = None
                    delim = new
                    plain = _plain(pg, delim)
                first = None
                i = m.end()
                continue
        content = True
        if (m := plain.match(sql, i)) and m.end() > i:
            i = m.end()
        else:
            i += 1
    if custom_from is not None:
        out.custom.append((custom_from, n))
    if content and first is not None:
        end = n
        while end > first and sql[end - 1] in WS:
            end -= 1
        out.segs.append(Seg(first, end, delim != ";", out.unterminated))
    return out


@dataclass(frozen=True, slots=True)
class Prepared:
    clean: str
    uncertain: bool
    too_deep: bool


def _depth_exceeds(code: str, start_depth: int) -> tuple[int, bool]:
    depth = start_depth
    if depth + code.count("(") <= MAX_DEPTH:
        return depth + code.count("(") - code.count(")"), False
    for c in code:
        if c == "(":
            depth += 1
            if depth > MAX_DEPTH:
                return depth, True
        elif c == ")":
            depth -= 1
    return depth, False


def _split_dashes(code: str, pg: bool) -> str:
    """En MySQL un `--` que queda en el código no abre comentario (lo decidió el escáner): `- -`."""
    return code if pg or "--" not in code else re.sub(r"-(?=-)", "- ", code)


def prepare(text: str, pg: bool, level: int = 0, *, inert: bool = False) -> Prepared:
    """Quita comentarios y desenvuelve los ejecutables (`/*!NNN ... */`) de MySQL.

    Los comentarios normales pasan a un espacio. Un `--` que el escáner no toma como comentario se
    emite como `- -`: nada posterior puede fabricar un `-- ` (lo decide el escáner).
    Con `inert` los ejecutables se tratan como comentarios.
    `uncertain` indica algo que no se puede asegurar: comentario sin cerrar, ejecutable pegado a
    una palabra o anidamiento excesivo.
    """
    if level > MAX_EXEC_NESTING:
        return Prepared("", True, False)
    sc = scan(text, pg, Mode(backslash=not pg), split=False)
    parts: list[str] = []
    uncertain = sc.unterminated
    deep = False
    depth = 0
    pos = 0
    for a, b, kind in sc.spans:
        code = text[pos:a]
        depth, over = _depth_exceeds(code, depth)
        deep |= over
        parts.append(_split_dashes(code, pg))
        pos = b
        if kind == "c" or (kind == "x" and inert):
            parts.append(" ")
        elif kind == "x":
            mark = _EXEC_MARK.match(text, a)
            head = mark.end() if mark else a + 3
            closed = text.endswith("*/", a, b) and b - a >= head - a + 2
            body = text[head : b - 2] if closed else text[head:b]
            uncertain |= not closed
            if (a > 0 and is_ident_char(text[a - 1])) or (b < len(text) and is_ident_char(text[b])):
                uncertain = True
            inner = prepare(body, pg, level + 1)
            uncertain |= inner.uncertain
            deep |= inner.too_deep
            parts.append(" " + inner.clean + " ")
        else:
            parts.append(text[a:b])
    code = text[pos:]
    depth, over = _depth_exceeds(code, depth)
    deep |= over
    parts.append(_split_dashes(code, pg))
    return Prepared("".join(parts).strip(WS), uncertain, deep)

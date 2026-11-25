# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Escáner léxico mínimo: tokens (palabras, entrecomillados, strings, comentarios) y separadores.
from __future__ import annotations

import re
from dataclasses import dataclass, field

_WS = re.compile(r"\s+")
_WORD = re.compile(r"[^\W\d][\w$]*")
_NUM = re.compile(r"\d[\w$]*(?:\.\d+)?|\$\d+")
_LINE = re.compile(r"[^\n]*")
_DELIM = re.compile(r"delimiter[ \t]+(\S+)[ \t]*(?:\r?\n|\Z)", re.IGNORECASE)
_DOLLAR = re.compile(r"\$(?:[^\W\d]\w*)?\$")
_NESTED = re.compile(r"/\*|\*/")

_STR = {
    ("'", True): re.compile(r"'(?:[^'\\]++|\\.|'')*+'", re.DOTALL),
    ("'", False): re.compile(r"'(?:[^']++|'')*+'"),
    ('"', True): re.compile(r'"(?:[^"\\]++|\\.|"")*+"', re.DOTALL),
}
_IDENT = {
    "`": re.compile(r"`(?:[^`\n]++|``)*+`"),
    '"': re.compile(r'"(?:[^"\n]++|"")*+"'),
}


@dataclass(frozen=True, slots=True)
class Tok:
    kind: str  # w n q s d c p: palabra, número, entrecomillado, string, dollar, comentario, otro
    start: int
    end: int
    closed: bool = True


@dataclass(slots=True)
class Scan:
    toks: list[Tok] = field(default_factory=list)
    seps: list[tuple[int, int]] = field(default_factory=list)


def _valid_delim(arg: str) -> bool:
    return not (any(c in arg for c in "'\"`\\#") or arg.startswith(("--", "/*")))


def scan(text: str, pg: bool) -> Scan:
    n = len(text)
    out = Scan()
    toks, seps = out.toks, out.seps
    delim = ";"
    content = False
    i = 0
    while i < n:
        ch = text[i]
        if ch.isspace():
            i = _WS.match(text, i).end()  # type: ignore[union-attr]
            continue
        if text.startswith(delim, i):
            seps.append((i, i + len(delim)))
            content = False
            i += len(delim)
            continue
        if (
            ch == "-"
            and text.startswith("--", i)
            and (pg or i + 2 >= n or text[i + 2].isspace() or text[i + 2] < " ")
        ):
            end = _LINE.match(text, i).end()  # type: ignore[union-attr]
            toks.append(Tok("c", i, end, False))
            i = end
            continue
        if ch == "#" and not pg:
            end = _LINE.match(text, i).end()  # type: ignore[union-attr]
            toks.append(Tok("c", i, end, False))
            i = end
            continue
        if ch == "/" and text.startswith("/*", i):
            end, ok = _block_end(text, i, pg)
            toks.append(Tok("c", i, end, ok))
            i = end
            continue
        if ch == "'" or (ch == '"' and not pg):
            bs = not pg
            if pg and i > 0 and text[i - 1] in "eE" and (i < 2 or not _ident_char(text[i - 2])):
                bs = True
                if toks and toks[-1].kind == "w" and toks[-1].end == i:
                    toks.pop()
            m = _STR[(ch, bs)].match(text, i)
            end = m.end() if m else n
            toks.append(Tok("s", i, end, m is not None))
            content = True
            i = end
            continue
        if ch == '"' or (ch == "`" and not pg):
            m = _IDENT[ch].match(text, i)
            end = m.end() if m else _LINE.match(text, i).end()  # type: ignore[union-attr]
            toks.append(Tok("q", i, end, m is not None))
            content = True
            i = end
            continue
        if ch == "$" and pg and not (i > 0 and _ident_char(text[i - 1])):
            m = _DOLLAR.match(text, i)
            if m:
                j = text.find(m.group(), m.end())
                end = j + len(m.group()) if j >= 0 else n
                toks.append(Tok("d", i, end, j >= 0))
                content = True
                i = end
                continue
        if ch in "dD" and not pg and not content and _line_start(text, i):
            m = _DELIM.match(text, i)
            if m and _valid_delim(m.group(1)):
                seps.append((i, m.end()))
                delim = m.group(1)
                i = m.end()
                continue
        content = True
        if (m := _WORD.match(text, i)) is not None:
            toks.append(Tok("w", i, m.end()))
            i = m.end()
        elif (m := _NUM.match(text, i)) is not None:
            toks.append(Tok("n", i, m.end()))
            i = m.end()
        else:
            toks.append(Tok("p", i, i + 1))
            i += 1
    return out


def _ident_char(c: str) -> bool:
    return c.isalnum() or c in "_$"


def _line_start(text: str, i: int) -> bool:
    k = text.rfind("\n", 0, i) + 1
    return not text[k:i].strip()


def _block_end(text: str, i: int, pg: bool) -> tuple[int, bool]:
    if not pg:
        j = text.find("*/", i + 2)
        return (j + 2, True) if j >= 0 else (len(text), False)
    depth, pos = 1, i + 2
    while depth:
        m = _NESTED.search(text, pos)
        if m is None:
            return len(text), False
        depth += 1 if m.group() == "/*" else -1
        pos = m.end()
    return pos, True

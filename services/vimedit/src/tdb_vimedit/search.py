# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Búsqueda segura: traduce un subconjunto de patrones de vim a `re` sin riesgo de ReDoS.
from __future__ import annotations

import re

MAX_PATTERN = 200
MAX_QUANTIFIERS = 4
MAX_LINE = 20_000

Pos = tuple[int, int]


def translate(pat: str) -> tuple[re.Pattern[str], bool]:
    """Devuelve (regex, es_literal).

    Subconjunto: literales, `.`, `*`, `^`, `$`, `[..]`, `\\<`, `\\>`, `\\s`, `\\w`, `\\d`.

    Sin grupos ni alternancia no hay retroceso catastrófico; los cuantificadores se acotan.
    Si el patrón es inválido o excede los límites se busca como texto literal.
    """
    if len(pat) > MAX_PATTERN:
        return re.compile(re.escape(pat[:MAX_PATTERN])), True
    out: list[str] = []
    i = 0
    quant = 0
    try:
        while i < len(pat):
            c = pat[i]
            if c == "\\":
                i += 1
                if i >= len(pat):
                    out.append(re.escape("\\"))
                    break
                n = pat[i]
                if n == "<":
                    out.append(r"(?<![A-Za-z0-9_])(?=[A-Za-z0-9_])")
                elif n == ">":
                    out.append(r"(?<=[A-Za-z0-9_])(?![A-Za-z0-9_])")
                elif n in "swdSWD":
                    out.append("\\" + n)
                elif n == "n":
                    raise ValueError("salto de línea no soportado")
                else:
                    out.append(re.escape(n))
            elif c == "*":
                quant += 1
                if quant > MAX_QUANTIFIERS:
                    raise ValueError("demasiados cuantificadores")
                if not out or out[-1] in ("^",):
                    out.append(re.escape("*"))
                else:
                    out.append("*")
            elif c == "[":
                j = pat.find("]", i + 2 if pat[i + 1 : i + 2] in ("^", "]") else i + 1)
                if j == -1:
                    out.append(re.escape(c))
                else:
                    body = pat[i + 1 : j].replace("\\", "\\\\")
                    out.append("[" + body + "]")
                    i = j
            elif c == "^":
                out.append("^" if not out else re.escape(c))
            elif c == "$":
                out.append("$" if i == len(pat) - 1 else re.escape(c))
            elif c == ".":
                out.append(".")
            else:
                out.append(re.escape(c))
            i += 1
        return re.compile("".join(out)), False
    except (re.error, ValueError):
        return re.compile(re.escape(pat)), True


def _usable(line: str) -> bool:
    return len(line) <= MAX_LINE


def find_forward(
    lines: list[str], rx: re.Pattern[str], pos: Pos, wrap: bool = True
) -> tuple[Pos, int] | None:
    """Primer inicio de coincidencia estrictamente posterior a `pos`; devuelve (pos, longitud)."""
    row, col = pos
    n = len(lines)
    for k in range(n + 1 if wrap else n - row):
        r = (row + k) % n
        line = lines[r]
        if not _usable(line):
            continue
        start = col + 1 if k == 0 else 0
        if k == n:
            end = col
            m = rx.search(line, 0)
            if m and m.start() <= end:
                return (r, m.start()), m.end() - m.start()
            continue
        if start > len(line):
            continue
        m = rx.search(line, start)
        if m:
            return (r, m.start()), m.end() - m.start()
    return None


def find_backward(
    lines: list[str], rx: re.Pattern[str], pos: Pos, wrap: bool = True
) -> tuple[Pos, int] | None:
    """Último inicio de coincidencia estrictamente anterior a `pos`."""
    row, col = pos
    n = len(lines)
    for k in range(n + 1 if wrap else row + 1):
        r = (row - k) % n
        line = lines[r]
        if not _usable(line):
            continue
        if k == 0:
            limit = col - 1
        elif k == n:
            limit = len(line)
            lo = col
        else:
            limit = len(line)
        lo = col if k == n else 0
        for s in range(min(limit, len(line)), lo - 1, -1):
            m = rx.match(line, s)
            if m:
                return (r, s), m.end() - m.start()
    return None

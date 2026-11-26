# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Línea de comandos `:`: rangos, `:w :q :wq :x :{n}` y `:s/a/b/[g]`.
from __future__ import annotations

import re
from dataclasses import dataclass


class ExError(Exception):
    pass


@dataclass(frozen=True)
class Range:
    first: int  # 0-based
    last: int
    given: bool


@dataclass(frozen=True)
class ExCmd:
    name: str
    bang: bool
    arg: str
    rng: Range


def _address(s: str, i: int, cur: int, n: int, marks: dict[str, int]) -> tuple[int | None, int]:
    """Devuelve (línea 1-based o None, nuevo índice)."""
    j = i
    base: int | None = None
    if j < len(s) and s[j].isdigit():
        k = j
        while k < len(s) and s[k].isdigit():
            k += 1
        base = int(s[j:k])
        j = k
    elif j < len(s) and s[j] == ".":
        base = cur + 1
        j += 1
    elif j < len(s) and s[j] == "$":
        base = n
        j += 1
    elif j + 1 < len(s) and s[j] == "'" and s[j + 1] in marks:
        base = marks[s[j + 1]] + 1
        j += 2
    elif j + 1 < len(s) and s[j] == "'":
        raise ExError("E20: marca no establecida")
    while j < len(s) and s[j] in "+-":
        sign = 1 if s[j] == "+" else -1
        k = j + 1
        while k < len(s) and s[k].isdigit():
            k += 1
        num = int(s[j + 1 : k]) if k > j + 1 else 1
        base = (cur + 1 if base is None else base) + sign * num
        j = k
    return base, j


def parse(text: str, cur: int, n: int, marks: dict[str, int]) -> ExCmd:
    s = text.lstrip(": \t")
    i = 0
    first: int | None = None
    last: int | None = None
    given = False
    if s.startswith("%"):
        first, last, given = 1, n, True
        i = 1
    else:
        a, i = _address(s, 0, cur, n, marks)
        if a is not None:
            first = last = a
            given = True
        while i < len(s) and s[i] in ",;":
            b, i = _address(s, i + 1, cur, n, marks)
            if first is None:
                first = cur + 1
            last = b if b is not None else cur + 1
            given = True
    while i < len(s) and s[i] in " \t":
        i += 1
    m = re.match(r"[A-Za-z]+", s[i:])
    name = m.group(0) if m else ""
    i += len(name)
    bang = False
    if i < len(s) and s[i] == "!":
        bang = True
        i += 1
    arg = s[i:]
    if given:
        if first is None or last is None:
            raise ExError("E16: rango no válido")
        if first > last:
            first, last = last, first
        if name:
            if first < 1 or last > n:
                raise ExError("E16: rango no válido")
        else:
            first = last = max(1, min(last, n))
    f = (first or cur + 1) - 1 if given else cur
    l_ = (last or cur + 1) - 1 if given else cur
    return ExCmd(name, bang, arg, Range(f, l_, given))


def split_substitute(arg: str) -> tuple[str, str, str]:
    """Separa `/pat/rep/flags`. El delimitador es el primer carácter."""
    if not arg:
        raise ExError("E35: no hay expresión regular previa")
    d = arg[0]
    if d.isalnum() or d in '\\"| ':
        raise ExError("E146: delimitador no válido")
    parts: list[str] = []
    cur: list[str] = []
    i = 1
    while i < len(arg) and len(parts) < 2:
        c = arg[i]
        if c == "\\" and i + 1 < len(arg):
            if arg[i + 1] == d and len(parts) == 0:
                cur.append(d)
            else:
                cur.append(c + arg[i + 1])
            i += 2
            continue
        if c == d:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    if len(parts) < 2:
        parts.append("".join(cur))
        flags = ""
        if len(parts) < 2:
            parts.append("")
    else:
        flags = arg[i:]
    return parts[0], parts[1], flags.strip()


def expand_replacement(rep: str, match: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(rep):
        c = rep[i]
        if c == "\\" and i + 1 < len(rep):
            n = rep[i + 1]
            out.append({"t": "\t"}.get(n, n))
            i += 2
            continue
        out.append(match if c == "&" else c)
        i += 1
    return "".join(out)

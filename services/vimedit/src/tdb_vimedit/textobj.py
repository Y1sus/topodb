# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Objetos de texto (iw aw i" a" i( a( ip ap ...) como puerto de la lógica de vim, sin Visual.
from __future__ import annotations

from dataclasses import dataclass

from tdb_vimedit.words import PAIRS, Cur, end_word, find_unmatched, fwd_word

Pos = tuple[int, int]


@dataclass(frozen=True)
class Obj:
    start: Pos
    end: Pos
    linewise: bool = False
    inclusive: bool = True
    fail: bool = False


BLOCKS = {
    "(": ("(", ")"),
    ")": ("(", ")"),
    "b": ("(", ")"),
    "[": ("[", "]"),
    "]": ("[", "]"),
    "{": ("{", "}"),
    "}": ("{", "}"),
    "B": ("{", "}"),
    "<": ("<", ">"),
    ">": ("<", ">"),
}


def _white(line: str) -> bool:
    return line.strip(" \t") == ""


def _in_indent(lines: list[str], c: Cur) -> bool:
    line = lines[c.row]
    return c.col < len(line) and line[: c.col + 1].strip(" \t") == ""


def word(lines: list[str], pos: Pos, count: int, include: bool, big: bool) -> Obj | None:
    c = Cur(lines, pos, big)
    include_white = False
    inclusive = True
    c.back_in_line()
    start = c.pos
    if (c.cls() == 0) == include:
        if not end_word(c, 1, True, True):
            return Obj(start, c.pos, False, True, fail=True)
    else:
        fwd_word(c, 1, True)
        if c.col == 0:
            c.decl()
        else:
            c.oneleft()
        if include:
            include_white = True
    count -= 1
    while count > 0:
        inclusive = True
        if c.incl() == -1:
            return Obj(start, c.pos, False, True, fail=True)
        if include != (c.cls() == 0):
            if not fwd_word(c, 1, True) and count > 1:
                return Obj(start, c.pos, False, True, fail=True)
            if not c.oneleft():
                inclusive = False
        elif not end_word(c, 1, True, True):
            return Obj(start, c.pos, False, True, fail=True)
        count -= 1
    if include_white and (c.cls() != 0 or (c.col == 0 and not inclusive)):
        end = c.pos
        s = Cur(lines, start, big)
        if s.oneleft():
            s.back_in_line()
            if s.cls() == 0 and s.col > 0:
                start = s.pos
        c.row, c.col = end
    return Obj(start, c.pos, False, inclusive)


def _find_next_quote(line: str, col: int, q: str, escape: bool) -> int:
    while col < len(line):
        if escape and line[col] == "\\":
            col += 2
            continue
        if line[col] == q:
            return col
        col += 1
    return -1


def _find_prev_quote(line: str, col: int, q: str) -> int:
    while col > 0:
        col -= 1
        n = 0
        while col - n > 0 and line[col - n - 1] == "\\":
            n += 1
        if n % 2:
            col -= n
        elif line[col] == q:
            break
    return col


def quote(lines: list[str], pos: Pos, count: int, include: bool, q: str) -> Obj | None:
    row, col = pos
    line = lines[row]
    if not line:
        return None
    first = col
    if col < len(line) and line[col] == q:
        cs = 0
        while True:
            cs = _find_next_quote(line, cs, q, False)
            if cs < 0 or cs > first:
                return None
            ce = _find_next_quote(line, cs + 1, q, True)
            if ce < 0:
                return None
            if cs <= first <= ce:
                break
            cs = ce + 1
    else:
        cs = _find_prev_quote(line, col, q)
        if cs >= len(line) or line[cs] != q:
            cs = _find_next_quote(line, cs, q, False)
            if cs < 0:
                return None
        ce = _find_next_quote(line, cs + 1, q, True)
        if ce < 0:
            return None
    if include:
        if ce + 1 < len(line) and line[ce + 1] in " \t":
            while ce + 1 < len(line) and line[ce + 1] in " \t":
                ce += 1
        else:
            while cs > 0 and line[cs - 1] in " \t":
                cs -= 1
    if not include and count < 2:
        cs += 1
    inclusive = False
    end_col = ce
    if include or count > 1:
        end_col = ce + 1
        if end_col >= len(line):
            inclusive = True
    return Obj((row, cs), (row, end_col), False, inclusive)


def block(lines: list[str], pos: Pos, count: int, include: bool, ch: str) -> Obj | None:
    pair = BLOCKS.get(ch)
    if pair is None:
        return None
    what, other = pair
    c = Cur(lines, pos)
    if what == "{":
        while _in_indent(lines, c):
            if c.inc() != 0:
                break
    start = c.pos
    p = c.pos
    if p[1] < len(lines[p[0]]) and lines[p[0]][p[1]] == what:
        p = (p[0], p[1] + 1)
    found: Pos | None = None
    enclosing = 0
    for _ in range(count):
        found = find_unmatched(lines, p, what, other, forward=False)
        if found is None:
            break
        enclosing += 1
        p = found
        start = found
    if found is None:
        if enclosing:
            return None
        found = _forward_blocks(lines, pos, what, other, count)
        if found is None:
            return None
        start = found
    end = find_unmatched(lines, (start[0], start[1] + 1), what, other, forward=True)
    if end is None:
        return None
    sc = Cur(lines, start)
    ec = Cur(lines, end)
    sol = False
    if not include:
        sc.incl()
        sol = ec.col == 0
        ec.decl()
        while _in_indent(lines, ec):
            sol = True
            if ec.decl() != 0:
                break
    s, e = sc.pos, ec.pos
    inclusive = False
    if sol:
        ec.incl()
        e = ec.pos
    elif s <= e:
        inclusive = True
    else:
        e = s
    return Obj(s, e, False, inclusive)


def _forward_blocks(lines: list[str], pos: Pos, what: str, other: str, count: int) -> Pos | None:
    """Fuera de un bloque: el `what` sin pareja hacia adelante, repetido `count` veces."""
    cur = pos
    for i in range(count):
        found = _scan_open(lines, cur if i == 0 else (cur[0], cur[1] + 1), what, other)
        if found is None:
            return None
        cur = found
    return cur


def _scan_open(lines: list[str], pos: Pos, what: str, other: str) -> Pos | None:
    """Como findmatchlimit hacia adelante: cada `other` sube la cuenta y cada `what` la baja."""
    row, col = pos
    depth = 0
    while row < len(lines):
        line = lines[row]
        for i in range(col, len(line)):
            c = line[i]
            if c == other:
                depth += 1
            elif c == what:
                if depth == 0:
                    return (row, i)
                depth -= 1
        row += 1
        col = 0
    return None


def paragraph(lines: list[str], pos: Pos, count: int, include: bool) -> Obj | None:
    n = len(lines)
    start = pos[0]
    white_in_front = _white(lines[start])
    while start > 0:
        if white_in_front:
            if not _white(lines[start - 1]):
                break
        elif _white(lines[start - 1]) or lines[start] == "":
            break
        start -= 1
    end = start
    while end < n and _white(lines[end]):
        end += 1
    end -= 1
    i = count
    do_white = False
    if not include and white_in_front:
        i -= 1
    while i > 0:
        i -= 1
        if end == n - 1:
            return None
        if not include:
            do_white = _white(lines[end + 1])
        if include or not do_white:
            end += 1
            while end < n - 1 and not _white(lines[end + 1]) and lines[end + 1] != "":
                end += 1
        if i == 0 and white_in_front and include:
            break
        if include or do_white:
            while end < n - 1 and _white(lines[end + 1]):
                end += 1
    if not white_in_front and not _white(lines[end]) and include:
        while start > 0 and _white(lines[start - 1]):
            start -= 1
    return Obj((start, 0), (end, 0), True, False)


def find(lines: list[str], pos: Pos, count: int, kind: str, ch: str) -> Obj | None:
    include = kind == "a"
    if ch in ("w", "W"):
        return word(lines, pos, count, include, ch == "W")
    if ch in ('"', "'", "`"):
        return quote(lines, pos, count, include, ch)
    if ch in BLOCKS:
        return block(lines, pos, count, include, ch)
    if ch == "p":
        return paragraph(lines, pos, count, include)
    return None


__all__ = ["PAIRS", "Obj", "find"]

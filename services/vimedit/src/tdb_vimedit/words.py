# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Movimientos por palabra, párrafo y paréntesis sobre líneas (puerto de la lógica de vim).
from __future__ import annotations

Pos = tuple[int, int]


class Cur:
    """Cursor mutable con inc/dec de vim: la columna puede valer len(línea) (NUL)."""

    def __init__(self, lines: list[str], pos: Pos, big: bool = False):
        self.lines = lines
        self.row, self.col = pos
        self.big = big

    @property
    def pos(self) -> Pos:
        return (self.row, self.col)

    def ch(self) -> str:
        line = self.lines[self.row]
        return line[self.col] if self.col < len(line) else ""

    def cls(self) -> int:
        c = self.ch()
        if c in ("", " ", "\t"):
            return 0
        if self.big:
            return 1
        return 2 if (c.isalnum() or c == "_") else 1

    def empty_line(self) -> bool:
        return self.lines[self.row] == ""

    def inc(self) -> int:
        line = self.lines[self.row]
        if self.col < len(line):
            self.col += 1
            return 0 if self.col < len(line) else 2
        if self.row < len(self.lines) - 1:
            self.row += 1
            self.col = 0
            return 1
        return -1

    def dec(self) -> int:
        if self.col > 0:
            self.col -= 1
            return 0
        if self.row > 0:
            self.row -= 1
            self.col = len(self.lines[self.row])
            return 1
        return -1

    def incl(self) -> int:
        r = self.inc()
        if r >= 1 and self.col:
            r = self.inc()
        return r

    def decl(self) -> int:
        r = self.dec()
        if r == 1 and self.col:
            r = self.dec()
        return r

    def oneleft(self) -> bool:
        if self.col == 0:
            return False
        self.col -= 1
        return True

    def skip_chars(self, cclass: int, forward: bool) -> bool:
        while self.cls() == cclass:
            if (self.inc() if forward else self.dec()) == -1:
                return True
        return False

    def back_in_line(self) -> None:
        sclass = self.cls()
        while self.col > 0:
            self.dec()
            if self.cls() != sclass:
                self.inc()
                break


def fwd_word(c: Cur, count: int, eol: bool) -> bool:
    last = len(c.lines) - 1
    while count > 0:
        count -= 1
        sclass = c.cls()
        last_line = c.row == last
        i = c.inc()
        if i == -1 or (i >= 1 and last_line):
            return False
        if i >= 1 and eol and count == 0:
            return True
        if sclass != 0:
            while c.cls() == sclass:
                i = c.inc()
                if i == -1 or (i >= 1 and eol and count == 0):
                    return True
        while c.cls() == 0:
            if c.col == 0 and c.empty_line():
                break
            i = c.inc()
            if i == -1 or (i >= 1 and eol and count == 0):
                return True
    return True


def bck_word(c: Cur, count: int, stop: bool) -> bool:
    while count > 0:
        count -= 1
        sclass = c.cls()
        if c.dec() == -1:
            return False
        finished = False
        if not stop or sclass == c.cls() or sclass == 0:
            while c.cls() == 0:
                if c.col == 0 and c.empty_line():
                    finished = True
                    break
                if c.dec() == -1:
                    return True
            if not finished and c.skip_chars(c.cls(), False):
                return True
        if not finished:
            c.inc()
        stop = False
    return True


def end_word(c: Cur, count: int, stop: bool, empty: bool) -> bool:
    while count > 0:
        count -= 1
        sclass = c.cls()
        if c.inc() == -1:
            return False
        finished = False
        if c.cls() == sclass and sclass != 0:
            if c.skip_chars(sclass, True):
                return False
        elif not stop or sclass == 0:
            while c.cls() == 0:
                if empty and c.col == 0 and c.empty_line():
                    finished = True
                    break
                if c.inc() == -1:
                    return False
            if not finished and c.skip_chars(c.cls(), True):
                return False
        if not finished:
            c.dec()
        stop = False
    return True


def bckend_word(c: Cur, count: int, eol: bool) -> bool:
    while count > 0:
        count -= 1
        sclass = c.cls()
        i = c.dec()
        if i == -1:
            return False
        if eol and i == 1:
            return True
        if sclass != 0:
            while c.cls() == sclass:
                i = c.dec()
                if i == -1 or (eol and i == 1):
                    return True
        while c.cls() == 0:
            if c.col == 0 and c.empty_line():
                break
            i = c.dec()
            if i == -1 or (eol and i == 1):
                return True
    return True


def find_paragraph(
    lines: list[str], row: int, forward: bool, count: int
) -> tuple[int, bool] | None:
    """Puerto de findpar: devuelve (fila destino, inclusivo) o None si falla."""
    d = 1 if forward else -1
    curr = row
    last = len(lines) - 1
    while count > 0:
        count -= 1
        did_skip = False
        first = True
        while True:
            if lines[curr] != "":
                did_skip = True
            if not first and did_skip and lines[curr] == "":
                break
            first = False
            curr += d
            if curr < 0 or curr > last:
                if count:
                    return None
                curr -= d
                break
    if curr == last and forward:
        return curr, len(lines[curr]) != 0
    return curr, False


PAIRS = {"(": ")", "[": "]", "{": "}"}
CLOSERS = {v: k for k, v in PAIRS.items()}


def match_pair(lines: list[str], pos: Pos) -> Pos | None:
    """`%`: primer paréntesis en o después del cursor en la línea y su pareja (sin comillas)."""
    row, col = pos
    line = lines[row]
    start = next((i for i in range(col, len(line)) if line[i] in "()[]{}"), None)
    if start is None:
        return None
    ch = line[start]
    if ch in PAIRS:
        return find_unmatched(lines, (row, start + 1), ch, PAIRS[ch], forward=True)
    return find_unmatched(lines, (row, start), CLOSERS[ch], ch, forward=False)


def find_unmatched(
    lines: list[str], pos: Pos, open_c: str, close_c: str, forward: bool
) -> Pos | None:
    """Busca desde `pos` (incluida hacia adelante, excluida hacia atrás) el delimitador."""
    row, col = pos
    depth = 0
    if forward:
        while row < len(lines):
            line = lines[row]
            for i in range(col, len(line)):
                c = line[i]
                if c == open_c:
                    depth += 1
                elif c == close_c:
                    if depth == 0:
                        return (row, i)
                    depth -= 1
            row += 1
            col = 0
        return None
    while row >= 0:
        line = lines[row]
        end = col if row == pos[0] else len(line)
        for i in range(min(end, len(line)) - 1, -1, -1):
            c = line[i]
            if c == close_c:
                depth += 1
            elif c == open_c:
                if depth == 0:
                    return (row, i)
                depth -= 1
        row -= 1
        col = 0
    return None

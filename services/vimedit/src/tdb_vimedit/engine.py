# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Motor de edición modal estilo vim: puro (sin E/S), recibe teclas y devuelve eventos.
from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field

from tdb_vimedit import ex as exmod
from tdb_vimedit import search as srch
from tdb_vimedit import textobj
from tdb_vimedit.events import (
    Beep,
    CursorMoved,
    Event,
    ExecuteRequested,
    Mode,
    ModeChanged,
    QuitRequested,
    SaveRequested,
    TextChanged,
)
from tdb_vimedit.words import (
    PAIRS,
    Cur,
    bck_word,
    bckend_word,
    end_word,
    find_paragraph,
    fwd_word,
    match_pair,
)

Pos = tuple[int, int]

BIG = 10**9
SHIFTWIDTH = 4
TABSTOP = 8
MAX_COUNT = 99_999
MAX_STEPS = 50_000
MAX_UNDO = 500

OPS = {"d", "c", "y", ">", "<"}
GOPS = {"g~": "~", "gu": "u", "gU": "U"}
MOTIONS = set("hjklwWbBeE0^$G%{};,nN*#+-_| ") | {
    "enter",
    "left",
    "right",
    "up",
    "down",
    "backspace",
}
NEEDARG = {"f", "F", "t", "T"}
NOWANT = {"q", "@", "v", "V", ":", "/", "?", "ctrl+v", "z", "Z"}
USE_ONE = {"%", "{", "}", "n", "N", "/", "?", "*", "#"}
VALID_REG = re.compile(r"^[a-zA-Z0-9\"_\-]$")
KEYNAMES = {
    "space": " ",
    "ctrl+[": "escape",
    "ctrl+m": "enter",
    "ctrl+j": "enter",
    "ctrl+h": "backspace",
    "ctrl+i": "tab",
}
CTRL_TEXT = {"escape": "\x1b", "enter": "\r", "backspace": "\x08", "tab": "\t", "ctrl+r": "\x12"}
TEXT_CTRL = {v: k for k, v in CTRL_TEXT.items()}


@dataclass
class Mot:
    row: int
    col: int
    linewise: bool = False
    inclusive: bool = False
    vertical: bool = False
    want: int | None = None
    fail: bool = False


@dataclass
class Cmd:
    reg: str | None
    count: int | None
    op: str | None  # operador (d c y > < ~ u U) o None
    name: str  # movimiento, acción u objeto ("iw"); "line" para dd/cc/yy
    arg: str | None = None
    body: list[str] = field(default_factory=list)


@dataclass
class _Tx:
    before: list[str]
    top: int
    cursor: Pos


@dataclass
class _Undo:
    before: list[str]
    after: list[str]
    top: int
    cursor: Pos


class _Abort(Exception):
    pass


def _is_word(c: str) -> bool:
    return c.isalnum() or c == "_"


class VimEngine:
    def __init__(self, text: str = "", cursor: tuple[int, int] = (0, 0)):
        self._lines = text.split("\n")
        self._row, self._col = 0, 0
        self._want = 0
        self._mode = Mode.NORMAL
        self._pend: list[str] = []
        self._regs: dict[str, tuple[str, bool]] = {}
        self._prev: str | None = None
        self._undo: list[_Undo] = []
        self._redo: list[_Undo] = []
        self._tx: _Tx | None = None
        self._tx_hold = 0
        self._ver = 0
        self._vstart: Pos = (0, 0)
        self._dot: tuple[str | None, list[str], list[str]] | None = None
        self._dot_body: tuple[str | None, list[str]] | None = None
        self._last_find: tuple[str, str] | None = None
        self._last_search: tuple[str, bool] | None = None
        self._last_sub: tuple[str, str] | None = None
        self._rec: str | None = None
        self._rec_keys: list[str] = []
        self._last_macro: str | None = None
        self._msg = ""
        self._cmd_kind = ":"
        self._cmd = ""
        self._stash: Cmd | None = None
        self._marks: dict[str, int] = {}
        self._ins_count = 1
        self._ins_open: str | None = None
        self._ins_keys: list[str] = []
        self._ins_replay = False
        self._ins_literal = False
        self._ins_regwait = False
        self._ai_row: int | None = None
        self._rep_stack: list[str | None] = []
        self._queue: deque[str] = deque()
        self._abort = False
        self._replaying = 0
        self._events: list[Event] = []
        self.internal_errors: list[str] = []
        self._steps = 0
        r, c = cursor
        self._row = max(0, min(r, len(self._lines) - 1))
        self._col = c
        self._clamp()
        self._want = self._col

    # ------------------------------------------------------------------ API
    @property
    def text(self) -> str:
        return "\n".join(self._lines)

    @property
    def cursor(self) -> tuple[int, int]:
        return (self._row, self._col)

    @property
    def mode(self) -> Mode:
        return self._mode

    @property
    def selection(self) -> tuple[tuple[int, int], tuple[int, int]] | None:
        if self._mode not in (Mode.VISUAL, Mode.VISUAL_LINE):
            return None
        a, b = sorted([self._vstart, (self._row, self._col)])
        return (a, b)

    @property
    def pending(self) -> str:
        return "".join(k if len(k) == 1 else f"<{k}>" for k in self._pend)

    @property
    def cmdline(self) -> str:
        return self._cmd

    @property
    def cmdkind(self) -> str:
        return self._cmd_kind

    @property
    def message(self) -> str:
        return self._msg

    @property
    def registers(self) -> dict[str, str]:
        out = {k: v[0] for k, v in self._regs.items()}
        if self._prev is not None and self._prev in self._regs:
            out['"'] = self._regs[self._prev][0]
        return out

    @property
    def recording(self) -> str | None:
        return self._rec

    def feed(self, key: str) -> list[Event]:
        before = (self._ver, self._row, self._col, self._mode)
        self._events = []
        self._abort = False
        self._steps = 0
        key = KEYNAMES.get(key, key)
        try:
            if self._rec is not None and not (
                self._mode == Mode.NORMAL and not self._pend and key == "q"
            ):
                self._rec_keys.append(key)
            self._run([key])
        except Exception as exc:  # noqa: BLE001 - el motor nunca lanza
            self.internal_errors.append(f"{type(exc).__name__}: {exc}")
            self._recover(f"error interno: {type(exc).__name__}")
        self._clamp()
        events = self._events
        if self._ver != before[0]:
            events.insert(0, TextChanged())
        if (self._row, self._col) != before[1:3]:
            events.append(CursorMoved())
        if self._mode != before[3]:
            events.append(ModeChanged(self._mode))
        return events

    # ------------------------------------------------------------ utilities
    def _recover(self, msg: str) -> None:
        self._mode = Mode.NORMAL
        self._pend.clear()
        self._cmd = ""
        self._tx_hold = 0
        self._commit()
        self._msg = msg
        self._events.append(Beep())
        self._queue.clear()
        self._abort = True

    def _beep(self, msg: str = "") -> None:
        if msg:
            self._msg = msg
        if not any(isinstance(e, Beep) for e in self._events):
            self._events.append(Beep())
        self._pend.clear()
        self._queue.clear()
        self._abort = True

    def _line(self, row: int | None = None) -> str:
        return self._lines[self._row if row is None else row]

    def _clamp(self) -> None:
        self._row = max(0, min(self._row, len(self._lines) - 1))
        n = len(self._lines[self._row])
        if self._mode in (Mode.INSERT, Mode.REPLACE):
            hi = n
        elif self._mode in (Mode.VISUAL, Mode.VISUAL_LINE):
            hi = n
            if n and self._col >= n and self._want != BIG and not self._vis_eol_ok():
                hi = n - 1
        else:
            hi = max(0, n - 1)
        self._col = max(0, min(self._col, hi))

    def _vis_eol_ok(self) -> bool:
        return True

    def _first_nonblank(self, row: int) -> int:
        line = self._lines[row]
        i = 0
        while i < len(line) and line[i] in " \t":
            i += 1
        if i >= len(line):
            return max(0, len(line) - 1)
        return i

    def _set_mode(self, mode: Mode) -> None:
        self._mode = mode

    def _coladvance(self, row: int, want: int) -> int:
        n = len(self._lines[row])
        one_more = 1 if self._mode in (Mode.VISUAL, Mode.VISUAL_LINE) else 0
        if want >= BIG:
            return max(0, n - 1 + one_more) if n else 0
        return max(0, min(want, n - 1 + one_more)) if n else 0

    # ---------------------------------------------------------------- undo
    def _touch(self, row: int) -> None:
        if self._tx is None:
            self._tx = _Tx(list(self._lines), row, (self._row, self._col))
        else:
            self._tx.top = min(self._tx.top, row)

    def _splice(self, a: int, b: int, new: list[str]) -> None:
        self._touch(a)
        self._lines[a:b] = new
        if not self._lines:
            self._lines = [""]
        self._ver += 1
        if self._empty_buf and self._lines != [""]:
            self._empty_buf = False

    def _set_line(self, row: int, text: str) -> None:
        if self._lines[row] != text:
            self._splice(row, row + 1, [text])
        else:
            self._touch(row)

    def _commit(self) -> None:
        if self._tx_hold or self._tx is None:
            return
        tx, self._tx = self._tx, None
        self._undo.append(_Undo(tx.before, list(self._lines), tx.top, tx.cursor))
        if len(self._undo) > MAX_UNDO:
            del self._undo[0]
        self._redo.clear()

    def _restore(self, src: list[str], dst: list[str], entry: _Undo) -> None:
        """Aplica `dst` y coloca el cursor como lo hace vim al deshacer o rehacer."""
        top = entry.top
        suf = 0
        while suf < len(src) - top and suf < len(dst) - top and src[-1 - suf] == dst[-1 - suf]:
            suf += 1
        oldsize = len(src) - top - suf
        newsize = len(dst) - top - suf
        lnum = entry.cursor[0] + 1  # 1-based
        top1 = top  # línea (1-based) justo encima del cambio
        cur = self._row + 1
        if top1 <= lnum <= top1 + newsize + 1:
            cur = lnum
            use_saved = True
        else:
            use_saved = False
            i = 0
            while i < newsize and i < oldsize and src[top + i] == dst[top + i]:
                i += 1
            if i == newsize:
                cur = top1 + 1 if False else top1
                cur = max(cur, 1)
            elif i < newsize:
                cur = top1 + i + 1
        self._lines = list(dst)
        self._ver += 1
        if entry.cursor[0] + 1 + 1 == cur and cur > 1:
            cur -= 1
        if cur <= len(self._lines):
            self._row = cur - 1
            if use_saved or entry.cursor[0] + 1 == cur:
                self._col = entry.cursor[1]
            else:
                self._col = self._first_nonblank(self._row)
        else:
            self._row = len(self._lines) - 1
            self._col = 0

    def _do_undo(self, count: int) -> None:
        self._commit()
        done = 0
        for _ in range(count):
            if not self._undo:
                break
            e = self._undo.pop()
            self._restore(e.after, e.before, e)
            self._redo.append(e)
            done += 1
        if not done:
            self._msg = "ya está en el cambio más antiguo"
            self._events.append(Beep())
        else:
            self._want = self._col

    def _do_redo(self, count: int) -> None:
        self._commit()
        done = 0
        for _ in range(count):
            if not self._redo:
                break
            e = self._redo.pop()
            self._restore(e.before, e.after, e)
            self._undo.append(e)
            done += 1
        if not done:
            self._msg = "ya está en el cambio más reciente"
            self._events.append(Beep())
        else:
            self._want = self._col

    # ----------------------------------------------------------- key pump
    def _run(self, keys: list[str], replay: bool = False) -> None:
        outer = self._queue
        self._queue = deque(keys)
        if replay:
            self._replaying += 1
        try:
            while self._queue and not self._abort:
                self._steps += 1
                if self._steps > MAX_STEPS:
                    self._beep("macro demasiado larga")
                    break
                self._dispatch(self._queue.popleft())
        finally:
            if replay:
                self._replaying -= 1
            self._queue = outer
        if self._abort:
            outer.clear()

    def _dispatch(self, key: str) -> None:
        m = self._mode
        if m == Mode.INSERT or m == Mode.REPLACE:
            self._insert_key(key)
        elif m == Mode.COMMAND:
            self._cmd_key(key)
        else:
            self._normal_key(key)
        if self._mode in (Mode.NORMAL, Mode.VISUAL, Mode.VISUAL_LINE) and not self._pend:
            self._commit()

    # ------------------------------------------------------- normal parser
    def _normal_key(self, key: str) -> None:
        if key == "escape":
            if self._mode != Mode.NORMAL:
                self._exit_visual()
            self._pend.clear()
            return
        if not self._pend:
            self._msg = ""
        self._pend.append(key)
        status, cmd = self._parse(self._pend)
        if status == "more":
            return
        self._pend.clear()
        if status == "bad" or cmd is None:
            self._beep("comando no soportado")
            return
        self._keep_want = False
        self._want0 = self._want
        self._shift_want = None
        self._is_motion = False
        self._execute(cmd)
        if self._mode in (Mode.NORMAL, Mode.VISUAL, Mode.VISUAL_LINE):
            self._clamp()
            if (
                not self._keep_want
                and not self._is_motion
                and cmd.name not in NOWANT
                and not self._abort
            ):
                self._want = self._col

    def _parse(self, keys: list[str]) -> tuple[str, Cmd | None]:
        n = len(keys)
        i = 0
        reg: str | None = None
        c1: int | None = None
        visual = self._mode in (Mode.VISUAL, Mode.VISUAL_LINE)
        while True:
            if i >= n:
                return "more", None
            k = keys[i]
            if k == '"':
                if i + 1 >= n:
                    return "more", None
                if not VALID_REG.match(keys[i + 1]):
                    return "bad", None
                reg = keys[i + 1]
                i += 2
                continue
            if len(k) == 1 and k.isdigit() and (k != "0" or c1 is not None):
                c1 = min((c1 or 0) * 10 + int(k), MAX_COUNT)
                i += 1
                continue
            break
        body_start = i
        k = keys[i]
        if k == "g":
            if i + 1 >= n:
                return "more", None
            k = "g" + keys[i + 1]
            i += 1
        i += 1
        # operadores
        op = None
        if k in OPS and not visual:
            op = k
        elif k in GOPS and not visual:
            op = GOPS[k]
        if op is not None:
            c2: int | None = None
            while True:
                if i >= n:
                    return "more", None
                t = keys[i]
                if len(t) == 1 and t.isdigit() and (t != "0" or c2 is not None):
                    c2 = min((c2 or 0) * 10 + int(t), MAX_COUNT)
                    i += 1
                    continue
                break
            total = (
                c1 * c2 if (c1 is not None and c2 is not None) else (c1 if c1 is not None else c2)
            )
            if total is not None:
                total = min(total, MAX_COUNT)
            t = keys[i]
            sym = k[1:] if k.startswith("g") else k
            if t == k[-1] or (k.startswith("g") and t == "g" and i + 1 < n and keys[i + 1] == sym):
                if k.startswith("g") and t == "g":
                    if i + 1 >= n:
                        return "more", None
                    i += 1
                return "ok", Cmd(reg, total, op, "line", None, keys[body_start : i + 1])
            if t in ("i", "a"):
                if i + 1 >= n:
                    return "more", None
                return "ok", Cmd(reg, total, op, t + keys[i + 1], None, keys[body_start : i + 2])
            if t == "g":
                if i + 1 >= n:
                    return "more", None
                t = "g" + keys[i + 1]
                i += 1
            if t in NEEDARG:
                if i + 1 >= n:
                    return "more", None
                return "ok", Cmd(reg, total, op, t, keys[i + 1], keys[body_start : i + 2])
            if (t in MOTIONS and t not in (" ", "backspace")) or t in (
                "gg",
                "ge",
                "gE",
                "gj",
                "gk",
                "g_",
                "/",
                "?",
            ):
                return "ok", Cmd(reg, total, op, t, None, keys[body_start : i + 1])
            return "bad", None
        # sin operador
        if k in NEEDARG or k in ("r", "m", "'", "`", "@"):
            if i >= n:
                return "more", None
            return "ok", Cmd(reg, c1, None, k, keys[i], keys[body_start : i + 1])
        if k == "q":
            if self._rec is not None:
                return "ok", Cmd(reg, c1, None, "q", None, [k])
            if i >= n:
                return "more", None
            return "ok", Cmd(reg, c1, None, "q", keys[i], keys[body_start : i + 1])
        if k in ("Z", "z"):
            if i >= n:
                return "more", None
            return "ok", Cmd(reg, c1, None, "Z" + keys[i], None, keys[body_start : i + 1])
        return "ok", Cmd(reg, c1, None, k, None, keys[body_start:i])

    # ------------------------------------------------------------ execute
    def _execute(self, cmd: Cmd) -> None:
        name = cmd.name
        visual = self._mode in (Mode.VISUAL, Mode.VISUAL_LINE)
        if cmd.op is not None:
            self._exec_operator(cmd)
            return
        if visual:
            self._exec_visual(cmd)
            return
        if (
            name in MOTIONS
            or name in ("gg", "ge", "gE", "gj", "gk", "g_", "space", "backspace")
            or name in NEEDARG
        ):
            self._exec_motion(cmd)
            return
        self._exec_action(cmd)

    def _apply_motion(self, mot: Mot) -> None:
        self._row, self._col = mot.row, mot.col
        self._clamp()
        if not mot.vertical:
            self._want = mot.want if mot.want is not None else self._col
        elif mot.want is not None:
            self._want = mot.want

    def _exec_motion(self, cmd: Cmd) -> None:
        self._is_motion = True
        mot = self._motion(cmd.name, cmd.arg, cmd.count, None)
        if mot is None:
            if cmd.name in ("n", "N", "*", "#"):
                self._want = self._col
            self._beep()
            return
        self._apply_motion(mot)
        if mot.fail:
            self._beep()

    # -------------------------------------------------------------- motions
    def _motion(self, key: str, arg: str | None, count: int | None, op: str | None) -> Mot | None:
        n1 = count if count is not None else 1
        row, col = self._row, self._col
        lines = self._lines
        visual = self._mode in (Mode.VISUAL, Mode.VISUAL_LINE)
        line = lines[row]
        if key == "backspace":
            r, c = row, col
            moved = 0
            for _ in range(n1):
                if c > 0:
                    c -= 1
                elif r > 0:
                    r -= 1
                    c = max(0, len(lines[r]) - (0 if op else 1))
                else:
                    break
                moved += 1
            return Mot(r, c) if moved else None
        if key in ("h", "left"):
            if col == 0:
                return Mot(row, col) if op else None
            return Mot(row, max(0, col - n1))
        if key in ("space", " "):
            r, c = row, col
            moved = 0
            for _ in range(n1):
                if c < len(lines[r]) - 1:
                    c += 1
                elif r < len(lines) - 1:
                    r += 1
                    c = 0
                else:
                    break
                moved += 1
            if not moved and op:
                return Mot(row, col, inclusive=bool(line))
            return Mot(r, c) if moved else None
        if key in ("l", "right"):
            past = visual
            limit = len(line) if past else len(line) - 1
            if col >= limit:
                if op is None:
                    if key in ("space", " ") and row < len(lines) - 1:
                        return Mot(row + 1, 0)
                    return None
                return Mot(row, col, inclusive=bool(line) and True)
            new = min(col + n1, limit)
            if op is not None and col + n1 > limit and line:
                return Mot(row, limit, inclusive=True)
            return Mot(row, new)
        if key in ("j", "k", "down", "up", "gj", "gk", "+", "-", "_", "enter"):
            down = key in ("j", "down", "gj", "+", "enter")
            if key == "_":
                n = n1 - 1
                down = True
            else:
                n = n1
            if n > 0:
                if down:
                    if row >= len(lines) - 1:
                        return None
                    new = min(row + n, len(lines) - 1)
                else:
                    if row == 0:
                        return None
                    new = max(row - n, 0)
            else:
                new = row
            if key in ("+", "-", "_", "enter"):
                return Mot(new, self._first_nonblank(new), linewise=True)
            return Mot(new, self._coladvance(new, self._want), linewise=True, vertical=True)
        if key == "0":
            return Mot(row, 0)
        if key == "^":
            i = 0
            while i < len(line) and line[i] in " \t":
                i += 1
            return Mot(row, min(i, max(0, len(line) - 1)) if i >= len(line) else i)
        if key == "$":
            new = row + n1 - 1
            if n1 > 1 and row >= len(lines) - 1:
                self._want = BIG
                return None
            new = min(new, len(lines) - 1)
            nl = len(lines[new])
            c = max(0, nl - 1 + (1 if visual else 0)) if nl else 0
            return Mot(new, c, inclusive=True, want=BIG)
        if key == "|":
            return Mot(row, min(n1 - 1, max(0, len(line) - 1)))
        if key in ("w", "W", "e", "E"):
            big = key in "WE"
            word_end = key in "eE"
            inclusive = word_end
            stop = False
            if not word_end and op == "c":
                ch = line[col] if col < len(line) else ""
                if ch and ch not in " \t":
                    inclusive = True
                    word_end = True
                    stop = True
            c = Cur(lines, (row, col), big)
            if word_end:
                ok = end_word(c, n1, stop, False)
            else:
                ok = fwd_word(c, n1, op is not None)
            if (row, col) < c.pos:
                if c.col > 0 and c.ch() == "" and not visual:
                    c.col -= 1
                    inclusive = True
            return Mot(c.row, c.col, inclusive=inclusive, fail=not ok and op is None)
        if key in ("b", "B"):
            c = Cur(lines, (row, col), key == "B")
            ok = bck_word(c, n1, False)
            return Mot(c.row, c.col, fail=not ok)
        if key in ("ge", "gE"):
            c = Cur(lines, (row, col), key == "gE")
            ok = bckend_word(c, n1, False)
            return Mot(c.row, c.col, inclusive=True, fail=not ok)
        if key in ("f", "F", "t", "T", ";", ","):
            return self._find_char(key, arg, n1)
        if key in ("G", "gg"):
            if key == "G":
                new = (count - 1) if count is not None else len(lines) - 1
            else:
                new = (count - 1) if count is not None else 0
            new = max(0, min(new, len(lines) - 1))
            return Mot(new, self._coladvance(new, self._want), linewise=True, vertical=True)
        if key == "g_":
            new = row + n1 - 1
            if new > len(lines) - 1:
                return None
            ln = lines[new].rstrip(" \t")
            return Mot(new, max(0, len(ln) - 1), inclusive=True)
        if key == "%":
            if count is not None:
                if count > 100:
                    return None
                new = (count * len(lines) + 99) // 100 - 1
                new = max(0, min(new, len(lines) - 1))
                return Mot(new, self._coladvance(new, self._want), linewise=True)
            p = match_pair(lines, (row, col))
            if p is None:
                return None
            return Mot(p[0], p[1], inclusive=True)
        if key in ("}", "{"):
            r = find_paragraph(lines, row, key == "}", n1)
            if r is None:
                return None
            new, incl = r
            if incl:
                return Mot(new, max(0, len(lines[new]) - 1), inclusive=True)
            return Mot(new, 0)
        if key in ("n", "N", "*", "#"):
            return self._search_motion(key, n1)
        return None

    def _find_char(self, key: str, arg: str | None, n1: int) -> Mot | None:
        row, col = self._row, self._col
        line = self._lines[row]
        stop = True
        if key in (";", ","):
            if self._last_find is None:
                return None
            cmdk, ch = self._last_find
            if key == ",":
                cmdk = cmdk.swapcase()
            if cmdk in ("t", "T") and n1 == 1:
                stop = False
        else:
            if arg is None:
                return None
            cmdk, ch = key, arg
            if len(ch) != 1:
                return None
            self._last_find = (cmdk, ch)
        forward = cmdk in ("f", "t")
        c = col
        for _ in range(n1):
            while True:
                if forward:
                    c += 1
                    if c >= len(line):
                        return None
                else:
                    if c == 0:
                        return None
                    c -= 1
                if line[c] == ch and stop:
                    break
                stop = True
        if cmdk in ("t", "T"):
            c += -1 if forward else 1
        return Mot(row, c, inclusive=forward)

    def _search_motion(self, key: str, n1: int) -> Mot | None:
        if key in ("*", "#"):
            line = self._line()
            i = self._col
            while i < len(line) and not _is_word(line[i]):
                i += 1
            if i < len(line):
                s = i
                while s > 0 and _is_word(line[s - 1]):
                    s -= 1
                e = i
                while e < len(line) and _is_word(line[e]):
                    e += 1
                word = line[s:e]
                pat = "\\<" + word + "\\>"
                start = (self._row, s)
            else:
                i = self._col
                while i < len(line) and line[i] in " \t":
                    i += 1
                if i >= len(line):
                    self._msg = "E348: no hay cadena bajo el cursor"
                    return None
                kw = _is_word(line[i])
                s = i
                while s > 0 and line[s - 1] not in " \t" and _is_word(line[s - 1]) == kw:
                    s -= 1
                e = i
                while e < len(line) and line[e] not in " \t" and _is_word(line[e]) == kw:
                    e += 1
                word = line[s:e]
                pat = re.sub(r"([\\/.*$^~\[\]])", r"\\\1", word)
                start = (self._row, s)
            forward = key == "*"
            self._last_search = (pat, forward)
            return self._do_search(pat, forward, n1, start)
        if self._last_search is None:
            self._msg = "E35: no hay expresión regular previa"
            return None
        pat, fwd = self._last_search
        return self._do_search(pat, fwd if key == "n" else not fwd, n1, (self._row, self._col))

    def _do_search(self, pat: str, forward: bool, n1: int, start: Pos) -> Mot | None:
        rx, literal = srch.translate(pat)
        pos = start
        for _ in range(n1):
            r = (
                srch.find_forward(self._lines, rx, pos)
                if forward
                else srch.find_backward(self._lines, rx, pos)
            )
            if r is None:
                self._msg = f"E486: patrón no encontrado: {pat}"
                return None
            pos = r[0]
        return Mot(pos[0], pos[1])

    # ------------------------------------------------------------ operators
    def _exec_operator(self, cmd: Cmd) -> None:
        op = cmd.op
        if op is None:
            return
        name = cmd.name
        n1 = cmd.count if cmd.count is not None else 1
        row, col = self._row, self._col
        if name in ("/", "?"):
            self._stash = cmd
            self._enter_cmdline(name)
            return
        use_one = name in USE_ONE
        if name == "line":
            if row + n1 - 1 > len(self._lines) - 1 and n1 > 1 and row == len(self._lines) - 1:
                self._beep()
                return
            last = min(row + n1 - 1, len(self._lines) - 1)
            if op != "y":
                self._record_dot(cmd)
            if op in ("c", "~", "u", "U"):
                fnb = self._first_nonblank(last) if self._lines[last] else 0
                self._col = col if last > row else min(col, fnb)
            elif op in ("d", ">", "<"):
                self._col = self._coladvance(last, self._want)
                self._col = self._coladvance(row, self._want)
            self._operate(op, (row, self._col if op != "y" else col), (last, col), True, False, cmd)
            return
        if name[0] in ("i", "a") and len(name) == 2:
            obj = textobj.find(self._lines, (row, col), n1, name[0], name[1])
            if obj is None:
                self._want = self._col
                self._beep()
                return
            if obj.fail:
                self._row, self._col = obj.end
                self._clamp()
                self._want = self._col
                self._beep()
                return
            end = obj.end
            if op != "y":
                self._record_dot(cmd)
            self._operate(op, obj.start, end, obj.linewise, obj.inclusive, cmd, obj_cursor=True)
            return
        self._want0_override = False
        mot = self._motion(name, cmd.arg, cmd.count, op)
        if mot is None:
            self._beep()
            return
        if mot.fail:
            self._row, self._col = mot.row, mot.col
            self._clamp()
            self._beep()
            return
        self._shift_want = BIG if (mot.want == BIG and not mot.linewise) else None
        if op != "y":
            self._record_dot(cmd)
        self._operate(
            op, (row, col), (mot.row, mot.col), mot.linewise, mot.inclusive, cmd, use_one=use_one
        )

    def _operate(
        self,
        op: str,
        start: Pos,
        end: Pos,
        linewise: bool,
        inclusive: bool,
        cmd: Cmd | None,
        use_one: bool = False,
        visual: bool = False,
        obj_cursor: bool = False,
        reg: str | None = None,
        shift_amount: int = 1,
    ) -> None:
        if cmd is not None:
            reg = cmd.reg
        lines = self._lines
        if (start[0] > end[0]) if (linewise and op == "y") else (start > end):
            start, end = end, start
        adjusted = False
        if not linewise and not inclusive and not visual and end[1] == 0 and end[0] > start[0]:
            adjusted = True
            er = end[0] - 1
            if lines[start[0]][: start[1]].strip(" \t") == "":
                linewise = True
                end = (er, 0)
            else:
                ln = len(lines[er])
                if ln:
                    end = (er, ln - 1)
                    inclusive = True
                else:
                    end = (er, 0)
        r1, r2 = start[0], end[0]
        if linewise:
            self._operate_lines(
                op, r1, r2, start, reg, cmd, use_one, shift_amount, visual, adjusted
            )
            return
        # región de caracteres [start, stop)
        if inclusive:
            stop = (end[0], min(end[1] + 1, len(lines[end[0]])))
            if visual and end[1] >= len(lines[end[0]]):
                stop = (end[0] + 1, 0) if end[0] < len(lines) - 1 else (end[0], len(lines[end[0]]))
        else:
            stop = (end[0], min(end[1], len(lines[end[0]])))
        if op == "d" and not visual and r2 > r1 and cmd is not None:
            tail = lines[stop[0]][stop[1] :] if stop[1] <= len(lines[stop[0]]) else ""
            ptr = lines[end[0]][end[1] :]
            if ptr and inclusive:
                ptr = ptr[1:]
            if ptr.strip(" \t") == "" and lines[start[0]][: start[1]].strip(" \t") == "":
                del tail
                self._operate_lines(op, r1, r2, start, reg, cmd, use_one, shift_amount, visual)
                return
        self._operate_chars(op, start, stop, reg, use_one, visual, obj_cursor, inclusive)

    def _region_text(self, start: Pos, stop: Pos) -> str:
        lines = self._lines
        if start[0] == stop[0]:
            return lines[start[0]][start[1] : stop[1]]
        parts = [
            lines[start[0]][start[1] :],
            *lines[start[0] + 1 : stop[0]],
            lines[stop[0]][: stop[1]],
        ]
        return "\n".join(parts)

    def _operate_chars(
        self,
        op: str,
        start: Pos,
        stop: Pos,
        reg: str | None,
        use_one: bool,
        visual: bool,
        obj_cursor: bool,
        inclusive: bool = False,
    ) -> None:
        empty = start == stop
        if empty and op in ("d", "c"):
            self._touch(start[0])
        if empty and op == "c" and inclusive and not visual and not self._empty_buf:
            self._store(reg, "", False, deleting=True, multi=False, use_one=use_one)
        if op == "y":
            self._store(reg, self._region_text(start, stop), False, deleting=False)
            self._row, self._col = start
            return
        if op in ("d", "c"):
            self._row, self._col = start
            if not empty:
                text = self._region_text(start, stop)
                multi = stop[0] > start[0]
                self._store(reg, text, False, deleting=True, multi=multi, use_one=use_one)
                self._delete_chars(start, stop)
            self._row, self._col = start
            if op == "c":
                self._begin_insert()
            return
        if op in (">", "<"):
            self._row, self._col = start
            self._shift(start[0], stop[0], op, 1)
            return
        if op in ("~", "u", "U"):
            self._row, self._col = start
            self._case(op, start, stop)
            self._row, self._col = start
            return

    def _delete_chars(self, start: Pos, stop: Pos) -> None:
        lines = self._lines
        new = lines[start[0]][: start[1]] + lines[stop[0]][stop[1] :]
        self._splice(start[0], stop[0] + 1, [new])

    def _case(self, op: str, start: Pos, stop: Pos) -> None:
        for r in range(start[0], stop[0] + 1):
            line = self._lines[r]
            a = start[1] if r == start[0] else 0
            b = stop[1] if r == stop[0] else len(line)
            seg = line[a:b]
            if op == "~":
                seg = seg.swapcase()
            elif op == "u":
                seg = seg.lower()
            else:
                seg = seg.upper()
            self._set_line(r, line[:a] + seg + line[b:])

    def _operate_lines(
        self,
        op: str,
        r1: int,
        r2: int,
        start: Pos,
        reg: str | None,
        cmd: Cmd | None,
        use_one: bool,
        shift_amount: int,
        visual: bool,
        adjusted: bool = False,
    ) -> None:
        lines = self._lines
        text = "\n".join(lines[r1 : r2 + 1]) + "\n"
        if self._empty_buf and lines == [""] and op == "y":
            self._store(reg, "\n", True, deleting=False)
            return
        if self._empty_buf and lines == [""] and op in ("d", "c"):
            if op == "c":
                self._row, self._col = 0, 0
                self._begin_insert()
            return
        if op == "y":
            self._store(reg, text, True, deleting=False)
            self._row, self._col = start[0] if start[0] <= r1 else r1, start[1]
            self._row = r1
            return
        if op != "y":
            self._row, self._col = r1, start[1] if start[0] == r1 else self._col
        if op == "d":
            self._store(reg, text, True, deleting=True, multi=True, use_one=use_one)
            whole = r1 == 0 and r2 == len(lines) - 1
            self._splice(r1, r2 + 1, [])
            if whole:
                self._empty_buf = True
            self._row = min(r1, len(self._lines) - 1)
            if adjusted:
                self._col = self._first_nonblank(self._row)
            else:
                self._col = self._coladvance(self._row, self._want0)
            return
        if op == "c":
            self._store(reg, text, True, deleting=True, multi=True, use_one=use_one)
            indent = re.match(r"[ \t]*", lines[r1]).group(0)  # type: ignore[union-attr]
            self._splice(r1, r2 + 1, [indent])
            self._row, self._col = r1, len(indent)
            self._begin_insert()
            self._ai_row = r1 if indent else None
            return
        if op in (">", "<"):
            self._shift(r1, r2, op, shift_amount)
            return
        if op in ("~", "u", "U"):
            self._case(op, (r1, 0), (r2, len(lines[r2])))
            self._row, self._col = start
            if not visual:
                self._row = r1
            return

    def _shift(self, r1: int, r2: int, op: str, amount: int) -> None:
        self._touch(r1)
        if all(not self._lines[r] for r in range(r1, r2 + 1)):
            self._row, self._col = r1, 0
            return
        for r in range(r1, r2 + 1):
            line = self._lines[r]
            if not line:
                continue
            m = re.match(r"[ \t]*", line)
            lead = m.group(0)  # type: ignore[union-attr]
            width = 0
            for ch in lead:
                width = width + (TABSTOP - width % TABSTOP) if ch == "\t" else width + 1
            width = (
                width + SHIFTWIDTH * amount if op == ">" else max(0, width - SHIFTWIDTH * amount)
            )
            self._set_line(r, " " * width + line[len(lead) :])
        self._row = r1
        w = self._shift_want if self._shift_want is not None else self._want0
        self._shift_want = None
        self._col = self._coladvance(r1, w)

    # ------------------------------------------------------------ registers
    def _store(
        self,
        reg: str | None,
        text: str,
        linewise: bool,
        deleting: bool,
        multi: bool = False,
        use_one: bool = False,
    ) -> None:
        if reg == "_":
            return
        named = reg not in (None, '"')
        if not deleting:
            if named:
                self._put_named(reg, text, linewise)  # type: ignore[arg-type]
            else:
                self._regs["0"] = (text, linewise)
                self._prev = "0"
            return
        if named:
            self._put_named(reg, text, linewise)  # type: ignore[arg-type]
        if linewise or multi or use_one:
            for i in range(9, 1, -1):
                if str(i - 1) in self._regs:
                    self._regs[str(i)] = self._regs[str(i - 1)]
            self._regs["1"] = (text, linewise)
            if not (named and reg is not None and reg.isupper()):
                self._prev = "1"
        if not named and not linewise and not multi:
            self._regs["-"] = (text, linewise)
            self._prev = "-"

    def _put_named(self, reg: str, text: str, linewise: bool) -> None:
        if reg.isupper():
            low = reg.lower()
            old = self._regs.get(low)
            if old is not None:
                otext, olw = old
                if olw or linewise:
                    if not olw:
                        otext += "\n"
                    if not linewise:
                        text += "\n"
                    text, linewise = otext + text, True
                else:
                    text, linewise = otext + text, False
            self._regs[low] = (text, linewise)
            self._prev = low
        else:
            self._regs[reg] = (text, linewise)
            self._prev = reg

    def _get_reg(self, reg: str | None) -> tuple[str, bool] | None:
        if reg in (None, '"'):
            if self._prev is None:
                return None
            return self._regs.get(self._prev)
        return self._regs.get((reg or "").lower())

    # -------------------------------------------------------------- actions
    def _record_dot(self, cmd: Cmd, extra: bool = False) -> None:
        if self._replaying:
            return
        self._dot_body = (cmd.reg, list(cmd.body))
        self._dot_vis = None
        if not extra:
            self._dot = (cmd.reg, list(cmd.body), [])
            self._dot_count = cmd.count
        else:
            self._dot_count = cmd.count

    _dot_count: int | None = None
    _dot_vis: tuple[str, int, int, int] | None = None
    _keep_want = False
    _is_motion = False
    _want0 = 0
    _shift_want: int | None = None
    _empty_buf = False

    def _exec_action(self, cmd: Cmd) -> None:
        name = cmd.name
        n1 = cmd.count if cmd.count is not None else 1
        row, col = self._row, self._col
        lines = self._lines
        line = lines[row]
        if name in ("x", "X", "D", "C", "Y", "s", "S"):
            alias = {
                "x": ("d", "l"),
                "X": ("d", "h"),
                "D": ("d", "$"),
                "C": ("c", "$"),
                "Y": ("y", "$"),
                "s": ("c", "l"),
                "S": ("c", "line"),
            }[name]
            if name in ("x", "X", "s") and not line:
                if name == "s":
                    self._record_dot(cmd)
                    self._begin_insert()
                    return
                self._record_dot(cmd)
                self._touch(row)
                return
            sub = Cmd(cmd.reg, cmd.count, alias[0], alias[1], None, list(cmd.body))
            if name == "D" and cmd.count and cmd.count > 1:
                pass
            if name == "D" and not line and n1 == 1:
                self._touch(row)
                return
            self._exec_operator(sub)
            return
        if name == "p" or name == "P":
            self._put(cmd, name == "P")
            return
        if name == "u":
            self._do_undo(n1)
            return
        if name == "ctrl+r":
            self._do_redo(n1)
            return
        if name == ".":
            self._repeat(cmd)
            return
        if name == "~":
            if not line:
                self._beep()
                return
            end = min(col + n1, len(line))
            self._record_dot(cmd)
            self._case("~", (row, col), (row, end))
            self._col = min(end, len(line) - 1)
            self._want = self._col
            return
        if name == "r":
            self._replace_chars(cmd)
            return
        if name == "J":
            self._join(n1 if n1 >= 2 else 2, cmd)
            return
        if name in ("i", "a", "I", "A", "o", "O", "R"):
            self._insert_cmd(cmd)
            return
        if name == "v":
            self._vstart = (row, col)
            self._set_mode(Mode.VISUAL)
            return
        if name == "V":
            self._vstart = (row, col)
            self._set_mode(Mode.VISUAL_LINE)
            return
        if name == ":":
            self._enter_cmdline(":")
            return
        if name in ("/", "?"):
            self._stash = None
            self._enter_cmdline(name)
            return
        if name == "q":
            self._macro_record(cmd)
            return
        if name == "@":
            self._macro_play(cmd)
            return
        if name in ("gJ",):
            self._join(n1 if n1 >= 2 else 2, cmd, spaces=False)
            return
        if name.startswith("z"):
            self._beep(f"comando z no soportado: {name}")
            return
        if name in ("ZZ",):
            self._events.extend([SaveRequested(), QuitRequested(False)])
            return
        if name == "ZQ":
            self._events.append(QuitRequested(True))
            return
        if name == "ctrl+v":
            self._beep("bloque visual no soportado")
            return
        self._beep(f"tecla no soportada: {name}")

    # ------------------------------------------------------------------ put
    def _put(self, cmd: Cmd, before: bool) -> None:
        n1 = cmd.count if cmd.count is not None else 1
        self._record_dot(cmd)
        got = self._get_reg(cmd.reg)
        if got is None:
            self._touch(self._row)
            self._beep("E353: registro vacío")
            return
        text, linewise = got
        row, col = self._row, self._col
        if linewise:
            body = text[:-1] if text.endswith("\n") else text
            new = body.split("\n") * n1
            at = row if before else row + 1
            self._splice(at, at, new)
            self._row = at
            self._col = self._first_nonblank(at)
            self._want = self._col
            return
        line = self._lines[row]
        at_col = col if before or not line else col + 1
        pieces = text * n1 if "\n" not in text else None
        if pieces is not None:
            new_line = line[:at_col] + pieces + line[at_col:]
            self._set_line(row, new_line)
            self._col = at_col + len(pieces) - 1 if pieces else col
            self._want = self._col
            return
        full = text * n1
        parts = full.split("\n")
        head, tail = line[:at_col], line[at_col:]
        newl = [head + parts[0], *parts[1:-1], parts[-1] + tail]
        self._splice(row, row + 1, newl)
        self._row, self._col = row, at_col
        self._want = self._col

    # ------------------------------------------------------------ r, J, dot
    def _replace_chars(self, cmd: Cmd) -> None:
        n1 = cmd.count if cmd.count is not None else 1
        row, col = self._row, self._col
        line = self._line()
        ch = cmd.arg
        if ch is None or ch == "escape":
            return
        if col + n1 > len(line):
            self._beep()
            return
        self._record_dot(cmd)
        if ch == "enter":
            before, after = line[:col], line[col + n1 :].lstrip(" \t")
            indent = re.match(r"[ \t]*", before).group(0)  # type: ignore[union-attr]
            ai_want = len(indent) if not after else None
            if not after:
                indent = ""
            self._splice(row, row + 1, [before, indent + after])
            self._row, self._col = row + 1, max(0, len(indent) - 1)
            self._want = self._col if ai_want is None else ai_want
            return
        if len(ch) != 1:
            self._beep()
            return
        self._set_line(row, line[:col] + ch * n1 + line[col + n1 :])
        self._col = col + n1 - 1
        self._want = self._col

    def _join(self, count: int, cmd: Cmd | None, spaces: bool = True) -> None:
        row = self._row
        last = len(self._lines) - 1
        if row + count - 1 > last:
            if count <= 2:
                self._beep()
                return
            count = last - row + 1
        if cmd is not None:
            self._record_dot(cmd)
        self._join_lines(row, count, spaces)

    def _join_lines(self, row: int, count: int, spaces: bool = True) -> None:
        lines = self._lines
        out = lines[row]
        endc = out[-1] if out else ""
        col = 0
        for t in range(1, count):
            nxt = lines[row + t]
            sp = 0
            if spaces:
                nxt = nxt.lstrip(" \t")
                if nxt and nxt[0] != ")" and out and endc != "\t" and endc != " ":
                    sp = 1
            out = out + (" " * sp) + nxt
            col = len(out) - len(nxt) - sp
            endc = nxt[-1] if nxt else ""
        self._splice(row, row + count, [out])
        self._row = row
        self._col = col
        self._clamp()
        self._want = self._col

    def _repeat(self, cmd: Cmd) -> None:
        if self._dot is None:
            self._beep()
            return
        reg, body, ins = self._dot
        if self._dot_vis is not None:
            kind, nl, ncols, endcol = self._dot_vis
            row, col = self._row, self._col
            last = min(row + nl - 1, len(self._lines) - 1)
            self._vstart = (row, col)
            if kind == "V":
                self._row = last
                self._set_mode(Mode.VISUAL_LINE)
            else:
                self._row = last
                if ncols >= BIG:
                    self._col = BIG
                else:
                    self._col = col + ncols - 1 if nl == 1 else endcol
                self._set_mode(Mode.VISUAL)
            self._clamp()
            saved_vis = self._dot_vis
            self._tx_hold += 1
            try:
                self._run([*(['"', reg] if reg else []), *body, *ins], replay=True)
            finally:
                self._tx_hold -= 1
            self._dot = (reg, body, ins)
            self._dot_vis = saved_vis
            return
        count = cmd.count if cmd.count is not None else self._dot_count
        keys: list[str] = []
        if reg:
            keys += ['"', reg]
        if count is not None:
            keys += list(str(count))
        keys += body + ins
        saved = self._dot
        saved_count = self._dot_count
        self._tx_hold += 1
        try:
            self._run(keys, replay=True)
        finally:
            self._tx_hold -= 1
        self._dot = saved
        self._dot_count = count if cmd.count is not None else saved_count
        if cmd.count is not None:
            self._dot_count = cmd.count

    # --------------------------------------------------------------- macros
    def _macro_record(self, cmd: Cmd) -> None:
        if self._rec is not None:
            keys = self._rec_keys
            text = "".join(CTRL_TEXT.get(k, k) if len(k) > 1 else k for k in keys)
            reg = self._rec
            self._rec = None
            self._rec_keys = []
            if reg.isupper():
                self._put_named(reg, text, False)
            else:
                self._regs[reg.lower()] = (text, False)
            return
        reg = cmd.arg or ""
        if not re.match(r"^[a-zA-Z0-9\"]$", reg):
            self._beep("registro no válido")
            return
        self._rec = reg
        self._rec_keys = []

    def _macro_play(self, cmd: Cmd) -> None:
        reg = cmd.arg or ""
        n1 = cmd.count if cmd.count is not None else 1
        if reg == "@":
            if self._last_macro is None:
                self._beep("E748: no hay un registro de macro previo")
                return
            reg = self._last_macro
        got = self._get_reg(reg if reg != '"' else None)
        if got is None:
            self._beep("registro vacío")
            return
        self._last_macro = reg
        text = got[0]
        keys: list[str] = []
        for ch in text:
            keys.append(TEXT_CTRL.get(ch, ch))
        if got[1] and keys and keys[-1] == "\n":
            keys[-1] = "enter"
        keys = ["enter" if k == "\n" else k for k in keys]
        self._tx_hold += 1
        try:
            self._run(keys * n1, replay=True)
        finally:
            self._tx_hold -= 1

    # ---------------------------------------------------------------- insert
    def _insert_cmd(self, cmd: Cmd) -> None:
        name = cmd.name
        col = self._col
        line = self._line()
        n1 = cmd.count if cmd.count is not None else 1
        self._record_dot(cmd)
        self._ins_open = None
        if name == "i":
            pass
        elif name == "a":
            self._col = min(col + 1, len(line)) if line else 0
        elif name == "I":
            i = 0
            while i < len(line) and line[i] in " \t":
                i += 1
            self._col = i
        elif name == "A":
            self._col = len(line)
        elif name in ("o", "O"):
            self._open_line(name == "o")
            self._ins_open = name
        elif name == "R":
            self._begin_insert(replace=True)
            return
        self._begin_insert(count=n1)

    def _open_line(self, below: bool) -> None:
        row = self._row
        line = self._lines[row]
        indent = re.match(r"[ \t]*", line).group(0)  # type: ignore[union-attr]
        at = row + 1 if below else row
        self._splice(at, at, [indent])
        self._row, self._col = at, len(indent)
        self._ai_row = at if indent else None

    def _begin_insert(self, count: int | None = None, replace: bool = False) -> None:
        self._set_mode(Mode.REPLACE if replace else Mode.INSERT)
        self._ins_count = 1 if count is None else count
        if count is None:
            self._ins_open = None
        self._ins_keys = []
        self._ins_start = (self._row, self._col)
        self._rep_stack = []
        self._ins_literal = False
        self._ins_regwait = False
        self._tx_hold = max(self._tx_hold, 0)
        self._insert_hold = True
        self._tx_hold += 1

    _insert_hold = False
    _ins_start: Pos = (0, 0)

    def _break_undo(self) -> None:
        self._tx_hold -= 1
        self._commit()
        self._tx_hold += 1

    def _end_insert_tx(self) -> None:
        if self._insert_hold:
            self._insert_hold = False
            self._tx_hold -= 1

    def _insert_key(self, key: str) -> None:
        replace = self._mode == Mode.REPLACE
        row, col = self._row, self._col
        line = self._line()
        if self._ins_literal:
            self._ins_literal = False
            if len(key) == 1:
                self._ins_keys.append(key)
                self._type_char(key, replace)
            return
        if self._ins_regwait:
            self._ins_regwait = False
            got = self._get_reg(key if key != '"' else None)
            if got:
                for ch in got[0]:
                    self._type_char("\n" if ch == "\n" else ch, replace)
            return
        if key == "escape":
            self._finish_insert()
            return
        self._ins_keys.append(key)
        if key == "enter":
            self._enter_key(replace)
        elif key == "backspace":
            self._backspace(replace)
        elif key == "tab":
            step = SHIFTWIDTH if line[:col].strip(" \t") == "" else TABSTOP
            for _ in range(step - (self._col % step)):
                self._type_char(" ", replace)
        elif key == "ctrl+w":
            if col == 0:
                self._backspace(replace)
            else:
                self._break_undo()
                i = col
                while i > 0 and line[i - 1] in " \t":
                    i -= 1
                if i > 0:
                    cls = _is_word(line[i - 1])
                    while i > 0 and line[i - 1] not in " \t" and _is_word(line[i - 1]) == cls:
                        i -= 1
                if row == self._ins_start[0] and i < self._ins_start[1] < col:
                    i = self._ins_start[1]
                self._set_line(row, line[:i] + line[col:])
                self._col = i
        elif key == "ctrl+u":
            if col > 0:
                self._break_undo()
                lo = 0
                if row == self._ins_start[0] and self._ins_start[1] < col:
                    lo = self._ins_start[1]
                else:
                    ind = len(line) - len(line.lstrip(" \t"))
                    lo = min(ind, col) if ind < col else 0
                self._set_line(row, line[:lo] + line[col:])
                self._col = lo
        elif key == "ctrl+v":
            self._ins_literal = True
        elif key == "ctrl+r":
            self._ins_regwait = True
        elif key == "left":
            self._col = max(0, col - 1)
        elif key == "right":
            self._col = min(len(line), col + 1)
        elif key in ("up", "down"):
            new = row + (1 if key == "down" else -1)
            if 0 <= new < len(self._lines):
                self._row = new
                self._col = min(col, len(self._lines[new]))
        elif key == "home":
            self._col = 0
        elif key == "end":
            self._col = len(line)
        elif len(key) == 1:
            self._type_char(key, replace)
        else:
            self._ins_keys.pop()
            self._beep(f"tecla no soportada en inserción: {key}")

    def _type_char(self, ch: str, replace: bool) -> None:
        row, col = self._row, self._col
        line = self._line()
        if ch == "\n":
            self._enter_key(replace)
            return
        self._ai_row = None
        if replace and col < len(line):
            self._rep_stack.append(line[col])
            self._set_line(row, line[:col] + ch + line[col + 1 :])
        else:
            if replace:
                self._rep_stack.append(None)
            self._set_line(row, line[:col] + ch + line[col:])
        self._col = col + 1

    def _enter_key(self, replace: bool) -> None:
        row, col = self._row, self._col
        line = self._line()
        if self._ai_row == row and line.strip(" \t") == "":
            before, after, indent = "", line[col:], line
            after = ""
        else:
            before, after = line[:col], line[col:].lstrip(" \t")
            indent = re.match(r"[ \t]*", before).group(0)  # type: ignore[union-attr]
        if replace:
            self._rep_stack.append("\n")
        self._splice(row, row + 1, [before, indent + after])
        self._row, self._col = row + 1, len(indent)
        self._ai_row = row + 1 if indent and not after else None

    def _backspace(self, replace: bool) -> None:
        row, col = self._row, self._col
        line = self._line()
        if replace:
            if not self._rep_stack:
                if col > 0:
                    in_indent = line[:col].strip(" ") == ""
                    self._col = ((col - 1) // SHIFTWIDTH) * SHIFTWIDTH if in_indent else col - 1
                elif row > 0:
                    self._row, self._col = row - 1, len(self._lines[row - 1])
                return
            orig = self._rep_stack.pop()
            if orig == "\n":
                prev = self._lines[row - 1]
                self._splice(row - 1, row + 1, [prev + line])
                self._row, self._col = row - 1, len(prev)
            elif orig is None:
                self._set_line(row, line[: col - 1] + line[col:])
                self._col = col - 1
            else:
                self._set_line(row, line[: col - 1] + orig + line[col:])
                self._col = col - 1
            return
        if col > 0:
            lo = col - 1
            if line[:col].strip(" ") == "":
                lo = ((col - 1) // SHIFTWIDTH) * SHIFTWIDTH
            self._set_line(row, line[:lo] + line[col:])
            self._col = lo
        elif row > 0:
            prev = self._lines[row - 1]
            self._splice(row - 1, row + 1, [prev + line])
            self._row, self._col = row - 1, len(prev)
        else:
            self._beep()

    def _finish_insert(self) -> None:
        row = self._row
        ai_want: int | None = None
        if self._ai_row == row and self._line().strip(" \t") == "":
            ai_want = self._col
            self._set_line(row, "")
            self._col = 0
        self._ai_row = None
        keys = list(self._ins_keys)
        count = self._ins_count
        if count > 1 and keys:
            for _ in range(count - 1):
                if self._ins_open:
                    self._open_line(True)
                for k in keys:
                    self._ins_replay = True
                    saved = self._ins_keys
                    self._ins_keys = []
                    self._insert_key(k)
                    self._ins_keys = saved
            self._ins_replay = False
            if self._ai_row == self._row and self._line().strip(" \t") == "":
                self._set_line(self._row, "")
                self._col = 0
            self._ai_row = None
        if self._col > 0:
            self._col -= 1
        self._set_mode(Mode.NORMAL)
        self._want = self._col if ai_want is None else ai_want
        if not self._replaying and self._dot_body is not None:
            reg, body = self._dot_body
            self._dot = (reg, body, [*keys, "escape"])
        self._end_insert_tx()
        self._commit()

    # --------------------------------------------------------------- visual
    def _exit_visual(self) -> None:
        self._marks["<"] = min(self._vstart[0], self._row)
        self._marks[">"] = max(self._vstart[0], self._row)
        self._set_mode(Mode.NORMAL)

    def _exec_visual(self, cmd: Cmd) -> None:
        name = cmd.name
        n1 = cmd.count if cmd.count is not None else 1
        linewise_mode = self._mode == Mode.VISUAL_LINE
        if (
            name in MOTIONS
            or name in ("gg", "ge", "gE", "gj", "gk", "g_", "space", "backspace")
            or name in NEEDARG
        ):
            self._exec_motion(cmd)
            return
        anchor = (self._vstart[0], 0) if linewise_mode else self._vstart
        a, b = sorted([anchor, (self._row, self._col)])
        reg = cmd.reg
        alias = {"x": "d", "X": "D", "s": "c", "S": "C", "R": "C", "Y": "Y"}
        name = alias.get(name, name)
        if name == "v":
            if self._mode == Mode.VISUAL:
                self._exit_visual()
            else:
                self._set_mode(Mode.VISUAL)
            return
        if name == "V":
            if self._mode == Mode.VISUAL_LINE:
                self._exit_visual()
            else:
                self._set_mode(Mode.VISUAL_LINE)
            return
        if name == "o" or name == "O":
            self._vstart, (self._row, self._col) = (self._row, self._col), self._vstart
            self._want = self._col
            return
        if name == ":":
            self._exit_visual()
            self._row, self._col = a
            self._enter_cmdline(":")
            self._cmd = "'<,'>"
            return
        if name in ("/", "?"):
            self._stash = None
            self._enter_cmdline(name)
            return
        if name in ("i", "a") or name.startswith(("i", "a")) and len(name) == 2:
            self._beep("objetos de texto en visual no soportados")
            return
        if name in ("D", "C", "Y") or linewise_mode:
            force_line = True
        else:
            force_line = False
        self._exit_visual()
        self._clamp()
        r1, r2 = a[0], b[0]
        if name in ("d", "y", "c", "D", "C", "Y", ">", "<", "~", "u", "U", "J", "r"):
            join_fails = name == "J" and r1 + max(2, r2 - r1 + 1) - 1 > len(self._lines) - 1
            if name not in ("y", "Y") and not self._replaying and not join_fails:
                nl = r2 - r1 + 1
                ncols = b[1] - a[1] + 1 if nl == 1 else b[1] + 1
                if self._want == BIG:
                    ncols = BIG
                kind = "V" if linewise_mode else "v"
                body = [name] if name != "r" else ["r", cmd.arg or "escape"]
                self._dot_vis = (kind, nl, ncols, b[1])
                self._dot_body = (reg, body)
                self._dot = (reg, body, [])
                self._dot_count = None
            self._row, self._col = a
            self._want = self._col
            if name == "J":
                cnt = max(2, r2 - r1 + 1)
                self._row = r1
                if r1 + cnt - 1 > len(self._lines) - 1:
                    self._beep()
                    return
                self._join_lines(r1, cnt)
                return
            if name == "r":
                self._visual_replace(cmd, a, b, force_line)
                return
            op = {"D": "d", "C": "c", "Y": "y"}.get(name, name)
            if op in (">", "<"):
                self._shift(r1, r2, op, n1)
                return
            if force_line:
                self._operate(op, a, (r2, b[1]), True, False, None, visual=True, reg=reg)
            else:
                end = b
                self._operate(op, a, end, False, True, None, visual=True, reg=reg)
            return
        if name in ("p", "P"):
            self._beep("pegar en visual no soportado")
            return
        self._beep(f"tecla no soportada en visual: {name}")

    def _visual_replace(self, cmd: Cmd, a: Pos, b: Pos, linewise: bool) -> None:
        ch = cmd.arg
        if ch is None or len(ch) != 1:
            self._beep()
            return
        for r in range(a[0], b[0] + 1):
            line = self._lines[r]
            lo = 0 if linewise or r > a[0] else a[1]
            hi = len(line) if linewise or r < b[0] else min(b[1] + 1, len(line))
            self._set_line(r, line[:lo] + ch * (hi - lo) + line[hi:])
        self._row, self._col = (a[0], 0) if linewise else a

    # ----------------------------------------------------- command line mode
    def _enter_cmdline(self, kind: str) -> None:
        self._cmd_kind = kind
        self._cmd = ""
        self._cmd_from = self._mode
        self._set_mode(Mode.COMMAND)

    _cmd_from: Mode = Mode.NORMAL

    def _cmd_key(self, key: str) -> None:
        if key == "escape":
            self._cancel_cmd()
        elif key == "backspace":
            if self._cmd:
                self._cmd = self._cmd[:-1]
            else:
                self._cancel_cmd()
        elif key == "enter":
            text = self._cmd
            kind = self._cmd_kind
            self._set_mode(self._cmd_from if kind != ":" else Mode.NORMAL)
            self._cmd = ""
            if kind == ":":
                self._ex(text)
            else:
                self._search_cmd(kind, text)
        elif len(key) == 1:
            self._cmd += key
        elif key == "ctrl+u":
            self._cmd = ""
        elif key == "ctrl+w":
            self._cmd = re.sub(r"\S*\s*$", "", self._cmd)

    def _cancel_cmd(self) -> None:
        self._cmd = ""
        self._stash = None
        back = self._cmd_from if self._cmd_kind != ":" else Mode.NORMAL
        self._set_mode(back)

    def _search_cmd(self, kind: str, text: str) -> None:
        stash, self._stash = self._stash, None
        forward = kind == "/"
        delim = kind
        pat = text
        # el patrón termina en el primer delimitador sin escapar; el resto es un desplazamiento
        i = 0
        while i < len(pat):
            if pat[i] == "\\":
                i += 2
                continue
            if pat[i] == delim:
                break
            i += 1
        offset = pat[i + 1 :] if i < len(pat) else ""
        pat = pat[:i] if i < len(pat) else pat
        if offset:
            self._beep("desplazamiento de búsqueda no soportado")
            return
        if pat == "":
            if self._last_search is None:
                self._beep("E35: no hay expresión regular previa")
                return
            pat = self._last_search[0]
        self._last_search = (pat, forward)
        n1 = (stash.count if stash is not None and stash.count else 1) if stash else 1
        mot = self._do_search(pat, forward, n1, (self._row, self._col))
        if mot is None:
            self._want = self._col
            self._beep()
            return
        if stash is None:
            self._apply_motion(mot)
            return
        self._set_mode(Mode.NORMAL)
        self._want0 = self._want
        if stash.op is None:
            return
        if stash.op != "y" and not self._replaying:
            body = [*stash.body, *text, "enter"]
            self._dot_body = (stash.reg, body)
            self._dot = (stash.reg, body, [])
            self._dot_vis = None
        self._operate(
            stash.op, (self._row, self._col), (mot.row, mot.col), False, False, stash, use_one=True
        )
        if stash.op not in (">", "<") or self._col != self._want:
            self._want = self._col

    # ------------------------------------------------------------------ ex
    def _ex(self, text: str) -> None:
        try:
            cmd = exmod.parse(text, self._row, len(self._lines), self._marks)
            self._ex_run(cmd)
        except exmod.ExError as e:
            self._beep(str(e))

    def _ex_run(self, cmd: exmod.ExCmd) -> None:
        name = cmd.name
        if name == "":
            if cmd.rng.given:
                self._row = cmd.rng.last
                self._col = self._coladvance(self._row, self._want)
            return
        if name in ("w", "write"):
            self._events.append(SaveRequested())
        elif name in ("wq", "x", "xit", "exit"):
            self._events.extend([SaveRequested(), QuitRequested(False)])
        elif name in ("q", "quit"):
            self._events.append(QuitRequested(cmd.bang))
        elif name in ("wa", "wqa", "xa"):
            self._events.append(SaveRequested())
        elif name == "run":
            self._events.append(ExecuteRequested())
        elif name in ("noh", "nohlsearch"):
            pass
        elif name == "s" or name == "substitute":
            self._substitute(cmd)
        elif name in ("d", "delete"):
            r1, r2 = cmd.rng.first, cmd.rng.last
            self._operate_lines("d", r1, r2, (r1, 0), None, None, False, 1, False)
        elif name in ("y", "yank"):
            self._store(
                None, "\n".join(self._lines[cmd.rng.first : cmd.rng.last + 1]) + "\n", True, False
            )
        else:
            self._beep(f"E492: no es un comando del editor: {name}")

    def _substitute(self, cmd: exmod.ExCmd) -> None:
        pat, rep, flags = exmod.split_substitute(cmd.arg)
        if pat == "":
            if self._last_search is None:
                raise exmod.ExError("E35: no hay expresión regular previa")
            pat = self._last_search[0]
        for f in flags:
            if f not in "gi I&":
                raise exmod.ExError(f"E488: indicador no soportado: {f}")
        rx, _ = srch.translate(pat)
        if "i" in flags:
            rx = re.compile(rx.pattern, re.IGNORECASE)
        self._last_search = (pat, True)
        count = 1000
        last_row: int | None = None
        for r in range(cmd.rng.first, cmd.rng.last + 1):
            line = self._lines[r]
            if len(line) > srch.MAX_LINE:
                continue
            out: list[str] = []
            pos = 0
            changed = False
            search_from = 0
            while search_from <= len(line):
                m = rx.search(line, search_from)
                if m is None:
                    break
                changed = True
                out.append(line[pos : m.start()])
                out.append(exmod.expand_replacement(rep, m.group(0)))
                pos = m.end()
                if m.end() == m.start():
                    if m.start() < len(line):
                        out.append(line[m.start()])
                    pos = m.end() + 1
                    search_from = m.end() + 1
                else:
                    search_from = m.end()
                count -= 1
                if "g" not in flags or count <= 0:
                    break
            if changed:
                out.append(line[pos:])
                self._row, self._col = r, 0
                self._set_line(r, "".join(out))
                last_row = r
        if last_row is None:
            raise exmod.ExError(f"E486: patrón no encontrado: {pat}")
        self._row = last_row
        self._col = self._first_nonblank(last_row)
        self._want = self._col


__all__ = ["PAIRS", "VimEngine"]

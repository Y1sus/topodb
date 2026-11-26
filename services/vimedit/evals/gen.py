# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Generador de casos aleatorios (semilla fija) del subconjunto de teclas soportado.
from __future__ import annotations

import random

WORDS = [
    "foo",
    "bar",
    "baz",
    "qux",
    "x1",
    "a_b",
    "end;",
    "...",
    "Hello",
    "WORLD",
    "a",
    "b",
    "i",
    "42",
]
PLAIN_PUNCT = [",", ";", ".", "-", "=", ":"]
BRACKET_BITS = ["(a, b)", "[1, 2]", "{k: v}", "(x (y) z)", "f(a)", "{", "}", "(", ")", "[", "]"]
QUOTE_BITS = ['"a b"', "'c d'", '"x"', "'y z'", '""', '"', "'"]


def make_text(rng: random.Random, kind: str) -> str:
    extra = {"plain": [], "brackets": BRACKET_BITS, "quotes": QUOTE_BITS}[kind]
    lines: list[str] = []
    for _ in range(rng.randint(1, 7)):
        if rng.random() < 0.12:
            lines.append("")
            continue
        parts: list[str] = []
        for _ in range(rng.randint(1, 6)):
            r = rng.random()
            if r < 0.7:
                parts.append(rng.choice(WORDS))
            elif r < 0.85 and extra:
                parts.append(rng.choice(extra))
            else:
                parts.append(rng.choice(PLAIN_PUNCT))
        sep = rng.choice([" ", " ", " ", "  "])
        line = sep.join(parts)
        line = " " * rng.choice([0, 0, 0, 2, 4]) + line
        if rng.random() < 0.1:
            line += " "
        lines.append(line)
    return "\n".join(lines)


MOTIONS = ["h", "j", "k", "l", "w", "W", "b", "B", "e", "E", "0", "^", "$", "gg", "G", "{", "}",
           "ge", "gE", "_", "+", "-"]  # fmt: skip
CHAR_MOTIONS = ["f", "F", "t", "T"]
OBJECTS = ["iw", "aw", "iW", "aW", "ip", "ap"]
BRACKET_OBJECTS = ["i(", "a(", "i)", "ib", "ab", "i[", "a[", "i{", "a{", "iB", "aB"]
QUOTE_OBJECTS = ['i"', 'a"', "i'", "a'"]
OPS = ["d", "c", "y", ">", "<"]
CASE_OPS = ["gu", "gU", "g~"]
INS_TEXT = [
    "x",
    "hello",
    "a b",
    "foo.bar",
    "12",
    "q w e",
    "<Tab>x",
]


def _count(rng: random.Random, p: float = 0.25) -> str:
    return str(rng.randint(2, 4)) if rng.random() < p else ""


def _char(rng: random.Random) -> str:
    return rng.choice("abfoxzq .,(")


def _motion(rng: random.Random, kind: str) -> str:
    r = rng.random()
    if r < 0.2:
        return rng.choice(CHAR_MOTIONS) + _char(rng)
    if r < 0.25:
        return rng.choice([";", ","])
    if r < 0.32 and kind == "brackets":
        return "%"
    return rng.choice(MOTIONS)


PLAIN_ONLY = [" ", "<BS>", "<Left>", "<Right>", "<Up>", "<Down>", "<CR>"]


def _cm(rng: random.Random, kind: str, p: float = 0.25) -> str:
    m = _motion(rng, kind)
    return m if m == "0" else _count(rng, p) + m


def _insert_text(rng: random.Random) -> str:
    t = rng.choice(INS_TEXT)
    if rng.random() < 0.15:
        t += "<CR>" + rng.choice(["z", "yy"])
    if rng.random() < 0.1:
        t += "<BS>"
    return t


def _pattern(rng: random.Random) -> str:
    return rng.choice(
        ["foo", "ba", "a", "\\<b", "x.", "o*b", "^f", "e$", "[ab]", "q", "zzz", "\\<foo\\>"]
    )


def token(rng: random.Random, kind: str, state: dict) -> list[str]:
    """Un comando completo (uno o varios tokens que deben ir juntos)."""
    objs = list(OBJECTS)
    if kind == "brackets":
        objs += BRACKET_OBJECTS
    if kind == "quotes":
        objs += QUOTE_OBJECTS
    r = rng.random()
    if r < 0.22:
        if rng.random() < 0.12:
            return [_count(rng, 0.3) + rng.choice(PLAIN_ONLY)]
        return [_cm(rng, kind)]
    if r < 0.42:
        op = rng.choice(OPS)
        c = _count(rng, 0.2)
        if rng.random() < 0.2:
            return [c + op + op + (_insert_text(rng) + "<Esc>" if op == "c" else "")]
        if rng.random() < 0.3:
            body = rng.choice(objs)
        else:
            body = _cm(rng, kind, 0.15)
        s = c + op + body
        if op == "c":
            s += _insert_text(rng) + "<Esc>"
        return [s]
    if r < 0.46:
        op = rng.choice(CASE_OPS)
        if rng.random() < 0.4:
            return [_count(rng, 0.2) + op + op[-1]]
        safe = rng.choice(["w", "e", "$", "j", "k", "G", "}", "W", "E"])
        return [op + (rng.choice(objs) if rng.random() < 0.3 else _count(rng, 0.15) + safe)]
    if r < 0.5:
        return [
            _count(rng, 0.2)
            + rng.choice(["x", "X", "D", "Y", "~", "J", "p", "P", "u", "<C-r>", "."])
        ]
    if r < 0.55:
        return [rng.choice(["C", "s", "S", "cc"]) + _insert_text(rng) + "<Esc>"]
    if r < 0.63:
        return [_count(rng, 0.2) + rng.choice("iaIAoO") + _insert_text(rng) + "<Esc>"]
    if r < 0.66:
        return [_count(rng, 0.2) + "r" + rng.choice(["x", "y", "z", "9", " ", "<CR>"])]
    if r < 0.67:
        return ["R" + rng.choice(INS_TEXT[:6]) + "<BS>" * rng.randint(0, 2) + "<Esc>"]
    if r < 0.72:
        return ['"' + rng.choice("abc") + rng.choice(["yy", "dd", "yw", "dw", "diw", "x"])] + (
            [rng.choice(['"ap', '"aP', '"bp', "p"])] if rng.random() < 0.7 else []
        )
    if r < 0.79:
        v = rng.choice(["v", "V"])
        toks = [v]
        for _ in range(rng.randint(0, 3)):
            toks.append(_cm(rng, kind, 0.2))
        if rng.random() < 0.1:
            toks.append("o")
            toks.append(_motion(rng, kind))
        op = rng.choice(["d", "y", "c", ">", "<", "~", "J", "x", "u", "U", "r" + rng.choice("xy")])
        if op == "c":
            op += _insert_text(rng) + "<Esc>"
        toks.append(op)
        return toks
    if r < 0.85:
        d = rng.choice(["/", "?"])
        return [d + _pattern(rng) + "<CR>"] + (
            [rng.choice(["n", "N"])] if rng.random() < 0.5 else []
        )
    if r < 0.88:
        return [rng.choice(["n", "N", "*", "#"])]
    if r < 0.91:
        op = rng.choice(["d", "y", "c"])
        t = op + rng.choice(["/", "?"]) + _pattern(rng) + "<CR>"
        if op == "c":
            t += _insert_text(rng) + "<Esc>"
        return [t]
    if r < 0.95:
        pat = _pattern(rng)
        rep = rng.choice(["X", "yy", "", "a b", "&&", "[&]"])
        rng_ = rng.choice(["", "", "%", "1,2", ".,+1"])
        flags = rng.choice(["", "g", "g", ""])
        return [f":{rng_}s/{pat}/{rep}/{flags}<CR>"]
    if r < 0.97:
        return [":" + str(rng.randint(0, 9)) + "<CR>"]
    # macros
    reg = rng.choice("ab")
    inner = [token_simple(rng, kind) for _ in range(rng.randint(1, 3))]
    toks = ["q" + reg, *inner, "q"]
    toks.append(rng.choice(["@" + reg, "@" + reg, "2@" + reg, "@@"]))
    return toks


def token_simple(rng: random.Random, kind: str) -> str:
    r = rng.random()
    if r < 0.35:
        return _motion(rng, kind)
    if r < 0.6:
        return rng.choice(
            ["x", "dw", "cwZ<Esc>", "J", "~", "dd", "yyp", "A!<Esc>", ">>", "ix<Esc>", "D"]
        )
    return rng.choice(["w", "j", "0", "$", "b", "dd", "p"])


def make_case(rng: random.Random) -> dict:
    kind = rng.choices(["plain", "brackets", "quotes"], [6, 3, 3])[0]
    text = make_text(rng, kind)
    lines = text.split("\n")
    row = rng.randrange(len(lines))
    col = rng.randrange(max(1, len(lines[row])))
    tokens: list[str] = []
    state: dict = {}
    for _ in range(rng.randint(1, 5)):
        tokens.extend(token(rng, kind, state))
    return {"text": text, "cursor": [row, col], "tokens": tokens}


def make_cases(seed: int, n: int) -> list[dict]:
    rng = random.Random(seed)
    return [make_case(rng) for _ in range(n)]

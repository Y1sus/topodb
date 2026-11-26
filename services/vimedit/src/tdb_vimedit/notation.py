# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Notación de teclas estilo vim (`dw<Esc>`, `<C-r>`) a nombres de tecla de Textual y de vuelta.
from __future__ import annotations

import re

_TO_NAME = {
    "esc": "escape",
    "cr": "enter",
    "enter": "enter",
    "bs": "backspace",
    "tab": "tab",
    "space": " ",
    "lt": "<",
    "left": "left",
    "right": "right",
    "up": "up",
    "down": "down",
    "home": "home",
    "end": "end",
}
_FROM_NAME = {
    "escape": "<Esc>",
    "enter": "<CR>",
    "backspace": "<BS>",
    "tab": "<Tab>",
    "<": "<lt>",
    "left": "<Left>",
    "right": "<Right>",
    "up": "<Up>",
    "down": "<Down>",
    "home": "<Home>",
    "end": "<End>",
}
_TOKEN = re.compile(r"<([A-Za-z]+|C-[A-Za-z\[])>")


def parse_keys(text: str) -> list[str]:
    """`"2dw<Esc>"` -> `["2", "d", "w", "escape"]`. `<lt>` es un `<` literal."""
    out: list[str] = []
    i = 0
    while i < len(text):
        m = _TOKEN.match(text, i)
        if m:
            tok = m.group(1)
            if tok.startswith("C-"):
                out.append("ctrl+" + tok[2:].lower())
                i = m.end()
                continue
            name = _TO_NAME.get(tok.lower())
            if name is not None:
                out.append(name)
                i = m.end()
                continue
        out.append(text[i])
        i += 1
    return out


def format_keys(keys: list[str]) -> str:
    out: list[str] = []
    for k in keys:
        if k in _FROM_NAME:
            out.append(_FROM_NAME[k])
        elif k.startswith("ctrl+"):
            out.append(f"<C-{k[5:]}>")
        elif k == " ":
            out.append(" ")
        else:
            out.append(k)
    return "".join(out)

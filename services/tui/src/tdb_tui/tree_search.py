# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Coincidencia pura del buscador del árbol: subcadena y difusa, sin mayúsculas ni acentos.
"""Sin Textual. Devuelve las posiciones (en el texto original) de cada letra que coincide.

Modos: `substring` (todas las apariciones), `fuzzy` (subsecuencia, prefiere la más compacta) y
`auto` (subcadena y, si nada coincide en ninguna parte, difuso: `lxus` encuentra `llx_user`).
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable

MODES = ("auto", "substring", "fuzzy")
MODE_LABEL = {"auto": "auto", "substring": "subcad.", "fuzzy": "difuso"}


def fold(text: str) -> tuple[str, list[int]]:
    """Texto sin mayúsculas ni acentos y, por letra, el índice de su letra original."""
    out: list[str] = []
    origin: list[int] = []
    for i, ch in enumerate(text):
        plain = "".join(c for c in unicodedata.normalize("NFD", ch) if not unicodedata.combining(c))
        for c in plain.casefold():
            out.append(c)
            origin.append(i)
    return "".join(out), origin


def next_mode(mode: str) -> str:
    return MODES[(MODES.index(mode) + 1) % len(MODES)] if mode in MODES else MODES[0]


def _substring(folded: str, needle: str) -> list[tuple[int, int]]:
    spans, at = [], folded.find(needle)
    while at != -1:
        spans.append((at, at + len(needle)))
        at = folded.find(needle, at + len(needle))
    return spans


def _fuzzy(folded: str, needle: str) -> list[tuple[int, int]]:
    """La subsecuencia de menor extensión (la más compacta); vacía si no existe."""
    best: tuple[int, int, list[int]] | None = None
    start = folded.find(needle[0])
    while start != -1:
        picks, at = [start], start
        for ch in needle[1:]:
            at = folded.find(ch, at + 1)
            if at == -1:
                break
            picks.append(at)
        else:
            span = picks[-1] - start
            if best is None or span < best[0]:
                best = (span, start, picks)
        start = folded.find(needle[0], start + 1)
    return [(p, p + 1) for p in best[2]] if best else []


def positions(name: str, needle: str, mode: str) -> list[int] | None:
    """Posiciones coincidentes de `needle` en `name` (`None` si no coincide). `mode` no es auto."""
    want, _ = fold(needle.strip())
    if not want:
        return []
    folded, origin = fold(name)
    spans = (_fuzzy if mode == "fuzzy" else _substring)(folded, want)
    if not spans:
        return None
    return sorted({origin[i] for a, b in spans for i in range(a, b)})


def effective_mode(names: Iterable[str], needle: str, mode: str) -> str:
    """`auto` se resuelve con todo lo cargado: subcadena si algo coincide, si no difuso."""
    if mode != "auto":
        return mode
    return (
        "substring"
        if any(positions(n, needle, "substring") is not None for n in names)
        else "fuzzy"
    )


def spans_of(pos: list[int]) -> list[tuple[int, int]]:
    """Tramos contiguos [inicio, fin) de una lista ordenada de posiciones."""
    out: list[tuple[int, int]] = []
    for p in pos:
        if out and out[-1][1] == p:
            out[-1] = (out[-1][0], p + 1)
        else:
            out.append((p, p + 1))
    return out

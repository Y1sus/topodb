# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Reproduce secuencias de teclas en notación vim sobre un motor nuevo (pruebas, evals y macros).
from __future__ import annotations

from dataclasses import dataclass, field

from tdb_vimedit.engine import VimEngine
from tdb_vimedit.events import Mode
from tdb_vimedit.notation import parse_keys

REGISTERS = ('"', "0", "1", "2", "-", "a", "b", "c")


@dataclass(frozen=True)
class Outcome:
    text: str
    cursor: tuple[int, int]
    regs: dict[str, str] = field(default_factory=dict)


def replay(text: str, cursor: tuple[int, int], tokens: list[str]) -> Outcome:
    """Cada token es un comando completo; si queda algo pendiente se cancela con escape."""
    eng = VimEngine(text, cursor)
    for tok in tokens:
        for key in parse_keys(tok):
            eng.feed(key)
        if eng.pending:
            eng.feed("escape")
    if eng.mode != Mode.NORMAL:
        eng.feed("escape")
        eng.feed("escape")
    regs = eng.registers
    return Outcome(eng.text, eng.cursor, {r: regs[r] for r in REGISTERS if regs.get(r)})

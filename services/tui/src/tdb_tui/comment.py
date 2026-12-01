# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Núcleo puro de comentar y descomentar líneas (ctrl+/), para el editor normal y el motor vim.
"""Decide qué líneas cambian y dónde; no toca widgets.

Si todas las líneas no vacías del tramo ya están comentadas se descomentan; si no, se comentan
todas a la altura de la sangría mínima. Las líneas vacías no cambian. Al descomentar se acepta el
marcador sin espacio solo donde el motor sigue leyéndolo como comentario: MySQL y MariaDB exigen
un blanco, un control o el fin de línea tras `--` (sin conexión se aplica esa regla estricta).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from tdb_contracts import Engine
from tdb_vimedit import VimEngine


@dataclass(frozen=True)
class LineEdit:
    """En la fila `row`, columna `col`: se quitan `removed` caracteres y se pone `inserted`."""

    row: int
    col: int
    removed: int = 0
    inserted: str = ""

    def apply(self, line: str) -> str:
        return line[: self.col] + self.inserted + line[self.col + self.removed :]

    def shift(self, col: int, *, sticky: bool = True) -> int:
        """Columna equivalente tras el cambio; con `sticky`, la que está justo en el punto de
        inserción avanza con el texto."""
        if self.inserted:
            moves = col > self.col or (sticky and col == self.col)
            return col + len(self.inserted) if moves else col
        return max(self.col, col - self.removed) if col > self.col else col


def comment_marker(engine: Engine | None) -> str:
    return "//" if engine is Engine.MONGODB else "--"


def is_commented(line: str, engine: Engine | None) -> bool:
    marker = comment_marker(engine)
    body = line.lstrip()
    if not body.startswith(marker):
        return False
    if engine in (Engine.POSTGRESQL, Engine.MONGODB):
        return True
    after = body[len(marker) : len(marker) + 1]
    return not after or after <= " "


def toggle_edits(
    lines: Sequence[str], first: int, last: int, engine: Engine | None
) -> list[LineEdit]:
    """Cambios, en orden de fila, para alternar el comentario de las filas `first` a `last`."""
    marker = comment_marker(engine)
    rows = [r for r in range(first, last + 1) if lines[r].strip()]
    if not rows:
        return []
    indent = {r: len(lines[r]) - len(lines[r].lstrip()) for r in rows}
    if all(is_commented(lines[r], engine) for r in rows):
        out = []
        for r in rows:
            after = indent[r] + len(marker)
            space = lines[r][after : after + 1] == " "
            out.append(LineEdit(r, indent[r], len(marker) + space))
        return out
    column = min(indent.values())
    return [LineEdit(r, column, inserted=marker + " ") for r in rows]


def apply_edits(lines: Sequence[str], edits: Sequence[LineEdit]) -> list[str]:
    out = list(lines)
    for edit in edits:
        out[edit.row] = edit.apply(out[edit.row])
    return out


def type_edits(vim: VimEngine, edits: Sequence[LineEdit]) -> None:
    """Teclea los cambios en el motor (en Normal) dentro de una sola sesión de inserción: un
    único paso de deshacer, sea cual sea el tamaño del tramo."""
    if not edits:
        return
    first = edits[0]
    length = len(vim.text.split("\n")[first.row])
    start = first.col + first.removed
    keys = [*f"{first.row + 1}G"]
    if start >= length:
        keys += [*f"{max(length, 1)}|", "A"]
    else:
        keys += [*f"{start + 1}|", "i"]
    for key in keys:
        vim.feed(key)
    for edit in edits:
        while vim.cursor[0] < edit.row:
            vim.feed("down")
        target = edit.col + edit.removed
        while vim.cursor[1] != target:
            before = vim.cursor
            vim.feed("left" if before[1] > target else "right")
            if vim.cursor == before:
                break
        for _ in range(edit.removed):
            vim.feed("backspace")
        for ch in edit.inserted:
            vim.feed(ch)
    # inserción vacía: sin ella `.` repetiría estas teclas sobre otra línea
    for key in ("escape", "i", "escape"):
        vim.feed(key)

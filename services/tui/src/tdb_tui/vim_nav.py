# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Navegación vim fuera del editor: contadores y teclas dobles (árbol y cuadrículas).
"""Solo aplica con el modo vim activo. `NavKeys` es puro; `grid_step` mueve un `DataTable` y
devuelve las órdenes que cada cuadrícula resuelve a su manera (copiar, editar, ordenar...).
"""

from __future__ import annotations

from typing import Any

from textual import events
from textual.widgets import DataTable

MAX_DIGITS = 4
MODIFIERS = ("ctrl+", "alt+", "super+", "meta+", "hyper+")
GRID_COMMANDS = frozenset(
    {"y", "yy", "i", "a", "u", "dd", "o", "s", "enter", ":", "v", "V", "ctrl+v"}
)


class NavKeys:
    """Acumula el contador (`5j`) y la primera mitad de las teclas dobles (`gg`, `dd`)."""

    def __init__(self, doubles: tuple[str, ...] = ("g",)) -> None:
        self.doubles = doubles
        self.count = ""
        self.pending = ""

    def reset(self) -> None:
        self.count = self.pending = ""

    def _take(self) -> int | None:
        count, self.count = self.count, ""
        return int(count) if count else None

    def feed(self, key: str) -> tuple[str, int | None] | None:
        """`None`: la tecla quedó pendiente. `("", None)`: secuencia cancelada (se consume).
        En otro caso `(orden, contador)`; quien llama decide si la orden es suya."""
        if self.pending:
            first, self.pending = self.pending, ""
            count = self._take()
            return (first * 2, count) if key == first else ("", None)
        if len(key) == 1 and key in "0123456789" and (key != "0" or self.count):
            self.count = (self.count + key)[:MAX_DIGITS]
            return None
        if key in self.doubles:
            self.pending = key
            return None
        return key, self._take()


def vim_active(widget: Any) -> bool:
    return getattr(widget.app, "editor_mode", "normal") == "vim"


def token_of(event: events.Key) -> str:
    """El carácter escrito (`G`, `$`, `/`) o, sin carácter o con modificador, el nombre."""
    if event.is_printable and event.character and not any(m in event.key for m in MODIFIERS):
        return event.character
    return event.key


class GridKeys:
    """Teclas vim de una cuadrícula: `y` copia la celda ya y una segunda `y` copia la fila."""

    def __init__(self) -> None:
        self.keys = NavKeys(("g", "d"))
        self._yanked: tuple[int, int] | None = None

    def reset(self) -> None:
        self.keys.reset()
        self._yanked = None

    def handle(self, table: DataTable, event: events.Key) -> str | None:
        """Consume la tecla si es de vim y devuelve la orden pendiente de ejecutar ("" si ya
        está resuelta). `None`: no es nuestra y sigue su camino (atajos de la app)."""
        step = self.keys.feed(token_of(event))
        if step is None:
            return self._eat(event)
        name, count = step
        here = (table.cursor_row, table.cursor_column)
        if name == "y":
            name = "yy" if self._yanked == here else "y"
            self._yanked = here if name == "y" else None
            self._eat(event)
            return name
        self._yanked = None
        if not name or grid_move(table, name, count):
            return self._eat(event)
        if name in GRID_COMMANDS:
            self._eat(event)
            return name
        return None

    @staticmethod
    def _eat(event: events.Key) -> str:
        event.stop()
        event.prevent_default()
        return ""


def grid_move(table: DataTable, name: str, count: int | None) -> bool:
    """Aplica un movimiento vim al cursor; `False` si `name` no es un movimiento."""
    row, col = table.cursor_row, table.cursor_column
    last_row, last_col = table.row_count - 1, len(table.columns) - 1
    n = count or 1
    half = max((table.scrollable_content_region.height - table.header_height) // 2, 1)
    moves = {
        "h": (row, col - n),
        "l": (row, col + n),
        "j": (row + n, col),
        "k": (row - n, col),
        "ctrl+d": (row + half * n, col),
        "ctrl+u": (row - half * n, col),
        "gg": (n - 1, col),
        "G": (last_row if count is None else count - 1, col),
        "0": (row, 0),
        "^": (row, 0),
        "$": (row, last_col),
    }
    if name not in moves:
        return False
    if last_row >= 0 and last_col >= 0:
        to_row, to_col = moves[name]
        table.move_cursor(row=max(0, min(to_row, last_row)), column=max(0, min(to_col, last_col)))
    return True

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Cuadrícula con selección de bloque, filas y columnas (teclado, ratón y modo vim).
"""El bloque activo va de un ancla al cursor; `ctrl`+clic fija bloques aparte (no contiguos).
Moverse sin extender lo limpia todo, salvo en Visual (vim). Resaltar solo repinta: no cambia
anchos ni alturas, porque los clics dependen de posiciones estables. Usa cachés privadas de
`DataTable` (Textual 8.2.8): revisar al subir de versión.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from rich.segment import Segment
from textual import events
from textual.binding import Binding
from textual.message import Message
from textual.widgets import DataTable

BLOCK, ROWS, COLUMNS = "block", "rows", "cols"
VIM_SELECT = {"v": BLOCK, "ctrl+v": BLOCK, "V": ROWS}

MAX_BLOCKS = 50  # el pintado consulta cada bloque en cada celda visible

Cell = tuple[int, int]
Rect = tuple[int, int, int, int]


def rect_of(anchor: Cell, head: Cell, kind: str, rows: int, columns: int) -> Rect | None:
    """(fila inicial, fila final, columna inicial, columna final), inclusivos y en la tabla."""
    if rows <= 0 or columns <= 0:
        return None
    top, bottom = sorted((anchor[0], head[0]))
    left, right = sorted((anchor[1], head[1]))
    if kind == ROWS:
        left, right = 0, columns - 1
    elif kind == COLUMNS:
        top, bottom = 0, rows - 1
    return (
        max(top, 0),
        min(bottom, rows - 1),
        max(left, 0),
        min(right, columns - 1),
    )


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def shape_text(rows: int, columns: int) -> str:
    return f"{_plural(rows, 'fila')} × {_plural(columns, 'columna')}"


def size_text(rect: Rect) -> str:
    return shape_text(rect[1] - rect[0] + 1, rect[3] - rect[2] + 1)


def area(rects: Sequence[Rect]) -> int:
    """Celdas que suman los bloques (las repetidas cuentan doble: sirve de tope)."""
    return sum((r[1] - r[0] + 1) * (r[3] - r[2] + 1) for r in rects)


def cells_of(rects: Sequence[Rect]) -> list[Cell]:
    """Celdas distintas de todos los bloques, por filas."""
    found = {
        (row, column)
        for top, bottom, left, right in rects
        for row in range(top, bottom + 1)
        for column in range(left, right + 1)
    }
    return sorted(found)


def table_region(rects: Sequence[Rect]) -> tuple[list[int], list[int]] | None:
    """(filas, columnas) que forman una tabla con los bloques, o `None` si no encajan.

    Encajan si todos tienen las mismas columnas (se apilan sus filas) o las mismas filas (se
    juntan sus columnas).
    """
    if not rects:
        return None
    if len({(r[2], r[3]) for r in rects}) == 1:
        rows = sorted({n for r in rects for n in range(r[0], r[1] + 1)})
        return rows, list(range(rects[0][2], rects[0][3] + 1))
    if len({(r[0], r[1]) for r in rects}) == 1:
        columns = sorted({n for r in rects for n in range(r[2], r[3] + 1)})
        return list(range(rects[0][0], rects[0][1] + 1)), columns
    return None


def _holds(rect: Rect, row: int, column: int) -> bool:
    return rect[0] <= row <= rect[1] and rect[2] <= column <= rect[3]


class SelectableTable(DataTable):
    """`DataTable` con selección múltiple; la app copia lo que devuelve `selection_rect`."""

    COMPONENT_CLASSES = DataTable.COMPONENT_CLASSES | {"grid--selection"}
    BINDINGS = [
        Binding("shift+up", "select_step(-1, 0)", "Seleccionar arriba", show=False),
        Binding("shift+down", "select_step(1, 0)", "Seleccionar abajo", show=False),
        Binding("shift+left", "select_step(0, -1)", "Seleccionar a la izquierda", show=False),
        Binding("shift+right", "select_step(0, 1)", "Seleccionar a la derecha", show=False),
        Binding("escape", "clear_selection", "Quitar la selección", show=False),
    ]

    class SelectionChanged(Message):
        def __init__(self, table: SelectableTable) -> None:
            super().__init__()
            self.table = table

    class CopyRequested(Message):
        def __init__(self, table: SelectableTable) -> None:
            super().__init__()
            self.table = table

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.anchor: Cell | None = None
        self.kind = BLOCK
        self.visual = False
        self.extra: list[Rect] = []
        self.summary = ""
        self._rect: Rect | None = None
        self._painted: tuple[Rect, ...] = ()
        self._extending = False
        self._pressed: Cell | None = None
        self._dragged = False

    # ---------------------------------------------------------------- estado

    def selection_rect(self) -> Rect | None:
        """El bloque activo."""
        return self._rect

    def selection_rects(self) -> list[Rect]:
        """Todos los bloques seleccionados; vacía sin selección."""
        return list(self._painted)

    def _head(self) -> Cell:
        return self.cursor_row, self.cursor_column

    def _repaint(self) -> None:
        old = self._painted
        self._rect = (
            None
            if self.anchor is None
            else rect_of(self.anchor, self._head(), self.kind, self.row_count, len(self.columns))
        )
        self._painted = () if self._rect is None else (*self.extra, self._rect)
        if old == self._painted:
            return
        self._row_render_cache.clear()
        self._line_cache.clear()
        self.refresh()
        self._announce(self.SelectionChanged(self))

    def _announce(self, message: Message) -> None:
        """La cuadrícula es la remitente aunque la llame el panel que la contiene: Textual no
        sube un mensaje más allá de su remitente."""
        self.post_message(message.set_sender(self))

    def clear_selection(self) -> None:
        self.anchor, self.visual = None, False
        self.extra = []
        self._repaint()

    def snapshot(self) -> tuple[list[Rect], Cell | None, str, Cell]:
        return list(self.extra), self.anchor, self.kind, self._head()

    def restore(self, saved: tuple[list[Rect], Cell | None, str, Cell]) -> None:
        """Repone la selección tras repintar las mismas filas."""
        extra, anchor, kind, head = saved
        if anchor is None or not self.row_count:
            return
        self.extra, self.anchor, self.kind = list(extra), anchor, kind
        self._move(*head)
        self._repaint()

    def _move(self, row: int, column: int) -> None:
        """Mueve el cursor sin que cuente como «moverse», que limpiaría la selección."""
        self._extending = True
        try:
            self.move_cursor(
                row=max(0, min(row, self.row_count - 1)),
                column=max(0, min(column, len(self.columns) - 1)),
                animate=False,
            )
        finally:
            self._extending = False

    def toggle_block(self, row: int, column: int, kind: str = BLOCK) -> None:
        """`ctrl`+clic: suma un bloque (celda o fila) o quita el que contiene la celda."""
        if not self.row_count or not self.columns:
            return
        if self.anchor is None:
            here = self._head()
            if kind == BLOCK and (row, column) != here:
                self.extra = [(here[0], here[0], here[1], here[1])]
            self.anchor, self.kind = (row, column), kind
            self._move(row, column)
            self._repaint()
            return
        if self.contains(row, column):
            keep = [r for r in self._painted if not _holds(r, row, column)]
            if not keep:
                self.clear_selection()
                return
            last = keep.pop()
            self.extra, self.anchor, self.kind = keep, (last[0], last[2]), BLOCK
            self._move(last[1], last[3])
            self._repaint()
            return
        if len(self._painted) >= MAX_BLOCKS:
            self.app.notify(f"Máximo {MAX_BLOCKS} bloques seleccionados", severity="warning")
            return
        self.extra = list(self._painted)
        self.anchor, self.kind, self.visual = (row, column), kind, False
        self._move(row, column)
        self._repaint()

    def extend_to(self, row: int, column: int, kind: str | None = None) -> None:
        """Selecciona desde el ancla (o el cursor, si no hay) hasta la celda dada."""
        if not self.row_count or not self.columns:
            return
        if self.anchor is None:
            self.anchor = self._head()
        if kind:
            self.kind = kind
        elif self._rect is None:
            self.kind = BLOCK
        self._move(row, column)
        self._repaint()

    def select_from(self, anchor: Cell, head: Cell, kind: str) -> None:
        self.anchor, self.kind, self._rect = anchor, kind, None
        self.extra, self._painted = [], ()
        self.extend_to(*head, kind=kind)

    def watch_cursor_coordinate(self, old: Any, new: Any) -> None:
        super().watch_cursor_coordinate(old, new)
        if self.anchor is None or self._extending:
            return
        if self.visual:
            self._repaint()
        else:
            self.clear_selection()

    def clear(self, columns: bool = False) -> SelectableTable:
        self.anchor, self.visual = None, False
        had, self._rect = self._painted, None
        self.extra, self._painted = [], ()
        super().clear(columns)
        if had:
            self._announce(self.SelectionChanged(self))
        return self

    # --------------------------------------------------------------- teclado

    def action_select_step(self, rows: int, columns: int) -> None:
        self.extend_to(self.cursor_row + rows, self.cursor_column + columns)

    def action_select_all_cells(self) -> None:
        self.select_from((0, 0), (self.row_count - 1, len(self.columns) - 1), BLOCK)

    def action_clear_selection(self) -> None:
        self.clear_selection()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "clear_selection":
            return self.anchor is not None  # sin selección, `esc` sigue su camino
        return True

    def action_copy_selection(self) -> None:
        self._announce(self.CopyRequested(self))

    def vim_command(self, command: str) -> bool:
        """Órdenes de Visual: `v`, `V`, `ctrl+v` entran o salen y `y` copia. `True` si la usó."""
        if kind := VIM_SELECT.get(command):
            if self.visual and self.kind == kind:
                self.clear_selection()
            elif self.row_count and self.columns:
                if not self.visual:
                    self.anchor = self._head()
                self.visual, self.kind = True, kind
                self._repaint()
            return True
        if command in ("y", "yy") and self.visual:
            self.action_copy_selection()
            self.visual = False  # la selección queda a la vista hasta el siguiente movimiento
            return True
        return False

    # ----------------------------------------------------------------- ratón

    @staticmethod
    def _cell_at(event: events.MouseEvent) -> tuple[int | None, int | None]:
        meta = event.style.meta
        if meta.get("out_of_bounds"):
            return None, None
        return meta.get("row"), meta.get("column")

    def on_mouse_down(self, event: events.MouseDown) -> None:
        row, column = self._cell_at(event)
        self._dragged = False
        plain = event.button == 1 and not (event.shift or event.meta or event.ctrl)
        inside = row is not None and column is not None and row >= 0 and column >= 0
        self._pressed = (row, column) if plain and inside else None

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self._pressed is None or event.button != 1:
            return
        row, column = self._cell_at(event)
        if row is None or column is None or row < 0 or column < 0:
            return
        if not self._dragged:
            if (row, column) == self._pressed:
                return
            self._dragged = True
            self.capture_mouse()
            self.select_from(self._pressed, (row, column), BLOCK)
        else:
            self.extend_to(row, column)

    def on_mouse_up(self, _event: events.MouseUp) -> None:
        self._pressed = None
        if self._dragged:
            self.release_mouse()

    async def _on_click(self, event: events.Click) -> None:
        row, column = self._cell_at(event)
        if self._dragged:  # soltar tras arrastrar no es un clic: no edita ni mueve
            self._dragged = False
            event.prevent_default()
            event.stop()
            return
        if row is None or column is None:
            return
        if event.button != 1:
            if self.contains(row, column):
                event.prevent_default()  # el menú actúa sobre la selección
            return
        if row == -1 and column >= 0 and event.meta:
            start = self.anchor[1] if event.shift and self.anchor else column
            self.select_from((self.cursor_row, start), (self.cursor_row, column), COLUMNS)
        elif event.ctrl and row >= 0:
            if column < 0:
                self.toggle_block(row, self.cursor_column, ROWS)
            else:
                self.toggle_block(row, column)
        elif column == -1 and row >= 0:
            start = self.anchor[0] if event.shift and self.anchor else row
            self.select_from((start, self.cursor_column), (row, self.cursor_column), ROWS)
        elif event.shift and row >= 0 and column >= 0:
            self.extend_to(row, column)
        else:
            if self.anchor is not None:
                self.clear_selection()
            return
        self.focus()
        event.prevent_default()
        event.stop()

    def contains(self, row: int, column: int) -> bool:
        """Si la celda está dentro de la selección."""
        return any(_holds(rect, row, column) for rect in self._painted)

    # ---------------------------------------------------------------- pintado

    def _render_cell(
        self,
        row_index: int,
        column_index: int,
        base_style: Any,
        width: int,
        cursor: bool = False,
        hover: bool = False,
    ) -> Any:
        lines = super()._render_cell(row_index, column_index, base_style, width, cursor, hover)
        if (
            cursor
            or row_index < 0
            or column_index < 0
            or not self.contains(row_index, column_index)
        ):
            return lines
        style = self.get_component_rich_style("grid--selection", partial=True)
        return [list(Segment.apply_style(line, post_style=style)) for line in lines]

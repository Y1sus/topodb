# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Panel de datos a la derecha del editor: pestañas de tabla, filtros, paginación y cuadrícula.
"""Vista de datos de tabla (solo lectura en 7.3).

El panel no habla con la sesión: publica `DataPanel.Request` y la app ejecuta con plan + run.
Cada pestaña es un `TableTab` (modelo puro) que conserva tabla, base, `TableSchema`, página y
filtros para poder editar en una fase posterior.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rich.style import Style
from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.coordinate import Coordinate
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Button, DataTable, Input, Static

from tdb_tui.data_model import TableTab
from tdb_tui.keymap import DATA_ACTIONS, TABLE_ACTIONS, make_bindings
from tdb_tui.model import NULL_CELL, cell_text, display
from tdb_tui.ui import ActionButton, icon_of, muted

TAB_MAX = 30


class DataTabBar(Widget):
    """Una línea con las pestañas ` título × `; clic activa y clic en × cierra."""

    DEFAULT_CSS = """
    DataTabBar { height: 1; background: $panel; color: $text; }
    """

    class Picked(Message):
        def __init__(self, index: int, close: bool) -> None:
            super().__init__()
            self.index = index
            self.close = close

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.labels: list[tuple[str, str]] = []
        self.active = 0
        self.zones: list[tuple[int, int, int, bool]] = []
        self.first = 0
        self.busy: frozenset[int] = frozenset()
        self.glyph = ""

    def set_tabs(self, labels: list[tuple[str, str]], active: int) -> None:
        """`labels`: (título, color) de cada pestaña."""
        self.labels, self.active = labels, active
        self.refresh()

    def _spin(self, index: int) -> str:
        return f" {self.glyph}" if index in self.busy and self.glyph else ""

    def set_busy(self, busy: frozenset[int], glyph: str) -> None:
        if busy != self.busy or glyph != self.glyph:
            self.busy, self.glyph = busy, glyph
            self.refresh()

    def limit(self, width: int) -> int:
        """Largo máximo del título: reparte el ancho entre las pestañas (entre 10 y TAB_MAX)."""
        return max(10, min(TAB_MAX, width // max(len(self.labels), 1) - 4))

    @staticmethod
    def shorten(title: str, limit: int = TAB_MAX) -> str:
        return title if len(title) <= limit else title[: limit - 1] + "…"

    def _layout(self, width: int) -> list[tuple[int, str, str, int]]:
        """(índice, texto, color, columna inicial) de lo visible, con la activa a la vista."""
        close = icon_of(self, "close") or "x"
        cap = self.limit(width)
        cells = [
            (i, f" {self.shorten(t, cap)}{self._spin(i)} {close} ", c)
            for i, (t, c) in enumerate(self.labels)
        ]
        first = min(self.first, max(len(cells) - 1, 0))
        while (
            first < self.active and sum(len(c[1]) for c in cells[first : self.active + 1]) > width
        ):
            first += 1
        while first > 0 and self.active < first:
            first -= 1
        self.first = first
        out, col = [], 0
        for index, text, color in cells[first:]:
            if col + len(text) > width and out:
                break
            out.append((index, text, color, col))
            col += len(text)
        return out

    def render(self) -> Text:
        width = max(self.size.width, 1)
        text = Text(no_wrap=True, overflow="crop")
        self.zones = []
        if not self.labels:
            text.append(" sin tablas abiertas", style=muted(self))
            return text
        close = icon_of(self, "close") or "x"
        for index, body, color, col in self._layout(width):
            on = index == self.active
            style = Style.parse(f"bold underline {color}" if on else color)
            if on:
                style += Style.parse("reverse")
            text.append(body, style=style)
            end = col + len(body)
            self.zones.append((col, end - len(close) - 1, index, False))
            self.zones.append((end - len(close) - 1, end, index, True))
        return text

    def on_click(self, event: events.Click) -> None:
        x = event.x
        for start, end, index, close in self.zones:
            if start <= x < end:
                event.stop()
                self.post_message(self.Picked(index, close))
                return


class DataGrid(DataTable):
    """Cuadrícula de solo lectura; copia y navegación de páginas por teclado."""

    BINDINGS = make_bindings(TABLE_ACTIONS[:2] + DATA_ACTIONS)

    def _ask(self, action: str) -> None:
        self.post_message(DataPanel.Request(action))

    def action_copy_cell(self) -> None:
        self._ask("copy_cell")

    def action_copy_row(self) -> None:
        self._ask("copy_row")

    def action_data_reload(self) -> None:
        self._ask("reload")

    def action_data_prev_page(self) -> None:
        self._ask("prev")

    def action_data_next_page(self) -> None:
        self._ask("next")


class DataPanel(Vertical):
    """Pestañas de tabla + filtros WHERE/ORDER BY + botones + cuadrícula + estado."""

    class Request(Message):
        """Acción pedida por el usuario; la app la ejecuta (plan + run)."""

        def __init__(self, action: str) -> None:
            super().__init__()
            self.action = action

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.tabs: list[TableTab] = []
        self.active = 0
        self.tone: Callable[[TableTab], str] = lambda tab: ""
        self.order: list[int] = []

    def compose(self) -> ComposeResult:
        yield DataTabBar(id="data-tabs")
        with Horizontal(classes="d-filter"):
            yield Static("WHERE", classes="d-label", markup=False)
            yield Input(id="d-where", placeholder="condición, p. ej. id > 10")
        with Horizontal(classes="d-filter"):
            yield Static("ORDER BY", classes="d-label", markup=False)
            yield Input(id="d-order", placeholder="columnas, p. ej. id DESC")
        with Horizontal(classes="d-buttons"):
            yield ActionButton("Recargar", id="d-reload")
            yield ActionButton("◂ Ant.", id="d-prev", tooltip="Página anterior")
            yield ActionButton("Sig. ▸", id="d-next", tooltip="Página siguiente")
            yield ActionButton("200 filas", id="d-size")
        with Horizontal(classes="d-buttons"):
            yield ActionButton("Copiar celda", id="d-copy-cell")
            yield ActionButton("Copiar fila", id="d-copy-row")
            yield ActionButton("Exportar…", id="d-export")
        yield DataGrid(id="d-table", cursor_type="cell", zebra_stripes=True)
        yield Static("", id="d-status", markup=False)

    # ---------------------------------------------------------------- pestañas

    @property
    def current(self) -> TableTab | None:
        return self.tabs[self.active] if 0 <= self.active < len(self.tabs) else None

    @property
    def grid(self) -> DataGrid:
        return self.query_one("#d-table", DataGrid)

    def find(self, key: tuple[str, str | None, str]) -> int | None:
        return next((i for i, t in enumerate(self.tabs) if t.key == key), None)

    def add_tab(self, tab: TableTab) -> int:
        self.tabs.append(tab)
        self.active = len(self.tabs) - 1
        self.render_current()
        return self.active

    def activate(self, index: int) -> None:
        if 0 <= index < len(self.tabs):
            self.active = index
            self.render_current()

    def close(self, index: int | None = None) -> TableTab | None:
        i = self.active if index is None else index
        if not 0 <= i < len(self.tabs):
            return None
        tab = self.tabs.pop(i)
        if i < self.active or self.active >= len(self.tabs):
            self.active = max(self.active - 1, 0)
        self.render_current()
        return tab

    # ------------------------------------------------------------------- vista

    def set_busy(self, busy: set[int], glyph: str) -> None:
        """Spinner en las pestañas de tabla que están cargando (sin cambiar su altura)."""
        self.query_one(DataTabBar).set_busy(frozenset(busy), glyph)

    def render_current(self) -> None:
        """Repinta pestañas, filtros, botones, cuadrícula y estado desde el modelo activo."""
        bar = self.query_one(DataTabBar)
        bar.set_tabs([(t.title, self.tone(t)) for t in self.tabs], self.active)
        tab = self.current
        where, order = self.query_one("#d-where", Input), self.query_one("#d-order", Input)
        if tab is None:
            where.value = order.value = ""
        else:
            if where.value != tab.where:
                where.value = tab.where
            if order.value != tab.order_by:
                order.value = tab.order_by
        self.render_rows()

    def render_rows(self) -> None:
        tab = self.current
        grid = self.grid
        row, col = grid.cursor_row, grid.cursor_column
        null_style = muted(self, "italic")
        grid.clear(columns=True)
        if tab is not None and tab.columns:
            grid.add_columns(*[c.name for c in tab.columns])
            grid.add_rows(
                [
                    tuple(Text(NULL_CELL, style=null_style) if v is None else display(v) for v in r)
                    for r in tab.rows
                ]
            )
            if tab.rows:
                grid.move_cursor(
                    row=min(row, len(tab.rows) - 1), column=min(col, len(tab.columns) - 1)
                )
        self.query_one("#d-status", Static).update(tab.status() if tab else "Sin tabla abierta")
        self._sync_buttons(tab)

    def _sync_buttons(self, tab: TableTab | None) -> None:
        has = tab is not None
        self.query_one("#d-reload", Button).disabled = not has or bool(tab and tab.loading)
        self.query_one("#d-prev", Button).disabled = not (has and tab.can_prev())
        self.query_one("#d-next", Button).disabled = not (has and tab.can_next())
        self.query_one("#d-copy-cell", Button).disabled = not (has and tab.rows)
        self.query_one("#d-copy-row", Button).disabled = not (has and tab.rows)
        self.query_one("#d-export", Button).disabled = not has
        size = self.query_one("#d-size", Button)
        size.disabled = not has
        label = f"{tab.page_size} filas" if tab else "filas"
        size.label = label

    # ----------------------------------------------------------------- valores

    def filters(self) -> tuple[str, str]:
        return (
            self.query_one("#d-where", Input).value,
            self.query_one("#d-order", Input).value,
        )

    def _cursor_row(self) -> int | None:
        tab = self.current
        grid = self.grid
        if tab is None or not tab.rows or grid.row_count == 0 or grid.cursor_row >= len(tab.rows):
            return None
        return grid.cursor_row

    def cell_text(self) -> str | None:
        row = self._cursor_row()
        tab = self.current
        if row is None or tab is None:
            return None
        return cell_text(tab.rows[row][min(self.grid.cursor_column, len(tab.columns) - 1)])

    def row_text(self) -> str | None:
        row = self._cursor_row()
        tab = self.current
        if row is None or tab is None:
            return None
        return "\t".join(cell_text(v) for v in tab.rows[row])

    def column_text(self) -> str | None:
        row = self._cursor_row()
        tab = self.current
        if row is None or tab is None:
            return None
        col = min(self.grid.cursor_column, len(tab.columns) - 1)
        return "\n".join(cell_text(r[col]) for r in tab.rows)

    def move_cursor_to(self, row: int, column: int) -> None:
        grid = self.grid
        if 0 <= row < grid.row_count and 0 <= column < len(grid.columns):
            grid.cursor_coordinate = Coordinate(row, column)

    # ----------------------------------------------------------------- eventos

    @on(DataTabBar.Picked)
    def _picked(self, event: DataTabBar.Picked) -> None:
        event.stop()
        self.post_message(self.Request(f"{'close' if event.close else 'tab'}:{event.index}"))

    @on(Input.Submitted)
    def _submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.post_message(self.Request("apply_filters"))

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        event.stop()
        action = {
            "d-reload": "reload",
            "d-prev": "prev",
            "d-next": "next",
            "d-size": "page_size",
            "d-copy-cell": "copy_cell",
            "d-copy-row": "copy_row",
            "d-export": "export",
        }.get(event.button.id or "")
        if action:
            self.post_message(self.Request(action))

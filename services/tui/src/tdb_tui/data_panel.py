# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Panel de datos a la derecha del editor: pestañas de tabla, filtros, paginación y cuadrícula.
"""Vista de datos de tabla, con edición de celdas cuando hay clave (P5).

El panel no habla con la sesión: publica `DataPanel.Request` y la app ejecuta con plan + run.
Cada pestaña es un `TableTab` (modelo puro) que conserva tabla, base, `TableSchema`, página,
filtros y los cambios pendientes; el panel solo los pinta.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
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

from tdb_tui.data_model import STUB_LABEL, TableTab
from tdb_tui.grid_edit import CellEditor, EditBar
from tdb_tui.grid_select import SelectableTable
from tdb_tui.keymap import (
    DATA_ACTIONS,
    EDIT_ACTIONS,
    SELECT_ACTIONS,
    TABLE_ACTIONS,
    make_bindings,
)
from tdb_tui.model import NULL_CELL, cell_text
from tdb_tui.tab_label import TabInfo, tab_label
from tdb_tui.ui import ActionButton, cell_painter, icon_of, muted, tdb_color
from tdb_tui.vim_nav import GridKeys, vim_active

TAB_MAX = 30
VIM_REQUESTS = {
    "y": "copy_cell",
    "yy": "copy_row",
    "i": "edit_cell",
    "a": "edit_cell",
    "u": "revert_cell",
    "dd": "delete_row",
    "o": "add_row",
}
VIM_HINTS = {
    "s": "En los datos se ordena con el campo ORDER BY",
    ":": "La cuadrícula no tiene línea de comandos: Submit es ctrl+s",
}


class DataTabBar(Widget):
    """Dos líneas: pestañas ` icono título × ` y el subrayado del ambiente bajo la activa.

    Clic activa y clic en × cierra. Con muchas pestañas se desplaza para mostrar la activa y
    marca `‹` y `›` cuando hay más fuera de vista; clic en la marca activa la siguiente oculta.
    """

    DEFAULT_CSS = """
    DataTabBar { height: 2; background: $surface; color: $text; }
    DataTabBar > .datatab--active { background: $panel; color: $text; text-style: bold; }
    DataTabBar > .datatab--idle { background: $surface; color: $text; }
    DataTabBar > .datatab--line { color: $panel; background: $surface; }
    """
    COMPONENT_CLASSES = {"datatab--active", "datatab--idle", "datatab--line"}

    class Picked(Message):
        def __init__(self, index: int, close: bool) -> None:
            super().__init__()
            self.index = index
            self.close = close

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.infos: list[TabInfo] = []
        self.tones: list[str] = []
        self.active = 0
        self.zones: list[tuple[int, int, int, bool]] = []
        self.first = 0
        self.busy: frozenset[int] = frozenset()
        self.glyph = ""

    def set_tabs(self, infos: list[tuple[TabInfo, str]], active: int) -> None:
        """`infos`: (etiqueta, color de subrayado) de cada pestaña."""
        self.infos = [i for i, _ in infos]
        self.tones = [t for _, t in infos]
        self.active = active
        self.refresh()

    @property
    def labels(self) -> list[tuple[str, str]]:
        return list(zip((i.title for i in self.infos), self.tones, strict=True))

    def set_busy(self, busy: frozenset[int], glyph: str) -> None:
        if busy != self.busy or glyph != self.glyph:
            self.busy, self.glyph = busy, glyph
            self.refresh()

    def limit(self, width: int) -> int:
        """Largo máximo del título: reparte el ancho entre las pestañas (entre 10 y TAB_MAX),
        sin pasar de lo que cabe junto al icono y la × para que la pestaña no se parta."""
        share = max(10, min(TAB_MAX, width // max(len(self.infos), 1) - 4))
        return max(1, min(share, width - 6))

    @staticmethod
    def shorten(title: str, limit: int = TAB_MAX) -> str:
        return title if len(title) <= limit else title[: limit - 1] + "…"

    def _cell(self, index: int, cap: int) -> Text:
        info = self.infos[index]
        spin = self.glyph if index in self.busy else ""
        info = replace(info, title=self.shorten(info.title, cap), spin=spin)
        return tab_label(info, icon_of(self, "close") or "x", muted(self), lead=" ") + Text(" ")

    def _layout(self, width: int) -> list[tuple[int, Text, int]]:
        """(índice, texto, columna inicial) de lo visible, con la activa a la vista."""
        cap = self.limit(width)
        cells = [self._cell(i, cap) for i in range(len(self.infos))]
        first = min(self.first, max(len(cells) - 1, 0))
        room = max(width - 2, 1)  # reserva para `‹` y `›`
        while (
            first < self.active and sum(c.cell_len for c in cells[first : self.active + 1]) > room
        ):
            first += 1
        while first > 0 and self.active < first:
            first -= 1
        self.first = first
        out, col = [], 1 if first else 0
        for index, text in enumerate(cells[first:], first):
            if col + text.cell_len > width - 1 and out:
                break
            out.append((index, text, col))
            col += text.cell_len
        return out

    def render(self) -> Text:
        width = max(self.size.width, 1)
        self.zones = []
        if not self.infos:
            return Text(" sin tablas abiertas", style=muted(self)) + Text("\n")
        active = self.get_component_rich_style("datatab--active")
        idle = self.get_component_rich_style("datatab--idle")
        rule = self.get_component_rich_style("datatab--line")
        top, low = Text(no_wrap=True, overflow="crop"), Text(no_wrap=True, overflow="crop")
        placed = self._layout(width)
        if self.first:
            top.append("‹", style=muted(self))
            low.append(" ")
            self.zones.append((0, 1, self.first - 1, False))
        for index, body, col in placed:
            on = index == self.active
            cell = body.copy()
            cell.style = active if on else idle
            top.append_text(cell)
            tone = self.tones[index] or "default"
            low.append(
                ("━" if on else "─") * body.cell_len,
                style=Style(color=tone) if on else rule,
            )
            end = col + body.cell_len
            close = len(icon_of(self, "close") or "x")
            self.zones.append((col, end - close - 2, index, False))
            self.zones.append((end - close - 2, end, index, True))
        if placed and placed[-1][0] < len(self.infos) - 1:
            top.pad_right(max(width - top.cell_len - 1, 0))
            at = top.cell_len
            self.zones.append((at, at + 1, placed[-1][0] + 1, False))
            top.append("›", style=muted(self))
        top.append("\n")
        return top + low

    def on_click(self, event: events.Click) -> None:
        x = event.x
        for start, end, index, close in self.zones:
            if start <= x < end and (event.y == 0 or not close):
                event.stop()
                self.post_message(self.Picked(index, close))
                return


class DataGrid(SelectableTable):
    """Cuadrícula de datos; copia, páginas y envío o descarte de cambios por teclado."""

    BINDINGS = make_bindings(TABLE_ACTIONS[:2] + DATA_ACTIONS + EDIT_ACTIONS[:2] + SELECT_ACTIONS)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.vim_keys = GridKeys()

    def on_key(self, event: events.Key) -> None:
        """Modo vim: `hjkl` y compañía mueven; `i`, `u`, `dd`, `o` e `y` piden la acción. En
        solo lectura la app avisa el motivo. `enter` sigue su binding (editar)."""
        if not vim_active(self):
            self.vim_keys.reset()
            return
        if event.key == "enter":
            self.vim_keys.reset()
            return
        command = self.vim_keys.handle(self, event)
        if not command or self.vim_command(command):
            return
        if command in VIM_HINTS:
            self.app.notify(VIM_HINTS[command], severity="warning", timeout=3)
        else:
            self._ask(VIM_REQUESTS[command])

    def on_blur(self, _event: events.Blur) -> None:
        self.vim_keys.reset()

    def _ask(self, action: str) -> None:
        self.post_message(DataPanel.Request(action))

    def _on_click(self, event: events.Click) -> None:
        """Solo el botón izquierdo selecciona (y edita); el derecho solo mueve el cursor."""
        if event.button == 1:
            return
        event.prevent_default()
        meta = event.style.meta
        row, column = meta.get("row", -1), meta.get("column", -1)
        if row >= 0 and column >= 0 and not self.contains(row, column):
            self.cursor_coordinate = Coordinate(row, column)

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

    def action_submit_edits(self) -> None:
        self._ask("submit_edits")

    def action_revert_edits(self) -> None:
        self._ask("revert_edits")


class DataPanel(Vertical):
    """Pestañas de tabla + filtros WHERE/ORDER BY + botones + cuadrícula + estado."""

    class Request(Message):
        """Acción pedida por el usuario; la app la ejecuta (plan + run)."""

        def __init__(self, action: str) -> None:
            super().__init__()
            self.action = action

    class CellEdited(Message):
        """El usuario confirmó el campo de edición; `text` es `None` para NULL."""

        def __init__(self, row: int, col: int, text: str | None) -> None:
            super().__init__()
            self.row, self.col, self.text = row, col, text

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.tabs: list[TableTab] = []
        self.active = 0
        self.tone: Callable[[TableTab], str] = lambda tab: ""
        self.meta: Callable[[TableTab], TabInfo] = lambda tab: TabInfo(tab.title)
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
            yield ActionButton("CSV ▾", id="d-copy-fmt", tooltip="Formato de copia por defecto")
        yield EditBar(id="d-editbar", classes="d-buttons")
        yield DataGrid(id="d-table", cursor_type="cell", zebra_stripes=True)
        yield Static("", id="d-status", markup=False)
        yield CellEditor(id="d-cell")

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

    def move_tab(self, step: int) -> bool:
        """Intercambia la pestaña activa con su vecina; `False` si ya está en el extremo."""
        there = self.active + step
        if not (0 <= self.active < len(self.tabs) and 0 <= there < len(self.tabs)):
            return False
        self.tabs[self.active], self.tabs[there] = self.tabs[there], self.tabs[self.active]
        self.active = there
        self.render_tabs()
        return True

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

    def render_tabs(self) -> None:
        self.query_one(DataTabBar).set_tabs(
            [
                (
                    replace(self.meta(t), modified=t.pending or not t.edits.empty),
                    self.tone(t),
                )
                for t in self.tabs
            ],
            self.active,
        )

    def render_current(self) -> None:
        """Repinta pestañas, filtros, botones, cuadrícula y estado desde el modelo activo."""
        self.render_tabs()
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
        self.end_edit(focus=self.query_one(CellEditor).has_focus)
        row, col = grid.cursor_row, grid.cursor_column
        grid.clear(columns=True)
        if tab is not None and tab.stub:
            grid.add_column(" ")
            grid.add_row(Text(f"> {STUB_LABEL}", style=f"bold {tdb_color(self, 'tdb-info')}"))
            grid.move_cursor(row=0, column=0)
        elif tab is not None and tab.columns:
            paint_cell = cell_painter(self)
            grid.add_columns(*(paint_cell(c.name, limit=None) for c in tab.columns))
            first = tab.page * tab.page_size
            for r in range(tab.view_rows):
                grid.add_row(
                    *(self._cell(tab, r, c, paint_cell) for c in range(len(tab.columns))),
                    label=str(first + r + 1) if r < len(tab.rows) else "+",
                )
            if tab.view_rows:
                grid.move_cursor(
                    row=min(row, tab.view_rows - 1), column=min(col, len(tab.columns) - 1)
                )
        self.show_status()
        self._sync_buttons(tab)

    def show_status(self) -> None:
        """Estado de la página y, si la hay, el tamaño de la selección (misma altura)."""
        tab = self.current
        text = tab.status() if tab else "Sin tabla abierta"
        if self.grid.selection_rects() and self.grid.summary:
            text = f"{self.grid.summary} | {text}"
        self.query_one("#d-status", Static).update(text)

    def _cell(self, tab: TableTab, row: int, col: int, paint_cell: Callable[..., Text]) -> Text:
        """Celda con su estado: pendiente (color de aviso), fila borrada (tachada) o nueva."""
        n = len(tab.rows)
        name = tab.columns[col].name
        edits = tab.edits
        warn = tdb_color(self, "tdb-warn")
        mark = f"bold {warn}".strip()
        if row >= n:
            fresh = edits.inserts[row - n]
            if name not in fresh:
                return Text("[default]", style=muted(self, "italic"))
            value = fresh[name]
            return Text(NULL_CELL, style=mark) if value is None else paint_cell(value, mark)
        value = tab.rows[row][col]
        if row in edits.deletes:
            gone = muted(self, "strike")
            return Text(NULL_CELL, style=gone) if value is None else paint_cell(value, gone)
        pending = edits.updates.get(row)
        if pending and name in pending:
            value = pending[name]
            return Text(NULL_CELL, style=mark) if value is None else paint_cell(value, mark)
        if value is None:
            return Text(NULL_CELL, style=muted(self, "italic"))
        return paint_cell(value)

    def _sync_buttons(self, tab: TableTab | None) -> None:
        has = tab is not None
        self.query_one("#d-reload", Button).disabled = not has or bool(tab and (tab.loading))
        self.query_one("#d-prev", Button).disabled = not (has and tab.can_prev())
        self.query_one("#d-next", Button).disabled = not (has and tab.can_next())
        self.query_one("#d-copy-cell", Button).disabled = not (has and tab.view_rows)
        self.query_one("#d-copy-row", Button).disabled = not (has and tab.view_rows)
        self.query_one("#d-export", Button).disabled = not has
        size = self.query_one("#d-size", Button)
        size.disabled = not has
        label = f"{tab.page_size} filas" if tab else "filas"
        size.label = label
        reason = tab.edit_state()[1] if tab and tab.loaded else ""
        self.query_one(EditBar).show(
            count=tab.edits.count if tab else 0,
            reason=reason if tab else "",
            can_add=bool(tab and tab.loaded and tab.columns),
            can_delete=bool(tab and tab.view_rows),
            busy=bool(tab and tab.loading),
        )

    # ------------------------------------------------------------ edición de celda

    @property
    def editing(self) -> bool:
        return self.query_one(CellEditor).display

    def begin_edit(self, row: int, col: int, text: str, *, null: bool) -> None:
        """Coloca el campo sobre la celda `(row, col)` con el valor actual y le da el foco."""
        grid, editor = self.grid, self.query_one(CellEditor)
        cell = grid._get_cell_region(Coordinate(row, col))
        origin = self.content_region
        x = grid.region.x - origin.x + cell.x - int(grid.scroll_x)
        y = grid.region.y - origin.y + cell.y - int(grid.scroll_y)
        room = max(self.size.width - x, 1)
        editor.styles.offset = (max(x, 0), max(y, 0))
        editor.styles.width = min(max(cell.width, 14), room)
        editor.placeholder = "NULL" if null else ""
        editor.cell = (row, col)
        editor.value = text
        editor.display = True
        editor.focus()
        editor.cursor_position = len(text)

    def end_edit(self, *, focus: bool = True) -> None:
        editor = self.query_one(CellEditor)
        if not editor.display:
            return
        editor.display = False
        editor.cell = None
        if focus:
            self.grid.focus()

    # ----------------------------------------------------------------- valores

    def filters(self) -> tuple[str, str]:
        return (
            self.query_one("#d-where", Input).value,
            self.query_one("#d-order", Input).value,
        )

    def _cursor_row(self) -> int | None:
        tab = self.current
        grid = self.grid
        if tab is None or not tab.view_rows or grid.row_count == 0:
            return None
        if grid.cursor_row >= tab.view_rows:
            return None
        return grid.cursor_row

    def cell_text(self) -> str | None:
        row = self._cursor_row()
        tab = self.current
        if row is None or tab is None:
            return None
        return cell_text(tab.value_at(row, min(self.grid.cursor_column, len(tab.columns) - 1)))

    def row_text(self) -> str | None:
        row = self._cursor_row()
        tab = self.current
        if row is None or tab is None:
            return None
        return "\t".join(cell_text(tab.value_at(row, c)) for c in range(len(tab.columns)))

    def column_text(self) -> str | None:
        row = self._cursor_row()
        tab = self.current
        if row is None or tab is None:
            return None
        col = min(self.grid.cursor_column, len(tab.columns) - 1)
        return "\n".join(cell_text(tab.value_at(r, col)) for r in range(tab.view_rows))

    def move_cursor_to(self, row: int, column: int) -> None:
        grid = self.grid
        if 0 <= row < grid.row_count and 0 <= column < len(grid.columns):
            grid.cursor_coordinate = Coordinate(row, column)

    # ----------------------------------------------------------------- eventos

    @on(DataTabBar.Picked)
    def _picked(self, event: DataTabBar.Picked) -> None:
        event.stop()
        self.post_message(self.Request(f"{'close' if event.close else 'tab'}:{event.index}"))

    @on(Input.Submitted, "#d-where, #d-order")
    def _submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.post_message(self.Request("apply_filters"))

    @on(Input.Submitted, "#d-cell")
    def _cell_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        cell = self.query_one(CellEditor).cell
        if cell is not None:
            self.post_message(self.CellEdited(cell[0], cell[1], event.value))

    @on(CellEditor.Nulled)
    def _cell_nulled(self, event: CellEditor.Nulled) -> None:
        event.stop()
        cell = self.query_one(CellEditor).cell
        if cell is not None:
            self.post_message(self.CellEdited(cell[0], cell[1], None))

    @on(CellEditor.Cancelled)
    def _cell_cancelled(self, event: CellEditor.Cancelled) -> None:
        event.stop()
        self.end_edit(focus=self.query_one(CellEditor).has_focus)

    @on(DataTable.CellSelected)
    def _cell_selected(self, event: DataTable.CellSelected) -> None:
        """Enter o segundo clic sobre la celda actual (doble clic) abre su edición."""
        event.stop()
        self.post_message(self.Request("edit_cell"))

    @on(Input.Changed, "#d-where, #d-order")
    def _typed(self) -> None:
        """Marca la pestaña como modificada mientras los filtros escritos no se aplican."""
        tab = self.current
        if tab is None:
            return
        where, order = self.filters()
        pending = where.strip() != tab.where.strip() or order.strip() != tab.order_by.strip()
        if pending != tab.pending:
            tab.pending = pending
            self.render_tabs()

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
            "d-copy-fmt": "copy_format",
            "d-submit": "submit_edits",
            "d-revert": "revert_edits",
            "d-add": "add_row",
            "d-del": "delete_row",
        }.get(event.button.id or "")
        if action:
            self.post_message(self.Request(action))

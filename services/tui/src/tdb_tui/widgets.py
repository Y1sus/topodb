# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Widgets de la tui: árbol de conexiones, editor SQL, panel de resultados y barra de estado.
from __future__ import annotations

from typing import Any

from rich.cells import cell_len, set_cell_size
from rich.color import Color as RichColor
from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from tdb_contracts import Column, Engine
from textual import events, on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.coordinate import Coordinate
from textual.css.query import NoMatches
from textual.geometry import Offset
from textual.message import Message
from textual.strip import Strip
from textual.widgets import Button, DataTable, RichLog, Static, TabbedContent, TabPane, TextArea
from textual.widgets.text_area import Selection

from tdb_tui.comment import apply_edits, toggle_edits
from tdb_tui.grid_select import SelectableTable
from tdb_tui.keymap import SELECT_ACTIONS, TABLE_ACTIONS, make_bindings
from tdb_tui.marks import LOOK, Mark, MarkBoard, MarkState, Target, dominant, tail_pieces
from tdb_tui.model import NULL_CELL, cell_text, editor_language, sort_key
from tdb_tui.schema_tree import ConnectionTree, NodeData
from tdb_tui.theme import insert_theme, patch_sql_highlight, text_area_theme
from tdb_tui.ui import ActionButton, cell_painter, muted
from tdb_tui.vim_mode import VimBridge
from tdb_tui.vim_nav import GridKeys, vim_active

LOG_CHUNK = 100  # dos entradas por sentencia
LOG_LINES = 20_000
VIM_READ_ONLY = "Los resultados de una consulta son de solo lectura"


MARK_COLUMNS = 3


class SqlEditor(TextArea):
    """Editor SQL o mongosh; clic derecho no mueve el cursor, copiar/cortar usan la app.

    `vim` es `None` en el modo normal; en modo vim, `VimBridge` gobierna las teclas.
    """

    def __init__(self, text: str = "", conn_id: str | None = None, **kwargs: Any) -> None:
        self.vim: VimBridge | None = None
        self._visual_cursor: tuple[int, int] | None = None
        super().__init__(
            text, language="sql", show_line_numbers=True, tab_behavior="indent", **kwargs
        )
        patch_sql_highlight(self)
        self.conn_id = conn_id
        self.database: str | None = None  # base de la consola (ver `console_db.py`)
        self.marks = MarkBoard(text=text)
        self.target: Target | None = None
        self._line_count: int | None = None
        self.target_gen = 0
        self.target_timer: Any = None
        self.saved_text = text
        self._was_modified = False

    @property
    def modified(self) -> bool:
        """El texto cambió desde que se creó la consola o se ejecutó por última vez."""
        return self.text != self.saved_text

    def mark_saved(self) -> None:
        self.saved_text = self.text
        self._sync_modified()

    def _sync_modified(self) -> None:
        now = self.modified
        if now != self._was_modified:
            self._was_modified = now
            refresh = getattr(self.app, "refresh_tabs", None)
            if callable(refresh):
                refresh()

    def on_mount(self) -> None:
        self.apply_app_theme()
        self.set_vim(getattr(self.app, "editor_mode", "normal") == "vim")

    def apply_app_theme(self) -> None:
        """Resaltado según el tema activo de la app; en modo vim, además, el cursor del modo:
        bloque fijo en Normal y Visual, subrayado que parpadea en Insert."""
        try:
            current = self.app.current_theme
        except Exception:  # noqa: BLE001
            return
        theme = text_area_theme(current)
        under = insert_theme(theme)
        self.register_theme(theme)
        self.register_theme(under)
        vim = self.vim
        typing = vim is None or vim.mode.value in ("INSERT", "REPLACE")
        self.theme = under.name if vim is not None and typing else theme.name
        self.cursor_blink = typing
        self._line_cache.clear()
        self.refresh()

    # ------------------------------------------------------------ modo vim

    def set_vim(self, enabled: bool) -> None:
        if enabled == (self.vim is not None):
            return
        if self.completer is not None:
            self.completer.close()
        if enabled:
            self.vim = VimBridge(self)
            self.vim.reset()
        else:
            if self.vim is not None:
                self.vim.close()
            self.vim = None
            self._visual_cursor = None
            self.apply_app_theme()

    @property
    def completion_blocked(self) -> bool:
        """En modo vim las sugerencias solo existen en Insert."""
        return self.vim is not None and self.vim.mode.value != "INSERT"

    @property
    def mouse_selecting(self) -> bool:
        return bool(getattr(self, "_selecting", False))

    def visual_cursor_moved(self, cursor: tuple[int, int] | None) -> bool:
        moved, self._visual_cursor = cursor != self._visual_cursor, cursor
        if moved:
            self._line_cache.clear()
        return moved

    @property
    def _draw_cursor(self) -> bool:
        if self.vim is not None and self.vim.visual:
            return False
        return super()._draw_cursor

    def _end_mouse_selection(self) -> None:
        super()._end_mouse_selection()
        if self.vim is not None:
            self.vim.adopt()

    async def _on_paste(self, event: events.Paste) -> None:
        if self.vim is not None and self.vim.mode.value == "COMMAND":
            event.stop()
            event.prevent_default()
            self.vim.paste_command(event.text)

    def load_text(self, text: str) -> None:
        super().load_text(text)
        if self.vim is not None:
            self.vim.reset()

    def set_engine(self, engine: Engine | None) -> None:
        """Resaltado según el motor de la conexión: JavaScript para MongoDB, SQL para el resto."""
        language = editor_language(engine)
        if self.language != language:
            self.language = language

    @property
    def completer(self) -> Any:
        return getattr(self.app, "completion", None)

    async def _on_key(self, event: events.Key) -> None:
        if self.vim is not None:
            self.vim.handle_key(event)
            return
        ctl = self.completer
        if ctl is not None and ctl.handle_key(self, event):
            event.stop()
            event.prevent_default()
            return
        await super()._on_key(event)
        if ctl is not None:
            ctl.after_key(self, event)

    def action_cursor_up(self, select: bool = False) -> None:
        if not select and self.completer is not None and self.completer.navigate(self, -1):
            return
        super().action_cursor_up(select)

    def action_cursor_down(self, select: bool = False) -> None:
        if not select and self.completer is not None and self.completer.navigate(self, 1):
            return
        super().action_cursor_down(select)

    def action_delete_left(self) -> None:
        super().action_delete_left()
        if self.completer is not None:
            self.completer.after_delete(self)

    def action_delete_right(self) -> None:
        super().action_delete_right()
        if self.completer is not None:
            self.completer.after_delete(self)

    @on(TextArea.SelectionChanged)
    def _selection_moved(self) -> None:
        if self.vim is not None:
            self.vim.adopt()
        if self.completer is not None:
            self.completer.on_selection(self)
        self._ask_target()

    @on(TextArea.Changed)
    def _text_changed(self) -> None:
        """Corrige o descarta las marcas por la edición y oculta el resalte hasta reanalizar."""
        if self.vim is not None:
            self.vim.adopt()
        if self.marks.marks:
            self.marks.sync(self.text)
        else:
            self.marks.text = self.text
        self._shift_target()
        self._ask_target()
        self._sync_modified()

    def _shift_target(self) -> None:
        """Mientras se escribe el resalte NO se apaga (parpadeaba): se desplaza con las líneas
        añadidas o quitadas y se rehace al llegar el análisis."""
        count = self.document.line_count
        delta = 0 if self._line_count is None else count - self._line_count
        self._line_count = count
        target = self.target
        if target is None or delta == 0:
            return
        row = self.cursor_location[0] - max(delta, 0)  # fila donde empezó la edición
        if row < target.first or (row == target.first and delta < 0):
            first, last = target.first + delta, target.last + delta
        elif row <= target.last:
            first, last = target.first, target.last + delta
        else:
            return
        if last < first or last < 0:
            self.target = None
            return
        self.target = Target(target.start, target.end, max(first, 0), last)

    def _ask_target(self) -> None:
        ask = getattr(self.app, "schedule_target", None)
        if ask is not None:
            ask(self)

    def set_target(self, target: Target | None) -> None:
        if target != self.target:
            self.target = target
            self.refresh()

    def sync_marks(self) -> MarkBoard:
        self.marks.sync(self.text)
        return self.marks

    # ------------------------------------------------------------ comentar

    def toggle_comment(self, engine: Engine | None) -> None:
        """Comenta o descomenta la línea o las líneas seleccionadas, en un paso de deshacer.
        Sin selección, el cursor baja una línea."""
        if self.completer is not None:
            self.completer.close()
        if self.vim is not None:
            self.vim.toggle_comment(engine)
            return
        start, end = self.selection
        low, high = sorted((start, end))
        last = high[0] - 1 if high[1] == 0 and high[0] > low[0] else high[0]
        lines = list(self.document.lines)
        edits = toggle_edits(lines, low[0], last, engine)
        if edits:
            new = apply_edits(lines, edits)
            first, final = edits[0].row, edits[-1].row
            self.history.checkpoint()
            self.replace(
                "\n".join(new[first : final + 1]),
                (first, 0),
                (final, len(lines[final])),
                maintain_selection_offset=False,
            )
            self.history.checkpoint()
        if start == end:
            row = min(start[0] + 1, self.document.line_count - 1)
            self.move_cursor((row, min(start[1], len(self.document.get_line(row)))))
            return
        by_row = {edit.row: edit for edit in edits}

        def moved(pos: tuple[int, int]) -> tuple[int, int]:
            edit = by_row.get(pos[0])
            return pos if edit is None else (pos[0], edit.shift(pos[1], sticky=pos == high))

        self.selection = Selection(moved(start), moved(end))

    # ------------------------------------------------------------ marcas en la línea

    def render_line(self, y: int) -> Strip:
        """Línea base de Textual (con caché) más resalte, marca en el margen y tiempo al final."""
        strip = super().render_line(y)
        if self.vim is not None and self.vim.visual and self.has_focus and self._theme:
            strip = self.vim.paint_cursor(strip, y, self._theme.cursor_style or Style(reverse=True))
        if not self.marks.marks and self.target is None:
            return strip
        if not hasattr(self.app, "spin_glyph"):
            return strip
        wd = self.wrapped_document
        absolute = y + self.scroll_offset.y
        if absolute >= wd.height:
            return strip
        row = wd.offset_to_location(Offset(0, absolute))[0]
        first_y = wd.location_to_offset((row, 0)).y
        gw = self.gutter_width
        rows = self.marks.tinted_rows()
        if self.target is not None and getattr(self.app, "statement_highlight", False):
            rows.update(range(self.target.first, self.target.last + 1))
        if row in rows:
            strip = self._tint(strip, gw)
        found = self.marks.by_row().get(row)
        if found:
            if absolute == first_y:
                strip = self._glyph(strip, gw, dominant(found))
            if absolute == first_y + len(wd.get_offsets(row)):
                strip = self._tail(strip, gw, found)
        return strip

    def _tint(self, strip: Strip, gw: int) -> Strip:
        """Fondo de la sentencia sobre el fondo base; la línea del cursor toma un tono medio."""
        base = self.rich_style.bgcolor
        tint, mid, line = (
            RichColor.parse(c)
            for c in self.app.statement_colors()  # type: ignore[attr-defined]
        )
        body = strip.crop(gw) if gw else strip

        def paint(seg: Segment) -> Segment:
            bg = seg.style.bgcolor if seg.style is not None else None
            if bg in (None, base):
                return Segment(seg.text, (seg.style or Style()) + Style(bgcolor=tint), seg.control)
            if bg == line:
                return Segment(seg.text, seg.style + Style(bgcolor=mid), seg.control)
            return seg

        painted = Strip([paint(seg) for seg in body], body.cell_length)
        return Strip.join([strip.crop(0, gw), painted]) if gw else painted

    def _mark_color(self, mark: Mark) -> str:
        return self.app.tdb_var(LOOK[mark.state][1]).removeprefix("ansi_")  # type: ignore[attr-defined]

    @staticmethod
    def _bg_at(strip: Strip, x: int) -> Any:
        for seg in strip.crop(x, x + 1):
            if seg.style is not None:
                return seg.style.bgcolor
        return None

    @property
    def gutter_width(self) -> int:
        """Número más tres celdas a su izquierda: margen, marca de estado y separación."""
        base = super().gutter_width
        return base + MARK_COLUMNS if base else 0

    def _mark_char(self, mark: Mark) -> str:
        app: Any = self.app
        if mark.state is MarkState.RUNNING:
            return app.spin_glyph()
        return app.icon(LOOK[mark.state][0])

    def _glyph(self, strip: Strip, gw: int, mark: Mark) -> Strip:
        """Spinner o marca de estado ANTES del número de línea, con un margen a cada lado."""
        if gw < MARK_COLUMNS + 3:
            return strip
        char = self._mark_char(mark)
        style = Style(
            color=self._mark_color(mark) or None, bgcolor=self._bg_at(strip, 1), bold=True
        )
        cell = Strip([Segment(set_cell_size(char or " ", 1), style)], 1)
        return Strip.join([strip.crop(0, 1), cell, strip.crop(2)])

    def _tail(self, strip: Strip, gw: int, found: list[Mark]) -> Strip:
        """Tiempos atenuados (y detalles) tras el final del texto, sin empujar nada."""
        app: Any = self.app
        parts = tail_pieces(found, app.now(), self._mark_char)
        if not parts:
            return strip
        x0 = max(cell_len(strip.text.rstrip()), gw) + 3
        room = strip.cell_length - x0
        if room < 4:
            return strip
        bg = self._bg_at(strip, x0)
        quiet = Style(color=app.tdb_var("tdb-muted").removeprefix("ansi_") or None, bgcolor=bg)
        pieces = [
            (t, quiet if m is None else Style(color=self._mark_color(m) or None, bgcolor=bg))
            for t, m in parts
        ]
        total = sum(cell_len(t) for t, _ in pieces)
        if total > room:
            budget, cut = room - 1, []
            for text, style in pieces:
                fit = set_cell_size(text, min(cell_len(text), max(budget, 0))).rstrip()
                cut.append((fit, style))
                budget -= cell_len(fit)
            cut[-1] = (cut[-1][0] + "…", cut[-1][1])
            pieces = cut
        segments = [Segment(t, st) for t, st in pieces if t]
        width = sum(cell_len(t) for t, _ in pieces)
        return Strip.join(
            [strip.crop(0, x0), Strip(segments, width), strip.crop(x0 + width, strip.cell_length)]
        )

    def tick(self) -> None:
        """Refresca solo las líneas con spinner o tiempo en vivo (nunca el editor entero)."""
        wd = self.wrapped_document
        for mark in self.marks.animated:
            first_y = wd.location_to_offset((mark.row, 0)).y
            self.refresh_lines(first_y, 1)
            last_y = first_y + len(wd.get_offsets(mark.row))
            if last_y != first_y:
                self.refresh_lines(last_y, 1)

    def on_mouse_move(self, event: events.MouseMove) -> None:
        """El margen de una línea marcada muestra su detalle como tooltip."""
        offset = event.get_content_offset(self)
        detail = None
        if offset is not None and self.marks.marks and offset.x < self.gutter_width:
            wd = self.wrapped_document
            absolute = offset.y + self.scroll_offset.y
            if absolute < wd.height:
                row = wd.offset_to_location(Offset(0, absolute))[0]
                detail = self.marks.tooltip(row, self.app.now())  # type: ignore[attr-defined]
        tip = None if detail is None else Text(detail)  # un `str` se leería como marcado
        if self.tooltip != tip:
            self.tooltip = tip

    async def _on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button != 1:
            event.prevent_default()

    def offsets(self) -> tuple[int, int, int]:
        """(inicio, fin, cursor) de la selección como índices de `text`, sin importar el sentido."""
        doc = self.document
        a = doc.get_index_from_location(self.selection.start)
        b = doc.get_index_from_location(self.selection.end)
        cur = doc.get_index_from_location(self.cursor_location)
        return min(a, b), max(a, b), cur

    def action_copy(self) -> None:
        text = self.selected_text
        if text:
            self.app.copy_to_clipboard(text)
        else:
            self.app.notify("Nada seleccionado para copiar", severity="warning")

    def action_cut(self) -> None:
        if self.read_only:
            return
        text = self.selected_text
        if not text:
            self.app.notify("Nada seleccionado para cortar", severity="warning")
            return
        self.app.copy_to_clipboard(text)
        self.replace("", *sorted(self.selection))

    def action_paste(self) -> None:
        text = self.app.clipboard
        if not text:
            self.app.notify("El portapapeles de la app está vacío", severity="warning")
            return
        start, end = sorted(self.selection)
        if (result := self.replace(text, start, end)) is not None:
            self.move_cursor(result.end_location)
        self.app.notify(f"Pegado: {len(text)} caracteres")


class ResultsTable(SelectableTable):
    BINDINGS = make_bindings(SELECT_ACTIONS)


class MessageLog(RichLog):
    """Registro de «Mensajes»: avisa cuando pasa a verse, para pintar entonces lo pendiente."""

    class Shown(Message):
        pass

    def on_resize(self, event: events.Resize) -> None:
        if event.size.width:
            self.post_message(self.Shown())

    def on_show(self) -> None:
        self.post_message(self.Shown())


class ResultsPanel(Vertical):
    """Resultados paginados (ordenar, copiar, exportar lo cargado) y el log de mensajes."""

    BINDINGS = make_bindings(TABLE_ACTIONS)

    class Request(Message):
        def __init__(self, action: str) -> None:
            super().__init__()
            self.action = action

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.columns: tuple[Column, ...] = ()
        self.rows: list[tuple[Any, ...]] = []
        self.has_more = False
        self.cursor: Any = None
        self.sort_col: int | None = None
        self.sort_desc = False
        self.order: list[int] = []
        self.message_lines: list[str] = []  # un informe por sentencia y el resumen
        self._log: list[str] = []  # lo que pinta «Mensajes», en orden
        self.source: tuple[str, str, str | None] | None = None  # conexión, SQL, base
        self._written = 0
        self.busy = False
        self.vim_keys = GridKeys()

    def on_key(self, event: events.Key) -> None:
        """Modo vim con el foco en la cuadrícula: moverse, copiar (`y`, `yy`) y ordenar (`s`)."""
        table = self.table
        if not (vim_active(self) and table.has_focus):
            self.vim_keys.reset()
            return
        command = self.vim_keys.handle(table, event)
        if not command or table.vim_command(command):
            return
        if command == "y":
            self.post_message(self.Request("copy_cell"))
        elif command == "yy":
            self.post_message(self.Request("copy_row"))
        elif command == "s":
            self.action_sort_column()
        elif command == ":":
            self.app.notify(
                "La cuadrícula no tiene línea de comandos", severity="warning", timeout=3
            )
        else:
            self.app.notify(VIM_READ_ONLY, severity="warning", timeout=3)

    def on_descendant_blur(self, _event: events.DescendantBlur) -> None:
        self.vim_keys.reset()

    def compose(self) -> ComposeResult:
        with Horizontal(id="res-bar"):
            yield Static("Sin resultados", id="res-info", markup=False)
            yield ActionButton("CSV ▾", id="res-copy-fmt", tooltip="Formato de copia por defecto")
        with TabbedContent(id="res-tabs"):
            with TabPane("Resultados", id="res-pane"):
                yield ResultsTable(id="res-table", cursor_type="cell", zebra_stripes=True)
            with TabPane("Mensajes", id="msg-pane"):
                yield MessageLog(id="msglog", wrap=True, markup=False, max_lines=LOG_LINES)

    @property
    def table(self) -> ResultsTable:
        return self.query_one("#res-table", ResultsTable)

    def clear(self) -> None:
        self.columns, self.rows, self.has_more, self.cursor = (), [], False, None
        self.source = None
        self.sort_col, self.sort_desc, self.order = None, False, []
        self._render_table()

    def set_result(self, columns: tuple[Column, ...], rows: list[Any], has_more: bool, cursor: Any):
        self.columns, self.rows, self.has_more, self.cursor = columns, list(rows), has_more, cursor
        self.sort_col, self.sort_desc = None, False
        self._reorder()
        self._render_table()

    def append_rows(self, rows: list[Any], has_more: bool) -> None:
        self.rows.extend(rows)
        self.has_more = has_more
        self._reorder()
        self._render_table()

    def _reorder(self) -> None:
        idx = list(range(len(self.rows)))
        col = self.sort_col
        if col is not None and col < len(self.columns):
            real = [i for i in idx if self.rows[i][col] is not None]
            nulls = [i for i in idx if self.rows[i][col] is None]
            real.sort(key=lambda i: sort_key(self.rows[i][col]), reverse=self.sort_desc)
            idx = real + nulls
        self.order = idx

    def sort_by(self, column: int, descending: bool | None = None) -> str:
        """Ordena por `column`; sin `descending` alterna asc/desc si ya estaba ordenada."""
        if not 0 <= column < len(self.columns):
            return ""
        if descending is not None:
            self.sort_desc = descending
        else:
            self.sort_desc = (not self.sort_desc) if self.sort_col == column else False
        self.sort_col = column
        self._reorder()
        self._render_table(keep=(column,))
        return f"{self.columns[column].name} {'descendente' if self.sort_desc else 'ascendente'}"

    def _render_table(self, keep: tuple[int, ...] = ()) -> None:
        table = self.table
        row, col = table.cursor_row, table.cursor_column
        null_style = muted(self, "italic")
        table.clear(columns=True)
        paint_cell = cell_painter(self)
        if self.columns:
            table.add_columns(
                *(self._column_label(i, c, paint_cell) for i, c in enumerate(self.columns))
            )
            for number, i in enumerate(self.order, 1):
                table.add_row(
                    *(
                        Text(NULL_CELL, style=null_style) if v is None else paint_cell(v)
                        for v in self.rows[i]
                    ),
                    label=str(number),
                )
            if self.rows:
                table.move_cursor(
                    row=min(row, len(self.rows) - 1), column=min(col, len(self.columns) - 1)
                )
        self.show_info()

    def _column_label(self, index: int, column: Column, paint_cell: Any) -> Text:
        label = paint_cell(column.name, limit=None)
        if self.sort_col == index:
            label.append(" ▼" if self.sort_desc else " ▲")
        return label

    def show_info(self) -> None:
        """Línea de información, con el tamaño de la selección si la hay (misma altura)."""
        if self.busy:
            return
        text = self.info_text()
        if self.table.selection_rects() and self.table.summary:
            text = f"{self.table.summary} | {text}"
        self.query_one("#res-info", Static).update(text)

    def set_busy(self, text: Text | None) -> None:
        """«Ejecutando… 0:07» en la línea de información; None la restaura (misma altura)."""
        if text is None:
            if self.busy:
                self.busy = False
                self.show_info()
            return
        self.busy = True
        self.query_one("#res-info", Static).update(text)

    def info_text(self) -> str:
        if not self.columns:
            return "Sin resultados"
        more = " | hay más filas (f8: página siguiente)" if self.has_more else " | completo"
        return f"{len(self.rows)} filas cargadas, {len(self.columns)} columnas{more}"

    def cell_value(self) -> Any:
        row, col = self._cursor_indices()
        return None if row is None else self.rows[row][col]

    def row_values(self) -> tuple[Any, ...] | None:
        row, _ = self._cursor_indices()
        return None if row is None else self.rows[row]

    def _cursor_indices(self) -> tuple[int | None, int]:
        t = self.table
        if not self.rows or t.row_count == 0 or t.cursor_row >= len(self.order):
            return None, 0
        return self.order[t.cursor_row], min(t.cursor_column, len(self.columns) - 1)

    def cell_text(self) -> str | None:
        row, col = self._cursor_indices()
        return None if row is None else cell_text(self.rows[row][col])

    def row_text(self) -> str | None:
        row, _ = self._cursor_indices()
        return None if row is None else "\t".join(cell_text(v) for v in self.rows[row])

    def column_text(self) -> str | None:
        """Valores de la columna del cursor, uno por línea, en el orden mostrado."""
        row, col = self._cursor_indices()
        if row is None:
            return None
        return "\n".join(cell_text(self.rows[i][col]) for i in self.order)

    def cursor_column(self) -> int:
        return min(self.table.cursor_column, max(len(self.columns) - 1, 0))

    def export_data(self) -> tuple[list[str], list[tuple[Any, ...]]]:
        return [c.name for c in self.columns], [self.rows[i] for i in self.order]

    def add_messages(self, lines: list[str]) -> None:
        self.message_lines.extend(lines)
        self._log.extend(lines)

    def add_log(self, entry: str) -> None:
        """Solo para «Mensajes»: no cuenta como informe."""
        self._log.append(entry)

    def add_report(self, report: str, entry: str) -> None:
        """Informe resumido de una sentencia y su texto en «Mensajes»."""
        self.message_lines.append(report)
        self._log.append(entry)

    @property
    def log_pending(self) -> bool:
        return self._written < len(self._log)

    def flush_messages(self, limit: int = LOG_CHUNK) -> bool:
        """Escribe hasta `limit` entradas pendientes; True si conviene seguir ahora."""
        try:
            log = self.query_one("#msglog", RichLog)
        except NoMatches:
            return False
        # Sin tamaño, RichLog guarda cada escritura y luego las pinta todas de golpe.
        if not log.size.width:
            return False
        self._written = max(self._written, len(self._log) - LOG_LINES)  # el resto se recortaría
        end = min(len(self._log), self._written + limit)
        if end > self._written:  # una sola escritura: cada una recalcula tamaño y desplazamiento
            log.write(Text("\n".join(self._log[self._written : end])))
        self._written = end
        return self.log_pending

    def clear_messages(self) -> None:
        self.message_lines.clear()
        self._log.clear()
        self._written = 0
        self.query_one("#msglog", RichLog).clear()

    @on(Button.Pressed, "#res-copy-fmt")
    def _copy_format(self, event: Button.Pressed) -> None:
        event.stop()
        self.post_message(self.Request("copy_format"))

    @on(DataTable.HeaderSelected, "#res-table")
    def _header(self, event: DataTable.HeaderSelected) -> None:
        self.post_message(self.Request(f"sort:{event.column_index}"))

    def action_copy_cell(self) -> None:
        self.post_message(self.Request("copy_cell"))

    def action_copy_row(self) -> None:
        self.post_message(self.Request("copy_row"))

    def action_sort_column(self) -> None:
        self.post_message(self.Request(f"sort:{self.table.cursor_column}"))

    def move_cursor_to(self, row: int, column: int) -> None:
        t = self.table
        if 0 <= row < t.row_count and 0 <= column < len(t.columns):
            t.cursor_coordinate = Coordinate(row, column)


class StatusBar(Static):
    DEFAULT_CSS = """
    StatusBar { height: 1; padding: 0 1; background: $panel; color: $text; }
    """

    def on_click(self, event: events.Click) -> None:
        """Clic sobre la insignia de no leídos abre el centro de notificaciones."""
        if event.x - 1 < getattr(self.app, "_badge_width", 0):  # el relleno izquierdo es 1
            event.stop()
            self.app.run_action("notifications")

    def show(self, text: Text, background: str | None, foreground: str | None = None) -> None:
        if foreground:
            text.style = foreground
        self.update(text)
        if background:
            self.styles.background = background
            if foreground:
                self.styles.color = foreground
            else:
                self.styles.clear_rule("color")
        else:
            self.styles.clear_rule("background")
            self.styles.clear_rule("color")


__all__ = [
    "ConnectionTree",
    "NodeData",
    "ResultsPanel",
    "ResultsTable",
    "SqlEditor",
    "StatusBar",
    "TabbedContent",
]

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Mixin de la app: copiar la selección de las cuadrículas y elegir el formato por defecto.
"""Solo copia lo cargado. Lo copiado va al portapapeles: nunca al historial ni a los registros.
`INSERT` lo arma `session.preview_edits` (citado y literales del driver); la tui no escribe SQL.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from tdb_contracts import ChangeSet, EditKind, RowChange
from tdb_export import render_selection

from tdb_tui.flow import describe_error
from tdb_tui.grid_select import Rect, SelectableTable, size_text
from tdb_tui.menu import SEP, ContextMenu, MenuItem
from tdb_tui.model import cell_text
from tdb_tui.theme import COPY_CHOICES, persist_copy_pref

LABELS = {
    "csv": "CSV",
    "tsv": "TSV",
    "json": "JSON",
    "ndjson": "NDJSON",
    "markdown": "Markdown",
    "insert": "INSERT",
}
MAX_CELLS = 100_000
MAX_BYTES = 5 * 1024 * 1024
INSERT_BATCH = 5000  # tope de cambios de un `ChangeSet`
PLACEHOLDER_TABLE = "mi_tabla"
FORMAT_BUTTONS = ("#d-copy-fmt", "#res-copy-fmt")


@dataclass(frozen=True)
class CopyView:
    """Lo que muestra una cuadrícula, en el orden mostrado."""

    columns: list[str]
    rows: int
    value: Callable[[int, int], Any]
    given: Callable[[int, int], bool]  # una fila nueva sin ese valor lo deja al servidor
    more: bool
    conn_id: str | None
    table: str | None = None
    database: str | None = None


def insert_value(value: Any) -> Any:
    """Valor admitido por un `ChangeSet`; lo demás (fecha, decimal, anidados) va como texto."""
    if value is None or isinstance(value, (bool, str, bytes)):
        return value
    if isinstance(value, int):
        return value if -(1 << 63) <= value < (1 << 64) else str(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else repr(value)
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    return cell_text(value)


def format_items(current: str, headers: bool) -> list[MenuItem]:
    items = [
        MenuItem(f"fmt:{name}", ("● " if name == current else "  ") + LABELS[name])
        for name in COPY_CHOICES
    ]
    mark = "✓ " if headers else "  "
    return [*items, SEP, MenuItem("headers", f"{mark}Encabezados en CSV y TSV")]


class GridCopy:
    """Métodos de `TdbApp` para la selección de las cuadrículas."""

    # ------------------------------------------------------------- mensajes

    def on_selectable_table_selection_changed(self, msg: SelectableTable.SelectionChanged) -> None:
        if msg.table.id == "d-table":
            self.data_panel.show_status()  # type: ignore[attr-defined]
        else:
            self.results.show_info()  # type: ignore[attr-defined]

    def on_selectable_table_copy_requested(self, msg: SelectableTable.CopyRequested) -> None:
        self.copy_selection(msg.table)

    # --------------------------------------------------------------- copiar

    def grid_of(self, kind: str) -> SelectableTable:
        if kind == "data":
            return self.data_panel.grid  # type: ignore[attr-defined]
        return self.results.table  # type: ignore[attr-defined]

    def _copy_view(self, table: SelectableTable) -> CopyView | None:
        if table.id == "d-table":
            tab = self.data_panel.current  # type: ignore[attr-defined]
            if tab is None or tab.stub or not tab.columns or not tab.view_rows:
                return None
            names = [c.name for c in tab.columns]
            loaded = len(tab.rows)
            return CopyView(
                names,
                tab.view_rows,
                tab.value_at,
                lambda r, c: r < loaded or names[c] in tab.edits.inserts[r - loaded],
                tab.can_next() or tab.page > 0,
                tab.conn_id,
                tab.table,
                tab.database,
            )
        res = self.results  # type: ignore[attr-defined]
        if not res.rows or not res.columns:
            return None
        return CopyView(
            [c.name for c in res.columns],
            len(res.rows),
            lambda r, c: res.rows[res.order[r]][c],
            lambda _r, _c: True,
            res.has_more,
            res.source[0] if res.source else None,
        )

    def copy_selection(
        self, table: SelectableTable, fmt: str | None = None, *, everything: bool = False
    ) -> None:
        """Copia la selección; sin ella, la celda del cursor (o todo lo cargado)."""
        view = self._copy_view(table)
        if view is None:
            self.notify("No hay celdas que copiar", severity="warning")  # type: ignore[attr-defined]
            return
        selected = table.selection_rect()
        rect: Rect
        if selected is not None:
            rect = selected
        elif everything:
            rect = (0, view.rows - 1, 0, len(view.columns) - 1)
        else:
            row = min(table.cursor_row, view.rows - 1)
            column = min(table.cursor_column, len(view.columns) - 1)
            rect = (row, row, column, column)
        top, bottom, left, right = rect
        cells = (bottom - top + 1) * (right - left + 1)
        if cells > MAX_CELLS:
            self.notify(  # type: ignore[attr-defined]
                f"Selección demasiado grande ({cells} celdas, tope {MAX_CELLS}): usa Exportar",
                severity="error",
            )
            return
        single = selected is None and not everything
        partial = view.more and not single and top == 0 and bottom == view.rows - 1
        chosen = fmt or self.theme_state.copy.format  # type: ignore[attr-defined]
        what = "" if single else f"{size_text(rect)} como {LABELS[chosen]}"
        columns = list(range(left, right + 1))
        rows = [[view.value(r, c) for c in columns] for r in range(top, bottom + 1)]
        names = view.columns[left : right + 1]
        if chosen == "insert":
            given = [[view.given(r, c) for c in columns] for r in range(top, bottom + 1)]
            job = self._insert_job(view, names, rows, given)
            if job is None:
                return
        else:
            job = self._text_job(names, rows, chosen, single)
        self._deliver_copy(job, what, partial)

    def copy_as(self, table: SelectableTable, fmt: str) -> None:
        """«Copiar como»: la selección o, sin ella, todo lo cargado; no cambia el predeterminado."""
        everything = table.selection_rect() is None
        if everything and table.id == "res-table" and fmt in ("csv", "json"):
            self.copy_loaded(fmt)  # type: ignore[attr-defined]  # idéntico al archivo exportado
            return
        self.copy_selection(table, fmt, everything=everything)

    def _text_job(
        self, names: list[str], rows: list[list[Any]], fmt: str, single: bool
    ) -> Callable[[], str]:
        prefs = self.theme_state.copy  # type: ignore[attr-defined]

        def job() -> str:
            if single and rows[0][0] is None and fmt in ("csv", "tsv"):
                return prefs.null
            return render_selection(
                names,
                rows,
                fmt,
                headers=prefs.headers and not single,
                null_text=prefs.null,
                guard=fmt in ("csv", "tsv"),  # pegar en una hoja de cálculo no ejecuta fórmulas
            )

        return job

    def _insert_job(
        self, view: CopyView, names: list[str], rows: list[list[Any]], given: list[list[bool]]
    ) -> Callable[[], str] | None:
        session = self.sessions.get(view.conn_id) if view.conn_id else None  # type: ignore[attr-defined]
        if session is None:
            self.notify(  # type: ignore[attr-defined]
                "Conecta la conexión de esta cuadrícula para copiar como INSERT",
                severity="warning",
            )
            return None
        if len(set(names)) != len(names):
            self.notify(  # type: ignore[attr-defined]
                "Hay columnas repetidas en la selección: no se puede generar INSERT",
                severity="warning",
            )
            return None
        table = view.table
        if table is None:
            table = PLACEHOLDER_TABLE
            self.notify(  # type: ignore[attr-defined]
                f"El resultado de una consulta no tiene tabla: reemplaza «{PLACEHOLDER_TABLE}»",
                severity="warning",
            )

        def job() -> str:
            changes = []
            for row, has in zip(rows, given, strict=True):
                values = {n: insert_value(v) for n, v, h in zip(names, row, has, strict=True) if h}
                if values:
                    changes.append(RowChange(EditKind.INSERT, {}, values))
            lines: list[str] = []
            for start in range(0, len(changes), INSERT_BATCH):
                batch = ChangeSet(table, view.database, changes[start : start + INSERT_BATCH])
                lines.extend(session.preview_edits(batch))
            return "\n".join(f"{line.rstrip().rstrip(';')};" for line in lines)

        return job

    def _deliver_copy(self, job: Callable[[], str], what: str, partial: bool) -> None:
        def done(text: str) -> None:
            size = len(text.encode("utf-8", "replace"))
            if size > MAX_BYTES:
                self.notify(  # type: ignore[attr-defined]
                    f"El texto ocupa {size / 1048576:.1f} MB (tope 5 MB): usa Exportar",
                    severity="error",
                )
                return
            self.copy_to_clipboard(text)  # type: ignore[attr-defined]
            if partial:
                self.notify(  # type: ignore[attr-defined]
                    "Se copiaron solo las filas cargadas: hay más páginas", severity="warning"
                )
            elif what:
                self.notify(what, timeout=2)  # type: ignore[attr-defined]

        self._bg(  # type: ignore[attr-defined]
            job,
            done,
            lambda e: self.notify(  # type: ignore[attr-defined]
                f"No se pudo copiar: {describe_error(e)}", severity="error"
            ),
            name="copy-selection",
        )

    def copy_choices(self, kind: str) -> dict[str, Callable[[], None]]:
        """Acciones de copia de los menús de una cuadrícula (`results` o `data`)."""
        selector = "#d-copy-fmt" if kind == "data" else "#res-copy-fmt"
        choices: dict[str, Callable[[], None]] = {
            f"copy_{name}": (lambda f=name: self.copy_as(self.grid_of(kind), f))
            for name in COPY_CHOICES
        }
        choices["copy_selection"] = lambda: self.copy_selection(self.grid_of(kind))
        choices["copy_format"] = lambda: self.open_copy_formats(selector)
        return choices

    # -------------------------------------------------------------- formato

    def show_copy_format(self) -> None:
        label = f"{LABELS[self.theme_state.copy.format]} ▾"  # type: ignore[attr-defined]
        for selector in FORMAT_BUTTONS:
            for button in self.screen_stack[0].query(selector):  # type: ignore[attr-defined]
                button.label = label

    def open_copy_formats(self, selector: str) -> None:
        prefs = self.theme_state.copy  # type: ignore[attr-defined]
        found = self.screen_stack[0].query(selector)  # type: ignore[attr-defined]
        region = found.first().region if found else None
        x, y = (region.x, region.y + 1) if region else (0, 0)
        menu = ContextMenu(
            format_items(prefs.format, prefs.headers),
            x,
            y,
            dropdown=True,
            current=f"fmt:{prefs.format}",
        )
        self.push_screen(menu, self._copy_format_chosen)  # type: ignore[attr-defined]

    def _copy_format_chosen(self, choice: str | None) -> None:
        if choice is None:
            return
        prefs = self.theme_state.copy  # type: ignore[attr-defined]
        if choice == "headers":
            key, value = "headers", not prefs.headers
            message = f"Encabezados al copiar: {'sí' if value else 'no'}"
        else:
            key, value = "format", choice.removeprefix("fmt:")
            message = f"Formato de copia: {LABELS[value]}"
        self.theme_state = replace(self.theme_state, copy=replace(prefs, **{key: value}))  # type: ignore[attr-defined]
        self.show_copy_format()
        error = persist_copy_pref(
            self.config_path,  # type: ignore[attr-defined]
            key,
            value,
            self.available_themes,  # type: ignore[attr-defined]
        )
        if error:
            self.notify(f"{message}. {error}", severity="warning", timeout=10)  # type: ignore[attr-defined]
        else:
            self.notify(f"{message}, guardado en theme.toml")  # type: ignore[attr-defined]

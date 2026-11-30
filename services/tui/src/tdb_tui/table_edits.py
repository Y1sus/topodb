# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Mixin de TdbApp para editar la cuadrícula de datos: celdas, filas, vista previa y Submit.
"""Todo cambio es local hasta Submit. Submit pasa SIEMPRE por la vista previa; la escritura la hace
`Session.apply_edits` en un worker (transacción única, guard y política del ambiente).
"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from tdb_contracts import MAX_CHANGES, Action, EditKind, Statement, StatementKind
from tdb_session.api import Confirmation, ConfirmationRequired, EditFailed, PlanRejected

from tdb_tui.data_model import TableTab
from tdb_tui.data_panel import DataGrid, DataPanel
from tdb_tui.edit_model import (
    build_change_set,
    coerce,
    editable_value,
    kind_of,
    mongo_block,
    to_value,
)
from tdb_tui.edit_screens import PreviewEditsModal, summary
from tdb_tui.flow import Gate, GateKind, describe_error
from tdb_tui.grid_copy import MAX_CELLS as MAX_SELECTED_CELLS
from tdb_tui.grid_edit import pending_text
from tdb_tui.grid_select import Rect, area, cells_of
from tdb_tui.model import cell_text
from tdb_tui.screens import ChoiceModal, ConfirmRunModal

KINDS = {
    EditKind.UPDATE: StatementKind.UPDATE,
    EditKind.INSERT: StatementKind.INSERT,
    EditKind.DELETE: StatementKind.DELETE,
}
# Acciones del panel que recargan la página y por eso descartan lo pendiente.
DISCARDING = frozenset({"reload", "prev", "next", "page_size", "apply_filters"})
EDIT_REQUESTS = frozenset(
    {
        "edit_cell",
        "set_null",
        "revert_cell",
        "delete_row",
        "dup_row",
        "add_row",
        "submit_edits",
        "revert_edits",
    }
)


class TableEdits:
    """Métodos de `TdbApp` para la edición de celdas del panel de datos."""

    def grid_focused(self) -> bool:
        return isinstance(self.focused, DataGrid)  # type: ignore[attr-defined]

    # ------------------------------------------------------------- descartar

    def confirm_discard(self, tab: TableTab, proceed: Callable[[], None]) -> None:
        """Con cambios pendientes (en el buffer o recuperados y sin cargar) pide permiso para
        descartarlos antes de `proceed`."""
        if tab.edits.empty and not tab.restored_pending:
            proceed()
            return
        what = (
            "Los cambios pendientes guardados" if tab.edits.empty else pending_text(tab.edits.count)
        )

        def answer(yes: Any) -> None:
            if yes:
                tab.edits.clear()
                tab.restored_pending = ""
                proceed()

        self.push_screen(  # type: ignore[attr-defined]
            ChoiceModal(
                "Descartar cambios",
                f"{what} en {tab.title} se perderán.",
                "Descartar",
                "Cancelar",
                danger=True,
            ),
            answer,
        )

    # ------------------------------------------------------------ despacho

    def edit_request(self, action: str) -> None:
        panel: DataPanel = self.data_panel  # type: ignore[attr-defined]
        tab = panel.current
        if tab is None:
            self.notify("No hay una tabla abierta", severity="warning")  # type: ignore[attr-defined]
            return
        if tab.applying:
            self._warn("Espera: se están aplicando los cambios")
            return
        if action == "revert_edits":
            self._revert_all(tab)
            return
        if action == "submit_edits":
            self._submit(tab)
            return
        if not self._edit_ok(tab):
            return
        rects = panel.grid.selection_rects()
        if rects and action in ("set_null", "delete_row"):
            self._on_selection(tab, action, rects)
            return
        coord = panel.grid.cursor_coordinate
        row, col = coord.row, coord.column
        if action == "add_row":
            self._add_row(tab)
        elif not 0 <= row < tab.view_rows:
            self.notify("No hay celda seleccionada", severity="warning")  # type: ignore[attr-defined]
        elif action == "edit_cell":
            self._begin(tab, row, col)
        elif action == "set_null":
            self._store(tab, row, col, None)
        elif action == "revert_cell":
            self._revert_cell(tab, row, col)
        elif action == "delete_row":
            self._toggle_delete(tab, row)
        elif action == "dup_row":
            self._duplicate_row(tab, row)

    # ------------------------------------------------------------ selección

    def _on_selection(self, tab: TableTab, action: str, rects: list[Rect]) -> None:
        """Poner NULL o borrar sobre la selección: solo cambia lo pendiente; sale por Submit."""
        if area(rects) > MAX_SELECTED_CELLS:
            self._warn(f"Selección demasiado grande (tope {MAX_SELECTED_CELLS} celdas)")
            return
        cells = [(r, c) for r, c in cells_of(rects) if r < tab.view_rows]
        n = len(tab.rows)
        edits = tab.edits
        touched = {r for r, _ in cells if r < n}
        total = len(set(edits.updates) | edits.deletes | touched) + len(edits.inserts)
        if total > MAX_CHANGES:
            self._warn(
                f"Son {total} filas con cambios y un envío admite {MAX_CHANGES}: "
                "selecciona menos o envía antes los pendientes"
            )
            return
        grid = self.data_panel.grid  # type: ignore[attr-defined]
        saved = grid.snapshot()
        if action == "delete_row":
            message, severity = self._delete_rows(tab, sorted({r for r, _ in cells}))
        else:
            message, severity = self._null_cells(tab, cells)
        self._refresh(tab)
        grid.restore(saved)
        self.notify(message, severity=severity)  # type: ignore[attr-defined]

    def _delete_rows(self, tab: TableTab, rows: list[int]) -> tuple[str, str]:
        """Marca (no alterna) las filas cargadas y descarta las nuevas sin enviar."""
        n = len(tab.rows)
        for row in sorted(rows, reverse=True):  # las nuevas se quitan de atrás hacia delante
            tab.edits.mark_delete(row, n)
        marked = sum(1 for r in rows if r < n)
        parts = []
        if marked:
            parts.append(f"{marked} fila(s) marcadas para borrar")
        if len(rows) > marked:
            parts.append(f"{len(rows) - marked} fila(s) nuevas descartadas")
        return "; ".join(parts) or "No hay filas que borrar", "information"

    def _null_cells(self, tab: TableTab, cells: list[tuple[int, int]]) -> tuple[str, str]:
        n = len(tab.rows)
        done = 0
        reasons: dict[str, int] = {}
        for row, col in cells:
            reason = self._cell_block(tab, row, col) or self._null_block(tab, col)
            if reason:
                reasons[reason] = reasons.get(reason, 0) + 1
                continue
            original = tab.rows[row][col] if row < n else None
            tab.edits.set_cell(row, n, tab.columns[col].name, None, original)
            done += 1
        message = f"NULL en {done} celda(s)"
        if not reasons:
            return message, "information"
        why = "; ".join(f"{text} ({count})" for text, count in list(reasons.items())[:3])
        return f"{message}; {sum(reasons.values())} sin cambios: {why}", "warning"

    def _null_block(self, tab: TableTab, col: int) -> str:
        """Motivo por el que la columna no admite NULL ("" si lo admite)."""
        name = tab.columns[col].name
        column = next(
            (c for c in (tab.schema.columns if tab.schema else ()) if c.name == name), None
        )
        return f"{name} no admite NULL" if column is not None and not column.nullable else ""

    def _edit_ok(self, tab: TableTab) -> bool:
        """`False` (con aviso) si la pestaña no se puede editar ahora."""
        reason = tab.edit_state()[1] if tab.loaded else "Sin datos cargados"
        if not reason and (tab.loading or tab.applying):
            reason = "Espera a que termine la operación en curso"
        if reason:
            self.notify(reason, severity="warning")  # type: ignore[attr-defined]
        return not reason

    def _refresh(self, tab: TableTab) -> None:
        self.data_panel.render_rows()  # type: ignore[attr-defined]
        self.data_panel.render_tabs()  # type: ignore[attr-defined]

    # --------------------------------------------------------------- celdas

    def _cell_block(self, tab: TableTab, row: int, col: int) -> str:
        """Motivo por el que esa celda no se edita ("" si se puede)."""
        if row in tab.edits.deletes:
            return "La fila está marcada para borrar"
        if not editable_value(tab.value_at(row, col)):
            return "Valor binario o anidado: solo lectura"
        if tab.mongo:
            column = tab.columns[col]
            schema = next(
                (c for c in (tab.schema.columns if tab.schema else ()) if c.name == column.name),
                None,
            )
            return mongo_block(
                column.name,
                column.type_name,
                schema.type_name if schema else "",
                new=row >= len(tab.rows),
            )
        return ""

    def _begin(self, tab: TableTab, row: int, col: int) -> None:
        block = self._cell_block(tab, row, col)
        if block:
            self._warn(block)
            return
        value = tab.value_at(row, col)
        self.data_panel.begin_edit(row, col, cell_text(value), null=value is None)  # type: ignore[attr-defined]

    def on_data_panel_cell_edited(self, msg: DataPanel.CellEdited) -> None:
        panel: DataPanel = self.data_panel  # type: ignore[attr-defined]
        tab = panel.current
        if tab is None or not self._edit_ok(tab):
            return
        if self._store(tab, msg.row, msg.col, msg.text, typed=msg.text is not None):
            panel.end_edit()

    def _store(
        self, tab: TableTab, row: int, col: int, text: str | None, typed: bool = False
    ) -> bool:
        """Guarda el valor en el buffer; `False` (con aviso) si es inválido y nada cambia."""
        block = self._cell_block(tab, row, col)
        if block:
            self._warn(block)
            return False
        column = tab.columns[col]
        n = len(tab.rows)
        original = tab.rows[row][col] if row < n else None
        schema_col = next(
            (c for c in (tab.schema.columns if tab.schema else ()) if c.name == column.name), None
        )
        if text is None:
            if reason := self._null_block(tab, col):
                self._warn(reason)
                return False
            value = None
        elif typed and original is None and row < n and text == "":
            return True  # Enter sin escribir sobre un NULL: se queda NULL
        else:
            kind = kind_of(
                schema_col.type_name if schema_col else column.type_name, original, mongo=tab.mongo
            )
            try:
                value = coerce(text, kind)
            except ValueError as exc:
                self._warn(f"Valor inválido para {column.name} ({column.type_name}): {exc}")
                return False
        if (
            not tab.edits.set_cell(row, n, column.name, value, original)
            and row in tab.edits.deletes
        ):
            self._warn("La fila está marcada para borrar")
            return False
        self._refresh(tab)
        return True

    def _warn(self, message: str) -> None:
        self.notify(message, severity="warning")  # type: ignore[attr-defined]

    def _revert_cell(self, tab: TableTab, row: int, col: int) -> None:
        if tab.edits.revert_cell(row, len(tab.rows), tab.columns[col].name):
            self._refresh(tab)
        else:
            self._warn("La celda no tiene cambios")

    # ---------------------------------------------------------------- filas

    def _add_row(self, tab: TableTab) -> None:
        tab.edits.add_insert()
        self._refresh(tab)
        panel: DataPanel = self.data_panel  # type: ignore[attr-defined]
        panel.move_cursor_to(tab.view_rows - 1, 0)
        panel.grid.focus()

    def _toggle_delete(self, tab: TableTab, row: int) -> None:
        n = len(tab.rows)
        if row in tab.edits.deletes:
            tab.edits.revert_row(row, n)
        else:
            tab.edits.mark_delete(row, n)
        self._refresh(tab)

    def _duplicate_row(self, tab: TableTab, row: int) -> None:
        """Fila nueva con los valores de la actual, sin la clave (se escribe a mano)."""
        key, _ = tab.edit_state()
        values = {}
        for col, column in enumerate(tab.columns):
            value = tab.value_at(row, col)
            if (
                column.name not in key
                and editable_value(value)
                and not self._cell_block(tab, row, col)
            ):
                values[column.name] = to_value(value)
        idx = tab.edits.add_insert()
        tab.edits.inserts[idx].update(values)
        self._refresh(tab)
        self.data_panel.move_cursor_to(tab.view_rows - 1, 0)  # type: ignore[attr-defined]
        self.notify("Fila duplicada sin la clave: complétala antes de Submit")  # type: ignore[attr-defined]

    def _revert_all(self, tab: TableTab) -> None:
        if tab.edits.empty:
            self._warn("No hay cambios pendientes")
            return
        n = tab.edits.count
        tab.edits.clear()
        self._refresh(tab)
        self.notify(f"{pending_text(n)} descartados")  # type: ignore[attr-defined]

    # --------------------------------------------------------------- submit

    def _submit(self, tab: TableTab) -> None:
        if not self._edit_ok(tab):
            return
        if tab.edits.empty:
            self._warn("No hay cambios pendientes")
            return
        session = self.sessions.get(tab.conn_id)  # type: ignore[attr-defined]
        if session is None:
            self._warn("La conexión de esta pestaña ya no está abierta")
            return
        if self._busy_warning():  # type: ignore[attr-defined]
            return
        key, _ = tab.edit_state()
        try:
            cs = build_change_set(
                tab.table,
                tab.database,
                key,
                tuple(c.name for c in tab.columns),
                tab.rows,
                tab.edits,
            )
            statements = tuple(session.preview_edits(cs))
        except Exception as exc:  # noqa: BLE001  (ValueError, ContractError, EditFailed, SessionClosed...)
            self.notify(f"No se puede enviar: {exc}", severity="error", timeout=10)  # type: ignore[attr-defined]
            return
        modal = PreviewEditsModal(tab.title, statements, summary(tab.edits))

        def answer(yes: Any) -> None:
            if yes:
                self._apply(tab, session, cs, statements, None)
            else:
                self.notify("Envío cancelado: los cambios siguen pendientes", timeout=3)  # type: ignore[attr-defined]

        self.push_screen(modal, answer)  # type: ignore[attr-defined]

    def _apply(
        self,
        tab: TableTab,
        session: Any,
        cs: Any,
        statements: tuple[str, ...],
        confirmation: Confirmation | None,
    ) -> None:
        tab.applying = tab.loading = True
        self.data_panel.render_rows()  # type: ignore[attr-defined]
        self.poke()  # type: ignore[attr-defined]

        def done() -> bool:
            tab.applying = tab.loading = False
            tab.edit_cancel = False
            return tab in self.data_panel.tabs  # type: ignore[attr-defined]

        def ok(result: Any) -> None:
            if not done():
                return
            tab.edits.clear()
            tab.total = None
            n = result.applied
            self.notify(  # type: ignore[attr-defined]
                f"{n} {'cambio aplicado' if n == 1 else 'cambios aplicados'} en {tab.title} "
                f"({result.elapsed:.2f} s)"
            )
            self._load_page(tab)  # type: ignore[attr-defined]

        def fail(exc: BaseException) -> None:
            cancelled = tab.edit_cancel and not isinstance(exc, ConfirmationRequired)
            if not done():
                return
            self.data_panel.render_rows()  # type: ignore[attr-defined]
            if isinstance(exc, ConfirmationRequired):
                self._confirm_apply(tab, session, cs, statements, exc)
                return
            if cancelled:
                self.notify(  # type: ignore[attr-defined]
                    "Ediciones canceladas, nada se aplicó. Los cambios siguen pendientes.",
                    severity="warning",
                )
                return
            self.notify(  # type: ignore[attr-defined]
                f"{self._apply_error(exc)}. Los cambios siguen pendientes.",
                severity="error",
                timeout=10,
            )

        self._bg(  # type: ignore[attr-defined]
            lambda: session.apply_edits(cs, confirmation), ok, fail, name="apply-edits"
        )

    def applying_tab(self) -> TableTab | None:
        return next((t for t in self._data_tabs() if t.applying), None)  # type: ignore[attr-defined]

    def cancel_edits(self) -> bool:
        """`esc` durante el envío: `session.cancel()`; los pendientes quedan. `False` si no hay."""
        tab = self.applying_tab()
        session = self.sessions.get(tab.conn_id) if tab is not None else None  # type: ignore[attr-defined]
        if tab is None or tab.edit_cancel:
            return tab is not None
        tab.edit_cancel = True
        if session is None:
            return True
        self._bg(  # type: ignore[attr-defined]
            session.cancel,
            lambda _: self.notify("Cancelación enviada", severity="warning"),  # type: ignore[attr-defined]
            lambda e: self.notify(  # type: ignore[attr-defined]
                f"No se pudo cancelar: {describe_error(e)}", severity="error"
            ),
            name="cancel-edits",
        )
        return True

    @staticmethod
    def _apply_error(exc: BaseException) -> str:
        message = str(exc).strip() or type(exc).__name__
        if isinstance(exc, EditFailed):
            return f"No se aplicó nada (rollback): {message}"
        if isinstance(exc, PlanRejected):
            return f"Rechazado por la política: {message}"
        return f"No se pudieron aplicar los cambios: {message}" if str(exc) else describe_error(exc)

    def _confirm_apply(
        self,
        tab: TableTab,
        session: Any,
        cs: Any,
        statements: tuple[str, ...],
        need: ConfirmationRequired,
    ) -> None:
        typing = need.action is Action.CONFIRM_TYPING_NAME
        if typing and not need.confirm_text:
            self.notify("Confirmación inválida de la política", severity="error")  # type: ignore[attr-defined]
            return
        gate = Gate(GateKind.TYPING if typing else GateKind.CONFIRM, need.confirm_text, ())
        kinds = [KINDS[c.kind] for c in cs.changes]
        plan = SimpleNamespace(
            statements=tuple(
                Statement(text=sql, kind=kinds[i] if i < len(kinds) else StatementKind.OTHER)
                for i, sql in enumerate(statements)
            )
        )
        conn = self.connection(tab.conn_id)  # type: ignore[attr-defined]
        env = conn.environment if conn else ""

        def answer(typed: Any) -> None:
            if typed is None:
                self.notify("Envío cancelado: los cambios siguen pendientes", timeout=3)  # type: ignore[attr-defined]
                return
            self._apply(tab, session, cs, statements, Confirmation(need.plan_id, typed or None))

        self.push_screen(ConfirmRunModal(plan, gate, env, typing), answer)  # type: ignore[attr-defined]


__all__ = ["DISCARDING", "EDIT_REQUESTS", "TableEdits"]

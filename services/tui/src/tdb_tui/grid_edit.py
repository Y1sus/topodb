# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Widgets de edición de la cuadrícula: campo sobre la celda y barra Submit/Revert/+/−.
from __future__ import annotations

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.message import Message
from textual.widgets import Input, Static

from tdb_tui.keymap import EDIT_ACTIONS, make_bindings
from tdb_tui.ui import ActionButton

MIN_EDITOR_WIDTH = 14


def pending_text(count: int) -> str:
    return f"{count} cambio pendiente" if count == 1 else f"{count} cambios pendientes"


class CellEditor(Input):
    """Campo de una línea que se coloca sobre la celda; Enter confirma, Esc cancela."""

    BINDINGS = [
        Binding("escape", "cancel_edit", "Cancelar", show=False),
        *make_bindings([a for a in EDIT_ACTIONS if a == "set_null"]),
    ]

    class Cancelled(Message):
        pass

    class Nulled(Message):
        pass

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.cell: tuple[int, int] | None = None

    def action_cancel_edit(self) -> None:
        self.post_message(self.Cancelled())

    def action_set_null(self) -> None:
        self.post_message(self.Nulled())

    def on_blur(self, _event: events.Blur) -> None:
        if self.display:
            self.post_message(self.Cancelled())


class EditBar(Horizontal):
    """Una línea: Submit, Revert, insertar, borrar y el contador de cambios pendientes."""

    def compose(self) -> ComposeResult:
        yield ActionButton("Submit", "ctrl+s", id="d-submit", tooltip="Enviar los cambios")
        yield ActionButton("Revert", "ctrl+z", id="d-revert", tooltip="Descartar los cambios")
        yield ActionButton("+", id="d-add", tooltip="Insertar fila")
        yield ActionButton("−", id="d-del", tooltip="Marcar fila para borrar")
        yield Static("", id="d-mode", markup=False)

    def show(self, *, count: int, reason: str, can_add: bool, can_delete: bool, busy: bool) -> None:
        """`reason` no vacío = solo lectura: sin botones de edición y con el motivo a la vista."""
        locked = bool(reason) or busy
        self.query_one("#d-submit", ActionButton).disabled = locked or count == 0
        self.query_one("#d-revert", ActionButton).disabled = busy or count == 0
        self.query_one("#d-add", ActionButton).disabled = locked or not can_add
        self.query_one("#d-del", ActionButton).disabled = locked or not can_delete
        mode = self.query_one("#d-mode", Static)
        mode.set_class(bool(reason), "-readonly")
        mode.update(reason or (pending_text(count) if count else "Sin cambios pendientes"))

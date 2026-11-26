# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modal de vista previa de los cambios de la cuadrícula: SQL exacto con scroll, Enviar y Cancelar.
from __future__ import annotations

from collections.abc import Sequence

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Label, Static

from tdb_tui.edit_model import EditBuffer
from tdb_tui.screens import BaseModal
from tdb_tui.ui import KEY_ESC, ActionButton, sql_block, title_text


def summary(buf: EditBuffer) -> str:
    """`2 actualizaciones, 1 inserción, 1 borrado` (solo lo que hay)."""
    parts = [
        (len(buf.updates), "actualización", "actualizaciones"),
        (len(buf.inserts), "inserción", "inserciones"),
        (len(buf.deletes), "borrado", "borrados"),
    ]
    return ", ".join(f"{n} {one if n == 1 else many}" for n, one, many in parts if n)


class PreviewEditsModal(BaseModal):
    """Muestra lo que se enviará; el foco inicia en Cancelar: nada se envía sin elegir Enviar."""

    DEFAULT_CSS = """
    PreviewEditsModal > Vertical { width: 90%; max-width: 120; }
    PreviewEditsModal #sql { height: auto; max-height: 50vh; background: $background;
        border-left: thick $primary; padding: 0 1; }
    PreviewEditsModal #sum { margin-top: 1; }
    """

    def __init__(self, title: str, statements: Sequence[str], detail: str) -> None:
        super().__init__()
        self._title, self._statements, self._detail = title, tuple(statements), detail

    def compose(self) -> ComposeResult:
        n = len(self._statements)
        body = Text()
        for i, sql in enumerate(self._statements):
            if i:
                body.append("\n")
            body.append_text(sql_block(self, sql))
        with Vertical():
            yield Label(
                title_text(self, "warn", f"Vista previa: {n} cambio{'' if n == 1 else 's'}"),
                classes="title",
                markup=False,
            )
            with VerticalScroll(id="sql"):
                yield Static(body, id="sql-text", markup=False)
            yield Static(f"{self._title}: {self._detail}", id="sum", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Cancelar", KEY_ESC, id="cancel")
                yield ActionButton("Enviar", id="send", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#cancel", Button).focus()
        self.query_one("#sql", VerticalScroll).can_focus = True

    def action_cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#send")
    def _send(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#cancel")
    def _cancel(self) -> None:
        self.dismiss(False)

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modal con el detalle de las marcas de una línea (mensaje, advertencias, filas, tiempo, lugar).
from __future__ import annotations

from collections.abc import Callable, Sequence

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Label, Static

from tdb_tui.screens import BaseModal
from tdb_tui.ui import KEY_ESC, ActionButton, title_text


class MarkDetailModal(BaseModal):
    """Detalle de una marca; `Copiar` lleva el texto completo al portapapeles."""

    DEFAULT_CSS = """
    MarkDetailModal > Vertical { width: 70; }
    MarkDetailModal .body { max-height: 20; }
    """
    BINDINGS = [
        *BaseModal.BINDINGS,
        Binding("c", "copy", show=False),
        Binding("up", "scroll(-1)", show=False),
        Binding("down", "scroll(1)", show=False),
    ]

    def __init__(self, title: str, lines: Sequence[str], copy: Callable[[str], None]) -> None:
        super().__init__()
        self._title, self._lines, self._copy = title, list(lines), copy

    @property
    def text(self) -> str:
        return "\n".join(self._lines)

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title_text(self, "info", self._title), classes="title", markup=False)
            with VerticalScroll(classes="body", can_focus=False):
                yield Static(self.text, id="md-text", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Copiar", "c", id="md-copy", variant="primary")
                yield ActionButton("Cerrar", KEY_ESC, id="md-close")

    def action_copy(self) -> None:
        self._copy(self.text)

    def action_scroll(self, lines: int) -> None:
        self.query_one(".body", VerticalScroll).scroll_relative(y=lines, animate=False)

    @on(Button.Pressed, "#md-copy")
    def _copy_pressed(self) -> None:
        self.action_copy()

    @on(Button.Pressed, "#md-close")
    def _close(self) -> None:
        self.dismiss(None)

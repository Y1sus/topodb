# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modal para importar conexiones de DataGrip: ruta de .idea, ensayo en seco y aplicar con copia.
from __future__ import annotations

from typing import Any

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, Label, Static

from tdb_tui.screens import BaseModal
from tdb_tui.ui import KEY_ESC, ActionButton, title_text

HINT = "Carpeta .idea del proyecto de DataGrip (acepta ~). Primero «Ensayo»: no escribe nada."


class ImportModal(BaseModal):
    """Ensayo (`import_datagrip`) y aplicar (`apply_import` con `merge`); sin contraseñas."""

    DEFAULT_CSS = """
    ImportModal > Vertical { width: 90; }
    ImportModal #im-hint { color: $tdb-muted; height: auto; margin-bottom: 1; }
    ImportModal #im-body { height: 14; background: $background; padding: 0 1; }
    """

    def __init__(self, ops: Any, path: str = "") -> None:
        super().__init__()
        self.ops = ops
        self._path = path
        self.result: Any = None
        self.busy = False

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(
                title_text(self, "db", "Importar de DataGrip"), classes="title", markup=False
            )
            yield Static(HINT, id="im-hint", markup=False)
            yield Input(self._path, id="im-path", placeholder="~/DataGripProjects/<proyecto>/.idea")
            with VerticalScroll(id="im-body", can_focus=False):
                yield Static("", id="im-result", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Ensayo", id="im-dry", variant="primary")
                yield ActionButton("Aplicar", id="im-apply", disabled=True)
                yield ActionButton("Cerrar", KEY_ESC, id="im-close")

    def on_mount(self) -> None:
        self.query_one("#im-path", Input).focus()

    def show(self, lines: list[str]) -> None:
        self.query_one("#im-result", Static).update("\n".join(lines))

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.query_one("#im-dry", Button).disabled = busy
        self.query_one("#im-apply", Button).disabled = busy or not self.can_apply

    @property
    def can_apply(self) -> bool:
        return self.result is not None and self.ops.import_new_count(self.result) > 0

    @on(Input.Changed, "#im-path")
    def _path_changed(self) -> None:
        self.result = None
        self.query_one("#im-apply", Button).disabled = True

    @on(Input.Submitted, "#im-path")
    @on(Button.Pressed, "#im-dry")
    def _dry(self) -> None:
        if not self.busy:
            self.ops.import_dry_run(self, self.query_one("#im-path", Input).value)

    @on(Button.Pressed, "#im-apply")
    def _apply(self) -> None:
        if not self.busy and self.can_apply:
            self.ops.import_confirm_apply(self)

    @on(Button.Pressed, "#im-close")
    def _close(self) -> None:
        self.dismiss(None)

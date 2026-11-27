# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pantallas de «Comparar esquemas»: elegir dos conexiones abiertas y ver el informe de diferencias.
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, Label, Select, Static

from tdb_tui.screens import BaseModal
from tdb_tui.ui import KEY_ENTER, KEY_ESC, ActionButton, cell_painter, title_text

SUMMARY_LABEL = {
    "table_only_left": "tabla(s) solo a la izquierda",
    "table_only_right": "tabla(s) solo a la derecha",
    "column_only_left": "columna(s) solo a la izquierda",
    "column_only_right": "columna(s) solo a la derecha",
    "column_changed": "columna(s) cambiada(s)",
    "primary_key_changed": "clave(s) primaria(s) cambiada(s)",
    "index_only_left": "índice(s) solo a la izquierda",
    "index_only_right": "índice(s) solo a la derecha",
    "index_changed": "índice(s) cambiado(s)",
    "foreign_key_only_left": "FK solo a la izquierda",
    "foreign_key_only_right": "FK solo a la derecha",
    "foreign_key_changed": "FK cambiada(s)",
}


@dataclass(frozen=True)
class DiffChoice:
    left: str
    right: str
    left_db: str | None
    right_db: str | None


class SchemaPickModal(BaseModal):
    """Elige dos conexiones abiertas (y base opcional por lado)."""

    DEFAULT_CSS = """
    SchemaPickModal Select { margin-bottom: 1; }
    SchemaPickModal #sd-error { color: $tdb-bad; height: auto; }
    SchemaPickModal .side { color: $tdb-muted; text-style: bold; }
    """

    def __init__(self, options: Sequence[tuple[str, str]], default: str | None = None) -> None:
        super().__init__()
        self._options = list(options)
        ids = [v for _, v in self._options]
        self._left = default if default in ids else (ids[0] if ids else None)
        rest = [i for i in ids if i != self._left]
        self._right = rest[0] if rest else self._left

    def compose(self) -> ComposeResult:
        paint_cell = cell_painter(self)  # un `str` en una opción se leería como marcado
        options = [(paint_cell(name), value) for name, value in self._options]
        with Vertical():
            yield Label(
                title_text(self, "diff", "Comparar esquemas (solo lectura)"),
                classes="title",
                markup=False,
            )
            yield Label("Izquierda", classes="side", markup=False)
            yield Select(options, allow_blank=False, value=self._left, id="sd-left")
            yield Input(placeholder="base o esquema (opcional)", id="sd-left-db")
            yield Label("Derecha", classes="side", markup=False)
            yield Select(options, allow_blank=False, value=self._right, id="sd-right")
            yield Input(placeholder="base o esquema (opcional)", id="sd-right-db")
            yield Static("", id="sd-error", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Cancelar", KEY_ESC, id="sd-cancel")
                yield ActionButton("Comparar", KEY_ENTER, id="sd-ok", variant="primary")

    @on(Button.Pressed, "#sd-ok")
    def submit(self) -> None:
        left = self.query_one("#sd-left", Select).value
        right = self.query_one("#sd-right", Select).value
        ldb = self.query_one("#sd-left-db", Input).value.strip() or None
        rdb = self.query_one("#sd-right-db", Input).value.strip() or None
        if left == Select.BLANK or right == Select.BLANK:
            return
        if left == right and ldb == rdb:
            self.query_one("#sd-error", Static).update(
                "Elige dos conexiones distintas o dos bases distintas"
            )
            return
        self.dismiss(DiffChoice(str(left), str(right), ldb, rdb))

    @on(Button.Pressed, "#sd-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)


class SchemaDiffScreen(BaseModal):
    """Informe de diferencias desplazable, con copiar y exportar a archivo."""

    DEFAULT_CSS = """
    SchemaDiffScreen > #sd-box { width: 100%; height: 100%; max-height: 100%; }
    SchemaDiffScreen #sd-scroll { height: 1fr; border: round $panel; background: $background;
        padding: 0 1; }
    SchemaDiffScreen #sd-scroll:focus { border: round $primary; }
    SchemaDiffScreen #sd-summary { height: auto; color: $tdb-muted; }
    """

    def __init__(
        self,
        report: str,
        summary: str,
        copy: Callable[[str], None],
        save: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.report, self.summary = report, summary
        self._copy, self._save = copy, save

    def compose(self) -> ComposeResult:
        with Vertical(id="sd-box"):
            yield Label(
                title_text(self, "diff", "Diferencias de esquema"),
                classes="title",
                markup=False,
            )
            yield Static(self.summary, id="sd-summary", markup=False)
            with VerticalScroll(id="sd-scroll"):
                yield Static(self.report, id="sd-report", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Copiar", id="sd-copy")
                yield ActionButton("Exportar", id="sd-save", tooltip="Exportar a archivo")
                yield ActionButton("Cerrar", KEY_ESC, id="sd-close", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#sd-scroll").focus()

    @on(Button.Pressed, "#sd-copy")
    def _do_copy(self) -> None:
        self._copy(self.report)

    @on(Button.Pressed, "#sd-save")
    def _do_save(self) -> None:
        self._save(self.report)

    @on(Button.Pressed, "#sd-close")
    def _close(self) -> None:
        self.dismiss(None)

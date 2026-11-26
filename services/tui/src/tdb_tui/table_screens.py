# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modales de tabla: DDL de solo lectura con resaltado SQL y propiedades (columnas, claves, índices).
from __future__ import annotations

from collections.abc import Callable

from tdb_contracts import TableSchema
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Label, Static, TextArea

from tdb_tui.screens import BaseModal
from tdb_tui.theme import patch_sql_highlight, text_area_theme
from tdb_tui.ui import KEY_ESC, ActionButton, title_text


def properties_text(schema: TableSchema, *, mongo: bool = False) -> str:
    """Texto plano de columnas, clave primaria, índices y claves foráneas de una tabla."""
    word = "Campos" if mongo else "Columnas"
    rows = [("nombre", "tipo", "nulo", "default", "extra")]
    for c in schema.columns:
        rows.append((c.name, c.type_name, "sí" if c.nullable else "no", c.default or "", c.extra))
    widths = [max(len(r[i]) for r in rows) for i in range(5)]
    lines = [f"{word} ({len(schema.columns)})"]
    for r in rows:
        lines.append("  " + "  ".join(v.ljust(w) for v, w in zip(r, widths, strict=True)).rstrip())
    if schema.primary_key:
        lines += ["", f"Clave primaria: {', '.join(schema.primary_key)}"]
    if schema.indexes:
        lines += ["", f"Índices ({len(schema.indexes)})"]
        for ix in schema.indexes:
            lines.append(
                f"  {ix.name}  ({', '.join(ix.columns)})" + ("  único" if ix.unique else "")
            )
    if schema.foreign_keys:
        lines += ["", f"Claves foráneas ({len(schema.foreign_keys)})"]
        for fk in schema.foreign_keys:
            rule = "".join(
                f"  {n} {v}"
                for n, v in (("ON DELETE", fk.on_delete), ("ON UPDATE", fk.on_update))
                if v
            )
            lines.append(
                f"  {fk.name}  ({', '.join(fk.columns)}) -> "
                f"{fk.ref_table}({', '.join(fk.ref_columns)}){rule}"
            )
    return "\n".join(lines)


class DdlModal(BaseModal):
    """DDL en un `TextArea` de solo lectura con el resaltado del tema y botón «Copiar»."""

    DEFAULT_CSS = """
    DdlModal #ddl-text { height: auto; min-height: 3; max-height: 40vh; border: none;
        background: $background; padding: 0 1; }
    """

    def __init__(self, title: str, ddl: str, copy: Callable[[str], None]) -> None:
        super().__init__()
        self._title, self.ddl, self._copy = title, ddl, copy

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(
                title_text(self, "db", f"DDL de {self._title}"), classes="title", markup=False
            )
            yield TextArea(
                self.ddl, language="sql", read_only=True, show_line_numbers=False, id="ddl-text"
            )
            with Horizontal(classes="buttons"):
                yield ActionButton("Cerrar", KEY_ESC, id="close")
                yield ActionButton("Copiar", id="copy", variant="primary")

    def on_mount(self) -> None:
        area = self.query_one("#ddl-text", TextArea)
        patch_sql_highlight(area)
        try:
            theme = text_area_theme(self.app.current_theme)
            area.register_theme(theme)
            area.theme = theme.name
        except Exception:  # noqa: BLE001, S110
            pass
        self.query_one("#copy", Button).focus()

    @on(Button.Pressed, "#copy")
    def _copy_pressed(self) -> None:
        self._copy(self.ddl)

    @on(Button.Pressed, "#close")
    def _close(self) -> None:
        self.dismiss(None)


class PropertiesModal(BaseModal):
    """Propiedades de una tabla a partir de `TableSchema` (columnas, claves, índices)."""

    DEFAULT_CSS = """
    PropertiesModal .body { max-height: 55vh; }
    """
    BINDINGS = [
        *BaseModal.BINDINGS,
        Binding("up", "scroll('up')", show=False),
        Binding("down", "scroll('down')", show=False),
        Binding("pageup", "scroll('page_up')", show=False),
        Binding("pagedown", "scroll('page_down')", show=False),
    ]

    def __init__(self, title: str, schema: TableSchema, *, mongo: bool = False) -> None:
        super().__init__()
        self._title, self.schema, self.mongo = title, schema, mongo

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(
                title_text(self, "info", f"Propiedades de {self._title}"),
                classes="title",
                markup=False,
            )
            with VerticalScroll(classes="body", can_focus=False):
                yield Static(
                    properties_text(self.schema, mongo=self.mongo), id="props", markup=False
                )
            with Horizontal(classes="buttons"):
                yield ActionButton("Cerrar", KEY_ESC, id="close", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#close", Button).focus()

    def action_scroll(self, how: str) -> None:
        body = self.query_one(".body", VerticalScroll)
        {
            "up": body.scroll_up,
            "down": body.scroll_down,
            "page_up": body.scroll_page_up,
            "page_down": body.scroll_page_down,
        }[how]()

    @on(Button.Pressed, "#close")
    def _close(self) -> None:
        self.dismiss(None)

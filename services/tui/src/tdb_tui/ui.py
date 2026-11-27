# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Piezas de diseño comunes: botón plano con tecla, título con icono y bloque de SQL resaltado.
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from rich.text import Text
from textual.content import Content
from textual.widget import Widget
from textual.widgets import Button, Checkbox, RadioButton

from tdb_tui.model import MAX_CELL, display, visible_text

KEY_ENTER = "⏎"
KEY_ESC = "esc"

_SQL_WORDS = re.compile(
    r"\b(select|from|where|insert|into|values|update|set|delete|drop|alter|create|truncate|"
    r"table|database|join|group|order|by|limit|and|or|not|null|union|begin|commit|rollback)\b",
    re.IGNORECASE,
)


class ActionButton(Button):
    """Botón plano de una línea: etiqueta y tecla de atajo atenuada junto a ella."""

    DEFAULT_CSS = """
    ActionButton { height: 1; min-width: 5; padding: 0 1; margin: 0; }
    """

    def __init__(
        self,
        label: str,
        hint: str = "",
        *,
        id: str,
        variant: Any = "default",
        disabled: bool = False,
        tooltip: str | None = None,
    ) -> None:
        content = Content(label)
        if hint:
            # atenuada con el color del tema; en botones de color (sin fondo neutro) solo cursiva
            quiet = "$tdb-muted" if variant == "default" else "italic"
            content = Content.assemble(label, " ", (hint, quiet))
        super().__init__(content, variant, id=id, disabled=disabled, tooltip=tooltip, compact=True)
        self.hint_key = hint
        self.plain_label = label


class Check(Checkbox):
    """Casilla con marca legible (✓) en lugar de la X de Textual."""

    BUTTON_INNER = "✓"


class Choice(RadioButton):
    """Opción de grupo con marca ● en lugar de la X de Textual."""

    BUTTON_INNER = "●"


def icon_of(widget: Widget, name: str) -> str:
    """Icono según el modo de la app (unicode o ascii); vacío si la app no lo ofrece."""
    pick = getattr(widget.app, "icon", None)
    return pick(name) if callable(pick) else ""


def title_text(widget: Widget, name: str, title: str) -> str:
    glyph = icon_of(widget, name)
    return f"{glyph} {title}" if glyph else title


def tdb_color(widget: Widget, name: str, default: str = "") -> str:
    """Valor de una variable `tdb-*` del tema activo (para estilos de Rich)."""
    pick = getattr(widget.app, "tdb_var", None)
    value = pick(name, default) if callable(pick) else default
    return value.removeprefix("ansi_")  # Rich nombra "blue", no "ansi_blue"


def muted(widget: Widget, extra: str = "") -> str:
    """Estilo de Rich atenuado con el color `tdb-muted` (legible); `dim` si no hay tema."""
    color = tdb_color(widget, "tdb-muted")
    return f"{extra} {color}".strip() if color else f"{extra} dim".strip()


def cell_painter(widget: Widget) -> Callable[..., Text]:
    """Pintor de celdas y opciones con datos ajenos: `Text` literal con los controles a la vista.

    Una cuadrícula interpreta como marcado cualquier `str`: todo lo que reciba pasa por aquí.
    """
    quiet = muted(widget)
    ascii_only = getattr(widget.app, "icon_mode", "unicode") == "ascii"

    def paint_cell(value: Any, style: str = "", limit: int | None = MAX_CELL) -> Text:
        return visible_text(display(value), quiet, ascii_only=ascii_only, style=style, limit=limit)

    return paint_cell


def sql_block(widget: Widget, sql: str, *, limit: int | None = None) -> Text:
    """SQL en una línea con palabras clave resaltadas con el color del tema."""
    one = " ".join(sql.split())
    if limit is not None and len(one) > limit:
        one = one[: limit - 1] + "…"
    text = Text(one)
    color = tdb_color(widget, "tdb-info")
    style = f"bold {color}" if color else "bold"
    for match in _SQL_WORDS.finditer(one):
        text.stylize(style, match.start(), match.end())
    return text

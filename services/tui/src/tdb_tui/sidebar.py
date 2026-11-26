# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Barra lateral ocultable: icono en la cabecera del árbol y tira angosta para volver a mostrarlo.
from __future__ import annotations

from typing import Any

from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.containers import Vertical
from textual.content import Content
from textual.style import Style
from textual.widget import Widget

from tdb_tui.ui import icon_of

HIDE_META = "tdb_hide_tree"


def _toggle_key(widget: Widget) -> str:
    keys = getattr(widget.app, "keymap", {}).get("toggle_sidebar", ())
    return keys[0] if keys else "ctrl+b"


class Sidebar(Vertical):
    """Columna del árbol. El icono de ocultar vive en el borde superior: no ocupa filas."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._label = ""
        self.hovering = False

    def set_title(self, label: str) -> None:
        self._label = label
        self._paint_title()

    def _paint_title(self) -> None:
        tone = "bold reverse $tdb-info" if self.hovering else "$tdb-muted"
        button = Content(f" {icon_of(self, 'side-hide')} ").stylize(tone)
        button = button.stylize(Style.from_meta({HIDE_META: True}))
        self.border_title = Content.assemble(f"{self._label} ", button)

    def _hover(self, on: bool) -> None:
        if on == self.hovering:
            return
        self.hovering = on
        self.tooltip = f"Ocultar árbol ({_toggle_key(self)})" if on else None
        self._paint_title()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        self._hover(HIDE_META in event.style.meta)

    def on_leave(self, _event: events.Leave) -> None:
        if not self.is_mouse_over:
            self._hover(False)

    def on_click(self, event: events.Click) -> None:
        if event.button == 1 and HIDE_META in event.style.meta:
            event.stop()
            self._hover(False)
            self.app.action_toggle_sidebar()  # type: ignore[attr-defined]


class SideRail(Widget):
    """Tira de una columna en el borde izquierdo, visible solo con el árbol oculto."""

    can_focus = True
    DEFAULT_CSS = """
    SideRail { width: 1; height: 1fr; display: none; color: $tdb-muted; background: $surface; }
    SideRail:hover { color: $tdb-info; text-style: bold; }
    SideRail:focus { color: $tdb-info; text-style: bold reverse; }
    """
    BINDINGS = [
        Binding("enter", "show_tree", show=False),
        Binding("space", "show_tree", show=False),
    ]

    def render(self) -> Text:
        line = "|" if getattr(self.app, "icon_mode", "unicode") == "ascii" else "│"
        rows = [icon_of(self, "side-show")] + [line] * max(self.size.height - 1, 0)
        return Text("\n".join(rows))

    def on_show(self) -> None:
        self.tooltip = f"Mostrar árbol ({_toggle_key(self)})"

    def on_click(self, event: events.Click) -> None:
        if event.button == 1:
            event.stop()
            self.action_show_tree()

    def action_show_tree(self) -> None:
        self.app.action_toggle_sidebar()  # type: ignore[attr-defined]

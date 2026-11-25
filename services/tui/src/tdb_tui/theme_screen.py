# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Selector de tema con vista previa en vivo: al moverse se aplica, Esc restaura, Enter confirma.
from __future__ import annotations

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Label, OptionList, Static
from textual.widgets.option_list import Option

from tdb_tui.screens import BaseModal
from tdb_tui.theme import ordered_themes
from tdb_tui.ui import KEY_ENTER, KEY_ESC, ActionButton, title_text


class ThemeModal(BaseModal):
    """`dismiss(nombre)` al confirmar; al cancelar vuelve al tema original y `dismiss(None)`."""

    DEFAULT_CSS = """
    ThemeModal OptionList { height: auto; max-height: 40vh; background: $background;
        border: round $panel; }
    ThemeModal OptionList:focus { border: round $primary; }
    ThemeModal #theme-hint { color: $tdb-muted; margin-top: 1; height: auto; }
    """

    def __init__(self) -> None:
        super().__init__()
        self._original = ""
        self._names: list[str] = []

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title_text(self, "theme", "Cambiar tema"), classes="title", markup=False)
            yield OptionList(id="themes")
            yield Static("Vista previa en vivo al moverte.", id="theme-hint", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Cancelar", KEY_ESC, id="cancel")
                yield ActionButton("Aplicar", KEY_ENTER, id="apply", variant="primary")

    def on_mount(self) -> None:
        themes = self.app.available_themes
        self._original = self.app.theme
        self._names = ordered_themes(themes)
        options = []
        for name in self._names:
            dot = "● " if name == self._original else "  "
            kind = "oscuro" if themes[name].dark else "claro"
            row = Text(f"{dot}{name}")
            row.append(f"  {kind}", style="italic")
            options.append(Option(row, id=name))
        box = self.query_one("#themes", OptionList)
        box.add_options(options)
        box.highlighted = self._names.index(self._original) if self._original in self._names else 0
        box.focus()

    def _preview(self, name: str) -> None:
        if name in self.app.available_themes and name != self.app.theme:
            self.app.theme = name

    @on(OptionList.OptionHighlighted, "#themes")
    def _moved(self, event: OptionList.OptionHighlighted) -> None:
        if event.option.id:
            self._preview(str(event.option.id))

    @on(OptionList.OptionSelected, "#themes")
    def _picked(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(str(event.option.id))

    @on(Button.Pressed, "#apply")
    def _apply(self) -> None:
        box = self.query_one("#themes", OptionList)
        index = box.highlighted
        self.dismiss(self._names[index] if index is not None else None)

    @on(Button.Pressed, "#cancel")
    def _cancel(self) -> None:
        self.action_cancel()

    def action_cancel(self) -> None:
        self._preview(self._original)
        self.dismiss(None)

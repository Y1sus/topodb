# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Centro de notificaciones: hora, severidad, conexión y texto completo; filtros, copiar, limpiar.
from __future__ import annotations

from collections.abc import Callable

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.widgets import Button, Label, OptionList, Static
from textual.widgets.option_list import Option

from tdb_tui import notifications as N
from tdb_tui.screens import BaseModal
from tdb_tui.ui import KEY_ESC, ActionButton, tdb_color, title_text

FILTERS = (
    ("nc-all", "Todo", None, "a"),
    ("nc-info", "Info", "information", "i"),
    ("nc-warn", "Avisos", "warning", "w"),
    ("nc-err", "Errores", "error", "e"),
)
TONE = {"information": "tdb-info", "warning": "tdb-warn", "error": "tdb-bad"}


class NotificationsScreen(BaseModal):
    """Lista el registro (últimas 200) más reciente primero; abrirla marca todo como leído."""

    DEFAULT_CSS = """
    NotificationsScreen > #nc-box { width: 100%; height: 100%; max-height: 100%; }
    NotificationsScreen #nc-filters { height: 1; margin-bottom: 1; }
    NotificationsScreen #nc-filters Button { margin-right: 1; }
    NotificationsScreen #nc-list { height: 1fr; min-height: 3; background: $background; }
    NotificationsScreen #nc-empty { height: 1; color: $tdb-muted; }
    """
    BINDINGS = [
        *BaseModal.BINDINGS,
        *[Binding(key, f"filter('{ident}')", show=False) for ident, _, _, key in FILTERS],
        Binding("c", "copy", show=False),
        Binding("x", "clear", show=False),
    ]

    def __init__(
        self,
        log: list[N.Notice],
        copy: Callable[[str], None],
        on_change: Callable[[], None],
    ) -> None:
        super().__init__()
        self._log = log
        self._copy = copy
        self._on_change = on_change
        self.severity: str | None = None
        self.shown: list[N.Notice] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="nc-box"):
            yield Label(
                title_text(self, "inbox", "Centro de notificaciones"), classes="title", markup=False
            )
            with Horizontal(id="nc-filters"):
                for ident, label, _, key in FILTERS:
                    yield ActionButton(label, key, id=ident)
            yield OptionList(id="nc-list")
            yield Static("Sin notificaciones", id="nc-empty", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Copiar", "c", id="nc-copy", tooltip="Copiar las visibles")
                yield ActionButton("Limpiar", "x", id="nc-clear", variant="error")
                yield ActionButton("Cerrar", KEY_ESC, id="nc-close")

    def on_mount(self) -> None:
        for note in self._log:
            note.read = True
        self._on_change()
        self.query_one("#nc-list", OptionList).focus()
        self.render_list()

    def _prompt(self, note: N.Notice) -> Text:
        tone = tdb_color(self, TONE.get(note.severity, "tdb-info"))
        head = Text(f"{N.clock(note)}  ")
        head.append(N.LABEL.get(note.severity, note.severity), style=f"bold {tone}".strip())
        if note.conn:
            head.append(f"  {note.conn}", style=self._muted())
        return Text("\n").join([head, Text(note.full)])

    def _muted(self) -> str:
        return tdb_color(self, "tdb-muted") or "dim"

    def render_list(self) -> None:
        self.shown = N.select(self._log, self.severity)
        options = self.query_one("#nc-list", OptionList)
        options.clear_options()
        options.add_options([Option(self._prompt(n)) for n in self.shown])
        self.query_one("#nc-empty").display = not self.shown
        for ident, label, sev, key in FILTERS:
            button = self.query_one(f"#{ident}", Button)
            count = len(N.select(self._log, sev))
            button.variant = "primary" if sev == self.severity else "default"
            quiet = "italic" if sev == self.severity else "$tdb-muted"
            button.label = Content.assemble(f"{label} {count}", " ", (key, quiet))
        self.query_one("#nc-copy", Button).disabled = not self.shown
        self.query_one("#nc-clear", Button).disabled = not self._log

    def action_filter(self, ident: str) -> None:
        self.severity = next(sev for i, _, sev, _ in FILTERS if i == ident)
        self.render_list()

    def action_copy(self) -> None:
        if self.shown:
            self._copy("\n".join(N.line(n) for n in self.shown))

    def action_clear(self) -> None:
        if self._log:
            self._log.clear()
            self._on_change()
            self.render_list()

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        event.stop()
        ident = event.button.id or ""
        if ident == "nc-copy":
            self.action_copy()
        elif ident == "nc-clear":
            self.action_clear()
        elif ident == "nc-close":
            self.dismiss(None)
        else:
            self.action_filter(ident)

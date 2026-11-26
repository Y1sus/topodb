# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Barra de contexto sobre el editor: conexión, ambiente con color, base activa, Tx y solo lectura.
from __future__ import annotations

from dataclasses import dataclass

from rich.style import Style
from rich.text import Text
from textual import events
from textual.message import Message
from textual.widgets import Static

from tdb_tui.theme import NEUTRAL

DB_ZONE = "db"
RUN_ZONE = "run"
NO_DB = "(sin base)"


@dataclass(frozen=True)
class BarInfo:
    """Datos que pinta la barra; `database=None` sin sesión o sin base elegida."""

    connection: str = ""
    environment: str = ""
    color: str = NEUTRAL
    text_color: str = ""
    muted: str = "dim"
    database: str | None = None
    connected: bool = False
    read_only: bool = False
    running: bool = False
    run_icon: str = ">"
    stop_icon: str = "x"
    run_color: str = ""
    stop_color: str = ""


class ContextBar(Static):
    """Una línea: Ejecutar o Detener, conexión, ambiente, base ▾ (selector), Tx y read_only."""

    DEFAULT_CSS = """
    ContextBar { height: 1; padding: 0 1; background: $panel; color: $text; }
    """

    class PickDatabase(Message):
        """Clic sobre el selector de base."""

    class RunPressed(Message):
        """Clic en «Ejecutar» o «Detener»; `stop` según lo que decía la barra al pulsar."""

        def __init__(self, stop: bool) -> None:
            super().__init__()
            self.stop = stop

    def __init__(self, **kwargs: object) -> None:
        super().__init__("", markup=False, **kwargs)  # type: ignore[arg-type]
        self.info = BarInfo()
        self.zones: list[tuple[int, int, str]] = []
        self.rendered = Text()

    def show(self, info: BarInfo) -> None:
        self.info = info
        self.rendered, self.zones = render_bar(info)
        self.update(self.rendered)

    @property
    def plain(self) -> str:
        return self.rendered.plain

    def on_click(self, event: events.Click) -> None:
        x = event.x - self.gutter.left
        for start, end, zone in self.zones:
            if not start <= x < end:
                continue
            if zone == DB_ZONE and self.info.connected:
                event.stop()
                self.post_message(self.PickDatabase())
                return
            if zone == RUN_ZONE:
                event.stop()
                self.post_message(self.RunPressed(self.info.running))
                return


def render_bar(info: BarInfo) -> tuple[Text, list[tuple[int, int, str]]]:
    text = Text(no_wrap=True, overflow="ellipsis")
    zones: list[tuple[int, int, str]] = []
    if not info.connection:
        text.append("sin conexión", style=info.muted)
        return text, zones
    # primero: no lo recorta un editor angosto; los dos rótulos miden igual y nada se mueve
    icon, word, color = (
        (info.stop_icon, "Detener ", info.stop_color)
        if info.running
        else (info.run_icon, "Ejecutar", info.run_color)
    )
    label = f" {icon} {word} "
    text.append(label, style=Style.parse(f"bold {color}".strip()))
    zones.append((0, len(text.plain), RUN_ZONE))
    text.append("  ")
    text.append(info.connection, style="bold")
    text.append("  ")
    badge = (
        f"bold {info.text_color} on {info.color}"
        if info.text_color
        else f"bold reverse {info.color}"
    )
    text.append(f" {info.environment} ", style=Style.parse(badge))
    text.append("  ")
    start = len(text.plain)
    if info.connected:
        label = f" {info.database or NO_DB} ▾ "
        text.append(label, style=Style.parse("underline"))
    else:
        label = " desconectada "
        text.append(label, style=f"italic {info.muted}")
    zones.append((start, len(text.plain), DB_ZONE))
    text.append("  ")
    text.append("Tx: Auto", style=info.muted)
    if info.read_only:
        text.append("  ")
        text.append(" read_only ", style=Style.parse(badge))
    return text, zones

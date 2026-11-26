# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Diseño redimensionable: divisores arrastrables, tamaños mínimos y persistencia en layout.toml.
"""Paneles redimensionables.

Las funciones puras (`fit`, `side_width`, `data_width`, `results_height`) calculan tamaños que
respetan los mínimos de cada panel; `Splitter` es el divisor (ratón y teclado); `PaneLayout` aplica
los tamaños a los widgets de la app y los guarda en `layout.toml` (escritura atómica, tolerante a
archivos corruptos).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Tabs

from tdb_tui.files import write_atomic

if TYPE_CHECKING:
    from textual.app import App

LAYOUT_FILE = "layout.toml"
SCHEMA_VERSION = 1
SIDEBAR_DEFAULT = 34
SIDEBAR_MIN = 16
CENTER_MIN = 30
LEFT_MIN = 24
DATA_MIN = 30
EDITOR_MIN = 6
RESULTS_MIN = 7
EDITOR_SHARE = 0.4
BIG_STEP = 8
MAX_CELLS = 1000


def state_dir(
    env: dict[str, str] | os._Environ[str] | None = None, home: Path | None = None
) -> Path:
    """`$XDG_STATE_HOME/tdb` o `~/.local/state/tdb` (nunca toca el home si se inyectan ambos)."""
    env = os.environ if env is None else env
    base = env.get("XDG_STATE_HOME", "").strip()
    root = (
        Path(base) if base and Path(base).is_absolute() else (home or Path.home()) / ".local/state"
    )
    return root / "tdb"


def fit(want: int, total: int, lo_first: int, lo_second: int) -> int:
    """Primer panel dentro de [lo_first, total - lo_second]; con poco espacio, a partes."""
    total = max(total, 2)
    if total < lo_first + lo_second:
        first = round(total * lo_first / (lo_first + lo_second))
        return max(1, min(first, total - 1))
    return max(lo_first, min(want, total - lo_second))


def side_width(want: int, main_w: int) -> int:
    """Ancho de la barra lateral; `main_w` incluye el divisor (1 columna)."""
    return fit(want, main_w - 1, SIDEBAR_MIN, CENTER_MIN)


def data_width(want: int | None, work_w: int) -> int:
    """Ancho del panel de datos; `work_w` incluye el divisor. Sin preferencia, la mitad."""
    total = work_w - 1
    pick = total // 2 if want is None else want
    left = fit(total - pick, total, LEFT_MIN, DATA_MIN)
    return max(total, 2) - left


def results_height(want: int | None, left_h: int) -> int:
    """Alto de resultados (`left_h` incluye el divisor); sin preferencia, 40 % editor."""
    total = left_h - 1
    pick = total - round(total * EDITOR_SHARE) if want is None else want
    editor = fit(total - pick, total, EDITOR_MIN, RESULTS_MIN)
    return max(total, 2) - editor


@dataclass(frozen=True)
class LayoutState:
    """Preferencias del usuario en celdas; `None` = reparto automático."""

    sidebar: int = SIDEBAR_DEFAULT
    results: int | None = None
    data: int | None = None
    sidebar_hidden: bool = False


def _cells(raw: Any, key: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= MAX_CELLS:
        raise ValueError(f"{key}: se esperaba un entero entre 1 y {MAX_CELLS}")
    return raw


def parse_layout(text: str) -> LayoutState:
    """TOML -> estado; ante cualquier defecto lanza `ValueError`."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"TOML inválido: {exc}") from exc
    unknown = set(raw) - {"schema_version", "sidebar", "results", "data", "sidebar_hidden"}
    if unknown:
        raise ValueError(f"clave desconocida: {sorted(unknown)[0]}")
    if raw.get("schema_version", SCHEMA_VERSION) != SCHEMA_VERSION:
        raise ValueError("schema_version no soportada")
    hidden = raw.get("sidebar_hidden", False)
    if not isinstance(hidden, bool):
        raise ValueError("sidebar_hidden: se esperaba true o false")
    return LayoutState(
        sidebar=_cells(raw["sidebar"], "sidebar") if "sidebar" in raw else SIDEBAR_DEFAULT,
        results=_cells(raw["results"], "results") if "results" in raw else None,
        data=_cells(raw["data"], "data") if "data" in raw else None,
        sidebar_hidden=hidden,
    )


def dump_layout(state: LayoutState) -> str:
    lines = [f"schema_version = {SCHEMA_VERSION}", f"sidebar = {int(state.sidebar)}"]
    if state.results is not None:
        lines.append(f"results = {int(state.results)}")
    if state.data is not None:
        lines.append(f"data = {int(state.data)}")
    if state.sidebar_hidden:
        lines.append("sidebar_hidden = true")
    return "\n".join(lines) + "\n"


def load_layout(path: Path) -> tuple[LayoutState, str | None]:
    """(estado, error). Sin archivo: valores de fábrica sin error; corrupto: fábrica y mensaje."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return LayoutState(), None
    except (OSError, UnicodeDecodeError) as exc:
        return LayoutState(), f"{LAYOUT_FILE}: no se pudo leer ({exc})"
    try:
        return parse_layout(text), None
    except ValueError as exc:
        return LayoutState(), f"{LAYOUT_FILE}: {exc}"


def save_layout(path: Path, state: LayoutState) -> str | None:
    try:
        write_atomic(path, dump_layout(state))
    except OSError as exc:
        return f"no se pudo escribir {LAYOUT_FILE}: {exc}"
    return None


KIND_SIDE = "side"
KIND_DATA = "data"
KIND_RESULTS = "results"


class Splitter(Widget):
    """Divisor de una celda: se arrastra con el ratón y se mueve con flechas cuando tiene foco."""

    can_focus = True
    DEFAULT_CSS = """
    Splitter { color: $tdb-muted; background: $surface; }
    Splitter.-col { width: 1; height: 1fr; pointer: ew-resize; }
    Splitter.-row { height: 1; width: 1fr; pointer: ns-resize; }
    Splitter:hover { color: $primary; }
    Splitter:focus { color: $primary; text-style: bold; }
    Splitter.-dragging { color: $tdb-info; text-style: bold; }
    """
    BINDINGS = [
        Binding("left", "nudge(-1, 0)", show=False),
        Binding("right", "nudge(1, 0)", show=False),
        Binding("up", "nudge(0, -1)", show=False),
        Binding("down", "nudge(0, 1)", show=False),
        Binding("shift+left", "nudge(-8, 0)", show=False),
        Binding("shift+right", "nudge(8, 0)", show=False),
        Binding("shift+up", "nudge(0, -8)", show=False),
        Binding("shift+down", "nudge(0, 8)", show=False),
        Binding("home", "reset", show=False),
    ]

    class Moved(Message):
        """El puntero llevó el divisor a (x, y) de pantalla; `final` al soltar el botón."""

        def __init__(self, kind: str, x: int, y: int, final: bool) -> None:
            super().__init__()
            self.kind, self.x, self.y, self.final = kind, x, y, final

    class Nudge(Message):
        def __init__(self, kind: str, dx: int, dy: int) -> None:
            super().__init__()
            self.kind, self.dx, self.dy = kind, dx, dy

    class Reset(Message):
        def __init__(self, kind: str) -> None:
            super().__init__()
            self.kind = kind

    def __init__(self, kind: str, *, vertical: bool, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.kind = kind
        self.vertical = vertical
        self.dragging = False
        self.add_class("-col" if vertical else "-row")

    def _ascii(self) -> bool:
        return getattr(self.app, "icon_mode", "unicode") == "ascii"

    def render(self) -> Text:
        ascii_ = self._ascii()
        if self.vertical:
            rows = max(self.size.height, 1)
            mid = rows // 2
            line, grip = ("|", "#") if ascii_ else ("│", "┃")
            return Text("\n".join(grip if abs(i - mid) <= 1 else line for i in range(rows)))
        cols = max(self.size.width, 1)
        mid = cols // 2
        line, grip = ("-", "=") if ascii_ else ("─", "━")
        return Text("".join(grip if abs(i - mid) <= 3 else line for i in range(cols)))

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button != 1:
            return
        self.dragging = True
        self.add_class("-dragging")
        self.capture_mouse()
        self.focus()
        event.stop()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self.dragging:
            self.post_message(self.Moved(self.kind, event.screen_x, event.screen_y, False))
            event.stop()

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if not self.dragging:
            return
        self.dragging = False
        self.remove_class("-dragging")
        self.release_mouse()
        self.post_message(self.Moved(self.kind, event.screen_x, event.screen_y, True))
        event.stop()

    def action_nudge(self, dx: int, dy: int) -> None:
        if (dx and self.vertical) or (dy and not self.vertical):
            self.post_message(self.Nudge(self.kind, dx, dy))

    def action_reset(self) -> None:
        self.post_message(self.Reset(self.kind))


BAR_OWNERS = ("editors", "res-tabs")


def _is_bar(widget: Any) -> bool:
    """Divisores y barras de pestañas del mosaico: no son contenido donde parar."""
    if isinstance(widget, Splitter):
        return True
    return isinstance(widget, Tabs) and any(node.id in BAR_OWNERS for node in widget.ancestors)


def focus_skipping_bars(screen: Any, forward: bool = True) -> Any:
    """Tab salta de panel en panel, sin paradas en divisores ni barras de pestañas.

    Siguen siendo enfocables con el ratón (el divisor se mueve entonces con las flechas).
    """
    move = screen.focus_next if forward else screen.focus_previous
    focused = move()
    for _ in range(len(screen.focus_chain)):
        if not _is_bar(focused):
            break
        focused = move()
    return focused


class _Resizes:
    """Al cambiar de tamaño un contenedor medido, vuelve a acotar los paneles (sin bucles)."""

    def on_resize(self, event: events.Resize) -> None:
        layout = getattr(self.app, "pane_layout", None)  # type: ignore[attr-defined]
        if layout is not None:
            self.call_after_refresh(layout.apply)  # type: ignore[attr-defined]


class MainRow(_Resizes, Horizontal):
    """Barra lateral | divisor | zona central."""


class WorkRow(_Resizes, Horizontal):
    """Editor y resultados | divisor | panel de datos."""


class LeftColumn(_Resizes, Vertical):
    """Editor | divisor | resultados."""


class PaneLayout:
    """Aplica `LayoutState` a los paneles de la app y lo guarda cuando el usuario lo cambia."""

    def __init__(self, app: App, path: Path) -> None:
        self.app = app
        self.path = path
        self.state, self.load_error = load_layout(path)
        self.last_error: str | None = None
        self.saves = 0
        self.held_data: int | None = None  # ancho del panel de datos mientras el árbol se oculta

    def _get(self, selector: str) -> Widget | None:
        try:
            return self.app.query_one(selector, Widget)
        except NoMatches:
            return None

    def _visible(self, selector: str) -> Widget | None:
        widget = self._get(selector)
        return widget if widget is not None and widget.display and widget.region.width else None

    def apply(self) -> None:
        """Fija anchos y altos acotados al espacio real (tras montar, redimensionar o mostrar)."""
        main, side = self._get("#main"), self._visible("#sidebar")
        if main is not None and side is not None and main.size.width:
            side.styles.width = side_width(self.state.sidebar, main.size.width)
        work, data = self._get("#work"), self._visible("#data-panel")
        if work is not None and data is not None and work.size.width:
            want = self.state.data if self.state.data is not None else self.held_data
            data.styles.width = data_width(want, work.size.width)
        left, results = self._get("#left"), self._get("#results")
        if left is not None and results is not None and left.size.height:
            results.styles.height = results_height(self.state.results, left.size.height)

    def drag_to(self, kind: str, x: int, y: int, final: bool = False) -> None:
        if kind == KIND_SIDE:
            main = self._get("#main")
            if main is None:
                return
            width = side_width(x - main.region.x, main.size.width)
            self.state = replace(self.state, sidebar=width)
        elif kind == KIND_DATA:
            work = self._get("#work")
            if work is None:
                return
            left = x - work.region.x
            self.state = replace(self.state, data=work.size.width - 1 - left)
        elif kind == KIND_RESULTS:
            area = self._get("#left")
            if area is None:
                return
            below = area.region.y + area.size.height - y - 1
            self.state = replace(self.state, results=below)
        else:
            return
        self.apply()
        if final:
            self.save()

    def nudge(self, kind: str, dx: int, dy: int) -> None:
        if kind == KIND_SIDE and (side := self._visible("#sidebar")):
            self.drag_to(kind, side.region.right + dx, 0, True)
        elif kind == KIND_DATA and (data := self._visible("#data-panel")):
            self.drag_to(kind, data.region.x - 1 + dx, 0, True)
        elif kind == KIND_RESULTS and (res := self._get("#results")):
            self.drag_to(kind, 0, res.region.y - 1 + dy, True)

    def set_sidebar_hidden(self, hidden: bool) -> None:
        """Guarda la visibilidad del árbol. Con el reparto automático, el panel de datos conserva
        el ancho que tenía y el espacio libre va al editor y los resultados."""
        data = self._visible("#data-panel")
        self.held_data = data.region.width if hidden and data is not None else None
        self.state = replace(self.state, sidebar_hidden=hidden)
        self.save()

    def reset(self, kind: str | None = None) -> None:
        """Vuelve a los valores de fábrica (todo, o solo el divisor `kind`) y lo guarda."""
        fresh = LayoutState()
        if kind in (None, KIND_DATA):
            self.held_data = None
        if kind == KIND_SIDE:
            self.state = replace(self.state, sidebar=fresh.sidebar)
        elif kind == KIND_DATA:
            self.state = replace(self.state, data=None)
        elif kind == KIND_RESULTS:
            self.state = replace(self.state, results=None)
        else:
            self.state = fresh
        for sel, rule in (("#sidebar", "width"), ("#data-panel", "width"), ("#results", "height")):
            widget = self._get(sel)
            if widget is not None:
                widget.styles.clear_rule(rule)
        self.apply()
        self.save()

    def save(self) -> None:
        self.last_error = save_layout(self.path, self.state)
        self.saves += 1
        if self.last_error:
            self.app.notify(self.last_error, severity="warning", timeout=10)

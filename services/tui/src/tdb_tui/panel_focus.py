# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Mixin de la app: marca el panel con foco, salta entre paneles y oculta o muestra el árbol.
"""Los cuatro paneles son árbol, editor, resultados y datos. El borde está siempre reservado (el
foco solo cambia el color del borde y de la cabecera (`styles.py`), que además lleva la marca `▌`.
"""

from __future__ import annotations

from typing import Any

from textual.css.query import NoMatches
from textual.widget import Widget
from textual.widgets import Button, DataTable, Input, RichLog, TabbedContent

from tdb_tui.data_panel import DataGrid
from tdb_tui.schema_tree import TreeFilter
from tdb_tui.widgets import SqlEditor

PANELS = ("tree", "editor", "results", "data")
SELECTORS = {"tree": "#sidebar", "editor": "#editors", "results": "#results", "data": "#data-panel"}
TITLES = {"tree": "Árbol", "editor": "Editor", "results": "Resultados", "data": "Datos"}
DIRECTIONS = ("left", "down", "up", "right")


def _within(widget: Widget | None, panel: Widget) -> bool:
    return widget is not None and panel in widget.ancestors_with_self


class PanelFocus:
    """Métodos de `TdbApp` para el foco entre paneles y la barra lateral."""

    _last_panel: tuple[str, ...] = ()

    # ------------------------------------------------------------- consulta

    def _panel(self, name: str) -> Widget | None:
        try:
            return self.main_query(SELECTORS[name])  # type: ignore[attr-defined, no-any-return]
        except NoMatches:
            return None

    def _base_focus(self) -> Widget | None:
        stack = self.screen_stack  # type: ignore[attr-defined]
        return stack[0].focused if stack else None

    def focused_panel(self) -> str | None:
        focused = self._base_focus()
        for name in PANELS:
            panel = self._panel(name)
            if panel is not None and _within(focused, panel):
                return name
        return None

    @property
    def sidebar_visible(self) -> bool:
        panel = self._panel("tree")
        return panel is not None and bool(panel.display)

    # ------------------------------------------------------------- cabeceras

    def start_panel_focus(self) -> None:
        self.watch(self.screen, "focused", self._focus_moved)  # type: ignore[attr-defined]
        self.refresh_panels()

    def _focus_moved(self) -> None:
        focused = self._base_focus()
        side = self._panel("tree")
        if side is not None and not side.display and _within(focused, side):
            self.focus_visible_editor()
            return
        name = self.focused_panel()
        if name is not None:
            rest = tuple(n for n in self._last_panel if n != name)
            self._last_panel = (name, *rest)
            completion = self.completion  # type: ignore[attr-defined]
            if name != "editor" and completion is not None:
                completion.close()  # las sugerencias no sobreviven a un salto de panel
        self.refresh_panels()
        self.apply_env_style()  # type: ignore[attr-defined]

    def refresh_panels(self) -> None:
        """Pone en cada cabecera el nombre del panel; el enfocado lleva la marca delante."""
        if not self.screen_stack:  # type: ignore[attr-defined]
            return
        active = self.focused_panel()
        for name in PANELS:
            panel = self._panel(name)
            if panel is None:
                continue
            label = TITLES[name]
            if name == "results":
                label = self._results_title(panel)
            elif name == "data" and name == active:
                label += self._data_area()
            mark = self.icon("focus") if name == active else " "  # type: ignore[attr-defined]
            label = f"{mark} {label}"
            if name == "tree":
                panel.set_title(label)  # type: ignore[attr-defined]
            elif name == "editor":
                for editor in panel.query(SqlEditor):
                    editor.border_title = label
            else:
                panel.border_title = label
        for rail in self.screen_stack[0].query("#side-rail"):  # type: ignore[attr-defined]
            rail.refresh()  # el modo de iconos puede haber cambiado

    @staticmethod
    def _results_title(panel: Widget) -> str:
        try:
            active = panel.query_one("#res-tabs", TabbedContent).active
        except NoMatches:
            return TITLES["results"]
        return "Mensajes" if active == "msg-pane" else TITLES["results"]

    def _data_area(self) -> str:
        focused = self._base_focus()
        if isinstance(focused, DataGrid):
            return " · cuadrícula"
        if isinstance(focused, Input):
            return " · celda" if focused.id == "d-cell" else " · filtros"
        if isinstance(focused, Button):
            return " · botones"
        return ""

    # ------------------------------------------------------------- saltos

    def action_focus_left(self) -> None:
        self.focus_toward("left")

    def action_focus_down(self) -> None:
        self.focus_toward("down")

    def action_focus_up(self) -> None:
        self.focus_toward("up")

    def action_focus_right(self) -> None:
        self.focus_toward("right")

    def focus_toward(self, direction: str) -> None:
        """Salta al panel visible más cercano en esa dirección (por geometría); en empate, el
        último usado. Dentro del panel de datos, arriba y abajo van a los filtros y la
        cuadrícula."""
        here = self.focused_panel()
        if here is None:
            self.focus_panel("editor")
            return
        if here == "data" and direction in ("up", "down"):
            self.main_query("#d-where" if direction == "up" else "#d-table").focus()  # type: ignore[attr-defined]
            return
        source = self._panel(here)
        if source is None:
            return
        a = source.region
        found: list[tuple[int, int, int, str]] = []
        for order, name in enumerate(PANELS):
            panel = self._panel(name)
            if name == here or panel is None or not panel.display or not panel.region.area:
                continue
            b = panel.region
            gap, shares = {
                "left": (a.x - b.right, a.y < b.bottom and b.y < a.bottom),
                "right": (b.x - a.right, a.y < b.bottom and b.y < a.bottom),
                "up": (a.y - b.bottom, a.x < b.right and b.x < a.right),
                "down": (b.y - a.bottom, a.x < b.right and b.x < a.right),
            }[direction]
            if gap < 0 or not shares:
                continue
            recent = self._last_panel.index(name) if name in self._last_panel else len(PANELS)
            found.append((gap, recent, order, name))
        if found:
            self.focus_panel(min(found)[3])

    def focus_panel(self, name: str) -> None:
        if name == "tree":
            self.ctree.focus()  # type: ignore[attr-defined]
        elif name == "editor":
            self.focus_visible_editor()
        elif name == "results":
            results = self.results  # type: ignore[attr-defined]
            if results.query_one("#res-tabs", TabbedContent).active == "msg-pane":
                results.query_one("#msglog", RichLog).focus()
            else:
                results.query_one("#res-table", DataTable).focus()
        else:
            self.data_panel.grid.focus()  # type: ignore[attr-defined]

    def focus_visible_editor(self) -> None:
        editor = self.active_editor()  # type: ignore[attr-defined]
        if editor is not None:
            editor.focus()

    def focus_home(self) -> None:
        """Foco de arranque: el árbol si está a la vista; si no, el editor."""
        if self.sidebar_visible:
            self.ctree.focus()  # type: ignore[attr-defined]
        else:
            self.focus_visible_editor()

    # ---------------------------------------------------------- barra lateral

    def show_sidebar(self, visible: bool) -> None:
        """Aplica la visibilidad del árbol (sin guardar ni mover el foco)."""
        query: Any = self.main_query  # type: ignore[attr-defined]
        query("#sidebar").display = visible
        query("#split-side").display = visible
        query("#side-rail").display = not visible

    def check_focus_action(self, action: str) -> bool:
        """Con un modal arriba no hay paneles; `alt+l` en el buscador sigue cargando la base."""
        if len(self.screen_stack) > 1:  # type: ignore[attr-defined]
            return False
        keys = self.keymap.get(action, ())  # type: ignore[attr-defined]
        return not (isinstance(self._base_focus(), TreeFilter) and "alt+l" in keys)

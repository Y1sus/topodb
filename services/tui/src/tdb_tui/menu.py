# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Menús de la tui: modelo puro, colocación en pantalla y pantalla modal con clic y teclado.
"""Menús de la tui.

`MenuItem` y los constructores (`editor_items`, `results_items`, `tree_items`) son datos puros.
`place_menu`/`place_submenu` calculan la posición sin salirse de la pantalla. `ContextMenu` es la
pantalla modal: elige con clic (botón abajo y arriba sobre la misma fila), flechas, Enter, Esc y
letra aceleradora subrayada; un nivel de submenú se abre al pasar el ratón, con Enter o con la
flecha derecha.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from rich.text import Text
from tdb_contracts import Engine
from textual import events
from textual.binding import Binding
from textual.geometry import Offset
from textual.screen import ModalScreen
from textual.widget import Widget

from tdb_tui.ui import muted

SEPARATOR_KEY = "-"
BORDER = 2
MAX_WIDTH = 60


@dataclass(frozen=True)
class MenuItem:
    key: str
    label: str
    hint: str = ""
    enabled: bool = True
    children: tuple[MenuItem, ...] = ()
    tooltip: str = ""

    @property
    def separator(self) -> bool:
        return self.key == SEPARATOR_KEY

    @property
    def selectable(self) -> bool:
        return self.enabled and not self.separator


SEP = MenuItem(SEPARATOR_KEY, "")


def flatten(items: Sequence[MenuItem]) -> list[MenuItem]:
    """Todos los ítems accionables (hojas y submenús) sin separadores, en orden de aparición."""
    out: list[MenuItem] = []
    for item in items:
        if item.separator:
            continue
        out.append(item)
        out.extend(flatten(item.children))
    return out


def leaves(items: Sequence[MenuItem]) -> list[MenuItem]:
    """Ítems que al elegirse devuelven su clave (no los que solo abren un submenú)."""
    return [i for i in flatten(items) if not i.children]


def accelerators(items: Sequence[MenuItem]) -> list[int | None]:
    """Posición de la letra aceleradora de cada ítem (única por menú, sin distinguir mayúsculas)."""
    taken: set[str] = set()
    out: list[int | None] = []
    for item in items:
        pos = None
        if item.selectable:
            for i, ch in enumerate(item.label):
                if ch.isalnum() and ch.lower() not in taken:
                    pos = i
                    taken.add(ch.lower())
                    break
        out.append(pos)
    return out


def menu_size(items: Sequence[MenuItem], screen_w: int, screen_h: int) -> tuple[int, int]:
    """Ancho y alto totales (con borde) del panel, acotados a la pantalla."""
    inner = max((len(i.label) for i in items), default=0)
    hint = max((len(i.hint) for i in items), default=0)
    width = 1 + inner + (2 + hint if hint else 0) + 2
    width = min(max(width, 12), MAX_WIDTH, max(screen_w - BORDER, 1)) + BORDER
    height = min(len(items), max(screen_h - BORDER, 1)) + BORDER
    return min(width, screen_w), min(height, screen_h)


def place_menu(px: int, py: int, w: int, h: int, sw: int, sh: int) -> tuple[int, int]:
    """Esquina del menú junto al puntero; si no cabe a la derecha o abajo, se voltea."""
    x = px + 1
    if x + w > sw:
        x = px - w
    y = py + 1
    if y + h > sh:
        y = py - h
    return max(0, min(x, sw - w)), max(0, min(y, sh - h))


def place_submenu(
    parent_x: int, parent_w: int, row_y: int, w: int, h: int, sw: int, sh: int
) -> tuple[int, int]:
    """Submenú al borde derecho del padre, alineado con su fila; si no cabe, a la izquierda."""
    x = parent_x + parent_w - 1
    if x + w > sw:
        x = parent_x - w + 1
    y = row_y - 1
    return max(0, min(x, sw - w)), max(0, min(y, sh - h))


def _hint(keymap: Mapping[str, tuple[str, ...]], action: str) -> str:
    keys = keymap.get(action, ())
    return keys[0] if keys else ""


def editor_items(
    keymap: Mapping[str, tuple[str, ...]], engine: Engine | None = None
) -> list[MenuItem]:
    h = lambda a: _hint(keymap, a)  # noqa: E731
    return [
        MenuItem("cut", "Cortar", "ctrl+x"),
        MenuItem("copy", "Copiar", "ctrl+c"),
        MenuItem("paste", "Pegar", "ctrl+v"),
        MenuItem("select_all", "Seleccionar todo", "ctrl+a"),
        SEP,
        MenuItem("execute", "Ejecutar", h("execute")),
        MenuItem("execute_all", "Ejecutar todo", h("execute_all")),
        SEP,
        MenuItem("explain", "Explain", h("explain")),
        MenuItem("explain_analyze", "Explain Analyze", h("explain_analyze")),
        SEP,
        MenuItem("history", "Historial", h("history")),
        MenuItem("export", "Exportar", children=_export_children(keymap)),
        SEP,
        MenuItem("toggle_comment", "Comentar o descomentar", h("toggle_comment")),
    ]


def _export_children(keymap: Mapping[str, tuple[str, ...]]) -> tuple[MenuItem, ...]:
    return (
        MenuItem("export_csv", "Exportar CSV", _hint(keymap, "export_csv")),
        MenuItem("export_json", "Exportar JSON", _hint(keymap, "export_json")),
        MenuItem("export_all", "Exportar todo el resultado…", _hint(keymap, "export_all")),
    )


def _copy_items(
    keymap: Mapping[str, tuple[str, ...]], label: str, has_rows: bool, numeric: bool = False
) -> list[MenuItem]:
    """Copiar con el formato por defecto, con otro (sin cambiarlo) o elegir el predeterminado."""
    formats = (
        ("csv", "CSV"),
        ("tsv", "TSV"),
        ("json", "JSON"),
        ("ndjson", "NDJSON"),
        ("markdown", "Markdown"),
        ("insert", "INSERT"),
    )
    return [
        MenuItem("copy_selection", f"Copiar ({label})", _hint(keymap, "copy_selection"), has_rows),
        MenuItem(
            "copy_as",
            "Copiar como",
            enabled=has_rows,
            children=tuple(MenuItem(f"copy_{name}", text) for name, text in formats),
        ),
        MenuItem("copy_sum", "Copiar suma", enabled=numeric),
        MenuItem("copy_format", "Cambiar formato de copia…"),
    ]


def results_items(
    keymap: Mapping[str, tuple[str, ...]],
    *,
    has_rows: bool = True,
    has_more: bool = True,
    copy_label: str = "CSV",
    numeric: bool = False,
) -> list[MenuItem]:
    return [
        MenuItem("copy_cell", "Copiar celda", _hint(keymap, "copy_cell"), has_rows),
        MenuItem("copy_row", "Copiar fila", _hint(keymap, "copy_row"), has_rows),
        MenuItem("copy_column", "Copiar columna", enabled=has_rows),
        *_copy_items(keymap, copy_label, has_rows, numeric),
        SEP,
        MenuItem(
            "sort",
            "Ordenar",
            enabled=has_rows,
            children=(
                MenuItem("sort_asc", "Ascendente", _hint(keymap, "sort_column")),
                MenuItem("sort_desc", "Descendente"),
            ),
        ),
        MenuItem("next_page", "Siguiente página", _hint(keymap, "next_page"), has_more),
        SEP,
        MenuItem("export", "Exportar", children=_export_children(keymap)),
    ]


NO_QUOTE_API = "pendiente de API de citado"


def tree_items(
    kind: str,
    *,
    connected: bool = False,
    engine: Engine | None = None,
    mongo_label: str = "find({}).limit(100) en nuevo editor",
    sql_label: str = "SELECT * ... LIMIT 100 en nuevo editor",
    can_truncate: bool = True,
    can_drop: bool = True,
    active: bool = False,
) -> list[MenuItem]:
    """`active` solo importa en PostgreSQL: la base activa se expande; las demás se activan."""
    copy = MenuItem("copy_name", "Copiar nombre")
    mongo = engine is Engine.MONGODB
    if kind == "conn":
        return [
            MenuItem("open", "Conectar", enabled=not connected),
            MenuItem("disconnect", "Desconectar", enabled=connected),
            MenuItem("reconnect", "Reconectar", enabled=connected),
            SEP,
            MenuItem("new_console", "Nueva consola", enabled=connected),
            MenuItem("refresh", "Recargar", enabled=connected),
            SEP,
            MenuItem("conn_edit", "Editar conexión…"),
            MenuItem("conn_dup", "Duplicar…"),
            MenuItem("conn_delete", "Eliminar…"),
            MenuItem("conn_new", "Nueva conexión…"),
            SEP,
            MenuItem("forget", "Olvidar contraseña guardada"),
            copy,
        ]
    if kind == "blank":
        return [
            MenuItem("conn_new", "Nueva conexión…"),
            MenuItem("conn_manager", "Gestor de conexiones…"),
            MenuItem("conn_envs", "Ambientes y políticas…"),
            MenuItem("conn_import", "Importar de DataGrip…"),
        ]
    if kind == "folder":
        return [
            MenuItem("open", "Abrir / expandir"),
            MenuItem("conn_new", "Nueva conexión aquí…"),
            MenuItem("folder_rename", "Renombrar carpeta…"),
            copy,
        ]
    if kind == "db":
        pg = engine is Engine.POSTGRESQL
        return [
            MenuItem("open", "Abrir / expandir", enabled=active or not pg),
            MenuItem("use_db", "Hacer activa", enabled=not (pg and active)),
            MenuItem("new_console", "Nueva consola"),
            MenuItem("refresh", "Recargar", enabled=active or not pg),
            copy,
        ]
    if kind == "schema":
        return [
            MenuItem("open", "Abrir / expandir"),
            MenuItem("new_console", "Nueva consola"),
            MenuItem("refresh", "Recargar"),
            copy,
        ]
    if kind in ("table", "view"):
        view = kind == "view"
        items = [
            MenuItem("open_data", "Abrir datos", "enter"),
            MenuItem("select100", mongo_label if mongo else sql_label),
            MenuItem("count_rows", "Contar filas"),
            MenuItem("view_ddl", "Ver DDL", enabled=not mongo),
            SEP,
            MenuItem(
                "copy_as",
                "Copiar",
                children=(
                    MenuItem("copy_name", "Nombre"),
                    MenuItem("copy_qname", "Nombre calificado"),
                    MenuItem("copy_select", "SELECT" if not mongo else "find"),
                ),
            ),
            MenuItem("export_data", "Exportar datos…"),
            SEP,
            MenuItem("refresh", "Recargar"),
            MenuItem("properties", "Propiedades"),
            SEP,
            MenuItem("danger_head", "Peligroso", enabled=False),
        ]
        if not view:
            items.append(
                MenuItem(
                    "truncate",
                    "Vaciar (TRUNCATE)",
                    enabled=can_truncate,
                    tooltip="" if can_truncate else NO_QUOTE_API,
                )
            )
        drop = "Eliminar (DROP VIEW)" if view else "Eliminar (DROP TABLE)"
        items.append(
            MenuItem(
                "drop",
                drop,
                enabled=can_drop,
                tooltip="" if can_drop else NO_QUOTE_API,
            )
        )
        return items
    if kind == "group":
        return [MenuItem("refresh", "Recargar")]
    return [copy]


def hide_tree_items(keymap: Mapping[str, tuple[str, ...]], glyph: str) -> list[MenuItem]:
    """Cola de todo menú del árbol: ocultarlo."""
    return [SEP, MenuItem("hide_tree", f"{glyph} Ocultar árbol", _hint(keymap, "toggle_sidebar"))]


def data_items(
    keymap: Mapping[str, tuple[str, ...]],
    *,
    has_rows: bool,
    has_prev: bool,
    has_next: bool,
    editable: bool = False,
    cell_pending: bool = False,
    copy_label: str = "CSV",
    numeric: bool = False,
    selected: bool = False,
    filterable: bool = False,
) -> list[MenuItem]:
    """Menú de las celdas del panel de datos; las entradas de edición solo si hay clave."""
    edit: list[MenuItem] = []
    if editable:
        edit = [
            MenuItem("edit_cell", "Editar", "F2", has_rows),
            MenuItem(
                "set_null",
                "Poner NULL en la selección" if selected else "Poner NULL",
                _hint(keymap, "set_null"),
                has_rows,
            ),
            MenuItem("revert_cell", "Deshacer cambio de la celda", enabled=cell_pending),
            MenuItem(
                "delete_row",
                "Borrar filas seleccionadas" if selected else "Borrar fila",
                enabled=has_rows,
            ),
            MenuItem("dup_row", "Duplicar fila como nueva", enabled=has_rows),
            SEP,
        ]
    return [
        *edit,
        MenuItem("copy_cell", "Copiar celda", _hint(keymap, "copy_cell"), has_rows),
        MenuItem("copy_row", "Copiar fila", _hint(keymap, "copy_row"), has_rows),
        MenuItem("copy_column", "Copiar columna", enabled=has_rows),
        *_copy_items(keymap, copy_label, has_rows, numeric),
        MenuItem("filter_selection", "Filtrar por selección", enabled=filterable),
        SEP,
        MenuItem("reload", "Recargar", _hint(keymap, "data_reload")),
        MenuItem("prev", "Página anterior", _hint(keymap, "data_prev_page"), has_prev),
        MenuItem("next", "Página siguiente", _hint(keymap, "data_next_page"), has_next),
        SEP,
        MenuItem("export", "Exportar…"),
        MenuItem("close_tab", "Cerrar pestaña", _hint(keymap, "close_tab")),
    ]


class MenuPanel(Widget):
    """Una columna de ítems con borde; resalta, desplaza y avisa clics y pasos del ratón."""

    can_focus = False
    DEFAULT_CSS = """
    MenuPanel { position: absolute; border: round $primary; background: $surface; padding: 0; }
    """

    def __init__(
        self,
        items: Sequence[MenuItem],
        *,
        accel: bool = True,
        on_hover: Callable[[MenuPanel, int], None] | None = None,
        on_pick: Callable[[MenuPanel, int], None] | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.items = list(items)
        self.accels = accelerators(items) if accel else [None] * len(items)
        self.highlighted: int | None = None
        self.top = 0
        self.view_h = len(self.items)
        self._down: int | None = None
        self.frame = (0, 0, 0, 0)
        self._on_hover = on_hover
        self._on_pick = on_pick

    def set_view(self, view_h: int) -> None:
        self.view_h = max(1, view_h)
        self._scroll_to_highlight()

    def _scroll_to_highlight(self) -> None:
        if self.highlighted is None:
            return
        if self.highlighted < self.top:
            self.top = self.highlighted
        elif self.highlighted >= self.top + self.view_h:
            self.top = self.highlighted - self.view_h + 1
        self.top = max(0, min(self.top, max(0, len(self.items) - self.view_h)))

    def highlight(self, index: int | None) -> None:
        self.highlighted = index
        self._scroll_to_highlight()
        self.refresh()

    def step(self, delta: int) -> None:
        """Mueve el resalte al siguiente ítem seleccionable (cíclico), saltando separadores."""
        n = len(self.items)
        if not any(i.selectable for i in self.items):
            return
        pos = self.highlighted if self.highlighted is not None else (-1 if delta > 0 else n)
        for _ in range(n):
            pos = (pos + delta) % n
            if self.items[pos].selectable:
                self.highlight(pos)
                return

    def edge(self, last: bool) -> None:
        order = range(len(self.items) - 1, -1, -1) if last else range(len(self.items))
        for pos in order:
            if self.items[pos].selectable:
                self.highlight(pos)
                return

    def jump(self, char: str) -> bool:
        """Salta al siguiente ítem cuyo texto empieza con `char` (para listas largas)."""
        n = len(self.items)
        start = (self.highlighted if self.highlighted is not None else -1) + 1
        for k in range(n):
            pos = (start + k) % n
            item = self.items[pos]
            if item.selectable and item.label.lstrip("● ").lower().startswith(char.lower()):
                self.highlight(pos)
                return True
        return False

    def accel_index(self, char: str) -> int | None:
        for pos, at in enumerate(self.accels):
            if at is not None and self.items[pos].label[at].lower() == char.lower():
                return pos
        return None

    def row_of(self, index: int) -> int:
        """Fila de pantalla (y absoluta) del ítem `index`."""
        return self.region.y + 1 + index - self.top

    def render(self) -> Text:
        inner = max(self.size.width, 1)
        quiet = muted(self)
        lines: list[Text] = []
        for pos in range(self.top, min(len(self.items), self.top + self.view_h)):
            item = self.items[pos]
            if item.separator:
                lines.append(Text("─" * inner, style=quiet))
                continue
            row = Text(" ")
            label = Text(item.label)
            at = self.accels[pos]
            if at is not None:
                label.stylize("underline", at, at + 1)
            row.append_text(label)
            tail = (item.hint + " " if item.hint else "") + ("▸" if item.children else " ")
            row.truncate(max(inner - len(tail), 0), overflow="ellipsis", pad=True)
            row.append(tail, style=quiet)
            if not item.enabled:
                row.stylize("dim")
            if pos == self.highlighted:
                row.stylize("reverse bold")
            lines.append(row)
        return Text("\n").join(lines)

    def _index_at(self, event: events.MouseEvent) -> int | None:
        off = event.get_content_offset(self)
        if off is None:
            return None
        pos = self.top + off.y
        return pos if 0 <= pos < len(self.items) else None

    def on_mouse_move(self, event: events.MouseMove) -> None:
        pos = self._index_at(event)
        self.tooltip = self.items[pos].tooltip or None if pos is not None else None
        if pos is not None and self.items[pos].selectable and pos != self.highlighted:
            self.highlight(pos)
            if self._on_hover:
                self._on_hover(self, pos)
        event.stop()

    def on_mouse_down(self, event: events.MouseDown) -> None:
        pos = self._index_at(event)
        self._down = pos
        if pos is not None and self.items[pos].selectable:
            self.highlight(pos)
            if self._on_hover:
                self._on_hover(self, pos)
        event.stop()

    def on_mouse_up(self, event: events.MouseUp) -> None:
        pos = self._index_at(event)
        down, self._down = self._down, None
        event.stop()
        if pos is not None and pos == down and self.items[pos].selectable and self._on_pick:
            self._on_pick(self, pos)

    def on_mouse_scroll_down(self, event: events.MouseScrollDown) -> None:
        self._wheel(1)
        event.stop()

    def on_mouse_scroll_up(self, event: events.MouseScrollUp) -> None:
        self._wheel(-1)
        event.stop()

    def _wheel(self, delta: int) -> None:
        self.top = max(0, min(self.top + delta, max(0, len(self.items) - self.view_h)))
        self.refresh()


class ContextMenu(ModalScreen[str | None]):
    """Menú modal: devuelve la clave elegida o `None`. Se cierra con Esc o clic fuera."""

    DEFAULT_CSS = """
    ContextMenu { align: left top; background: transparent; }
    """
    BINDINGS = [
        Binding("escape", "back", "Cerrar"),
        Binding("up", "move(-1)", show=False),
        Binding("down", "move(1)", show=False),
        Binding("home", "edge(0)", show=False),
        Binding("end", "edge(1)", show=False),
        Binding("enter", "activate", show=False),
        Binding("right", "forward", show=False),
        Binding("left", "back_one", show=False),
    ]

    def __init__(
        self,
        items: Sequence[MenuItem],
        x: int,
        y: int,
        *,
        dropdown: bool = False,
        current: str | None = None,
    ) -> None:
        super().__init__()
        self.items = list(items)
        self.origin = (x, y)
        self.dropdown = dropdown
        self.current = current
        self.root = MenuPanel(
            self.items, accel=not dropdown, on_hover=self._hover, on_pick=self._pick
        )
        self.sub: MenuPanel | None = None
        self.sub_parent: int | None = None
        self.in_sub = False
        self.finished = False

    def compose(self):
        yield self.root

    def on_mount(self) -> None:
        sw, sh = self.app.size
        panel = self.root
        w, h = menu_size(self.items, sw, sh)
        x, y = place_menu(*self.origin, w, h, sw, sh)
        if self.dropdown:
            x, y = max(0, min(self.origin[0], sw - w)), max(0, min(self.origin[1], sh - h))
        self._frame(panel, x, y, w, h)
        start = next(
            (n for n, i in enumerate(self.items) if i.key == self.current and i.selectable), None
        )
        if start is None:
            panel.edge(False)
        else:
            panel.highlight(start)

    @staticmethod
    def _frame(panel: MenuPanel, x: int, y: int, w: int, h: int) -> None:
        panel.frame = (x, y, w, h)
        panel.styles.offset = Offset(x, y)
        panel.styles.width = w
        panel.styles.height = h
        panel.set_view(h - BORDER)

    @property
    def active(self) -> MenuPanel:
        return self.sub if self.in_sub and self.sub is not None else self.root

    # ------------------------------------------------------------- submenú

    def _open_sub(self, index: int) -> None:
        item = self.root.items[index]
        if self.sub is not None and self.sub_parent == index:
            return
        self._close_sub()
        if not item.children:
            return
        sw, sh = self.app.size
        w, h = menu_size(item.children, sw, sh)
        px, py, rw, _ = self.root.frame
        x, y = place_submenu(px, rw, py + 1 + index - self.root.top, w, h, sw, sh)
        panel = MenuPanel(item.children, on_hover=self._hover, on_pick=self._pick)
        self._frame(panel, x, y, w, h)
        self.sub, self.sub_parent = panel, index
        self.mount(panel)

    def _close_sub(self) -> None:
        if self.sub is not None:
            self.sub.remove()
        self.sub = None
        self.sub_parent = None
        self.in_sub = False

    def _hover(self, panel: MenuPanel, index: int) -> None:
        if panel is self.root:
            self.in_sub = False
            if panel.items[index].children:
                self._open_sub(index)
            else:
                self._close_sub()
        else:
            self.in_sub = True

    def _pick(self, panel: MenuPanel, index: int) -> None:
        item = panel.items[index]
        if item.children:
            self._open_sub(index)
            self._enter_sub()
            return
        self._finish(item.key)

    def _enter_sub(self) -> None:
        if self.sub is not None:
            self.in_sub = True
            self.sub.edge(False)

    def _finish(self, key: str | None) -> None:
        if self.finished:
            return
        self.finished = True
        self.dismiss(key)

    # ------------------------------------------------------------- teclado

    def action_move(self, delta: int) -> None:
        self.active.step(delta)
        self._follow_root()

    def action_edge(self, last: int) -> None:
        self.active.edge(bool(last))
        self._follow_root()

    def _follow_root(self) -> None:
        if self.in_sub or self.root is None:
            return
        if self.sub is not None and self.sub_parent != self.root.highlighted:
            self._close_sub()

    def action_activate(self) -> None:
        panel = self.active
        if panel.highlighted is not None and panel.items[panel.highlighted].selectable:
            self._pick(panel, panel.highlighted)

    def action_forward(self) -> None:
        if self.in_sub or self.root is None or self.root.highlighted is None:
            return
        if self.root.items[self.root.highlighted].children:
            self._open_sub(self.root.highlighted)
            self._enter_sub()

    def action_back_one(self) -> None:
        if self.in_sub:
            self.in_sub = False

    def action_back(self) -> None:
        if self.sub is not None:
            self._close_sub()
            return
        self._finish(None)

    def on_key(self, event: events.Key) -> None:
        char = event.character
        if not char or not event.is_printable or char == " ":
            return
        panel = self.active
        if self.dropdown:
            if panel.jump(char):
                event.stop()
            return
        pos = panel.accel_index(char)
        if pos is not None:
            event.stop()
            panel.highlight(pos)
            self._pick(panel, pos)

    # --------------------------------------------------------------- ratón

    def on_mouse_down(self, event: events.MouseDown) -> None:
        """Un botón abajo fuera de los paneles cierra el menú."""
        widget, _ = self.get_widget_at(event.screen_x, event.screen_y)
        if not isinstance(widget, MenuPanel):
            self._finish(None)

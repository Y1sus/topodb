# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Árbol de esquema: conexiones, bases, grupos de tablas y vistas, columnas, claves e índices.
"""Árbol estilo DataGrip con carga perezosa (la hace la app con `LoadQueue`).

conexión -> bases -> `tables (N)` / `views (N)` -> tabla -> `columns`, `keys`, `indexes`.
PostgreSQL añade el nivel de esquema (la base activa va marcada con ●; las demás no se expanden):
conexión -> bases -> esquemas -> `tables (N)` / `views (N)` -> tabla.
MongoDB: bases -> colecciones -> `campos` e `índices`. El filtro incremental reconstruye solo los
hijos de los grupos de tablas (los nodos de conexión y base no cambian).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rich.text import Text
from tdb_config import FolderNode
from tdb_contracts import Connection, Environment, Policy, TableSchema
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.message import Message
from textual.widgets import Button, Input, Static, Tree
from textual.widgets._tree import TreeNode

from tdb_tui.model import env_color
from tdb_tui.tree_search import MODE_LABEL, effective_mode, next_mode, positions, spans_of
from tdb_tui.ui import ActionButton, icon_of, muted, tdb_color
from tdb_tui.vim_nav import NavKeys, token_of, vim_active

TABLE_KINDS = ("table", "view")
GROUPS = ("tables", "views", "collections")
CONTAINERS = ("folder", "conn", "db", "schema", "group")
HIT_STYLE = "bold reverse"
LOADING = "cargando…"
SCHEMA_CAP = 15


@dataclass
class NodeData:
    kind: str
    name: str = ""
    conn_id: str = ""
    database: str | None = None
    loaded: bool = False
    loading: bool = False
    group: str = ""
    table: str = ""
    items: list[str] = field(default_factory=list)
    label: Any = None
    open: set[str] = field(default_factory=set)


def node_path(node: TreeNode[NodeData]) -> tuple[str, ...]:
    """Camino estable del nodo (`kind:nombre`, la conexión por su id) desde la raíz."""
    parts: list[str] = []
    cur: TreeNode[NodeData] | None = node
    while cur is not None and cur.data is not None:
        data = cur.data
        parts.append(f"{data.kind}:{data.conn_id if data.kind == 'conn' else data.name}")
        cur = cur.parent
    return tuple(reversed(parts))


def group_title(name: str, shown: int, total: int) -> str:
    """`tables (12)` o `tables (3/12)` cuando el filtro oculta algunas."""
    return f"{name} ({shown})" if shown == total else f"{name} ({shown}/{total})"


class TreeFilter(Input):
    """Buscador del árbol: flechas recorren coincidencias, Enter abre, Esc limpia y restaura."""

    DEFAULT_CSS = """
    TreeFilter { height: 1; border: none; padding: 0 1; background: $panel; display: none; }
    TreeFilter:focus { border: none; background: $panel; }
    """
    BINDINGS = [
        Binding("escape", "clear_filter", "Limpiar filtro", show=False),
        Binding("down", "step(1)", show=False),
        Binding("up", "step(-1)", show=False),
        Binding("alt+m", "cycle_mode", "Modo", show=False),
        Binding("alt+l", "load_active", "Cargar base activa", show=False),
    ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("select_on_focus", False)  # la tecla que abre la búsqueda no se pisa
        super().__init__(*args, **kwargs)

    def action_clear_filter(self) -> None:
        self.app.query_one(ConnectionTree).close_search()

    def action_step(self, delta: int) -> None:
        self.app.query_one(ConnectionTree).step_match(delta)

    def action_cycle_mode(self) -> None:
        self.app.query_one(ConnectionTree).cycle_mode()

    def action_load_active(self) -> None:
        self.app.post_message(ConnectionTree.LoadActive())


class TreeSearchBar(Horizontal):
    """Una línea bajo el buscador: contador «N de M», modo (clic lo cambia) y cargar base activa."""

    DEFAULT_CSS = """
    TreeSearchBar { height: 1; display: none; background: $surface; }
    TreeSearchBar #tree-search-info { width: 1fr; padding: 0 1; color: $tdb-muted; }
    TreeSearchBar #tree-search-info.-empty { color: $tdb-warn; text-style: bold; }
    TreeSearchBar ActionButton { margin: 0 0 0 1; }
    """

    def compose(self) -> ComposeResult:
        yield Static("", id="tree-search-info", markup=False)
        yield ActionButton("auto", id="ts-mode", tooltip="Modo de búsqueda (alt+m)")
        yield ActionButton(
            "Cargar", id="ts-load", tooltip="Cargar tablas de la base activa (alt+l)"
        )

    def show(self, msg: Any, mode: str, can_load: bool) -> None:
        info = self.query_one("#tree-search-info", Static)
        if not msg.text:
            info.update(f"{msg.total} tablas cargadas")
        elif msg.matches:
            info.update(f"{msg.matches} de {msg.total}")
        else:
            info.update("Sin coincidencias")
        info.tooltip = Text(
            f"Sin coincidencias para «{msg.text}» en {msg.total} tablas cargadas"
            if msg.text and not msg.matches
            else "Solo busca en lo ya cargado; alt+l carga la base activa"
        )
        info.set_class(bool(msg.text) and not msg.matches, "-empty")
        self.query_one("#ts-mode", Button).label = MODE_LABEL[mode]
        self.query_one("#ts-load", Button).disabled = not can_load

    @on(Button.Pressed, "#ts-mode")
    def _mode(self, event: Button.Pressed) -> None:
        event.stop()
        self.app.query_one(ConnectionTree).cycle_mode()

    @on(Button.Pressed, "#ts-load")
    def _load(self, event: Button.Pressed) -> None:
        event.stop()
        self.app.post_message(ConnectionTree.LoadActive())


class ConnectionTree(Tree[NodeData]):
    """Conexiones -> bases -> grupos -> tablas -> columnas, claves, índices; carga al expandir."""

    BINDINGS = [
        Binding("slash", "filter", "Filtrar", show=False),
        Binding("ctrl+f", "filter", "Filtrar", show=False),
        Binding("escape", "close_search", "Limpiar filtro", show=False),
        Binding("right", "expand_node", show=False),
        Binding("left", "collapse_node", show=False),
    ]

    class OpenTable(Message):
        """Enter o doble clic sobre una tabla o vista."""

        def __init__(self, node: TreeNode[NodeData]) -> None:
            super().__init__()
            self.node = node

    class FilterChanged(Message):
        """El filtro cambió: coincidencias, tablas cargadas, modo efectivo y texto."""

        def __init__(self, matches: int, total: int, mode: str, text: str) -> None:
            super().__init__()
            self.matches, self.total, self.mode, self.text = matches, total, mode, text

    class LoadActive(Message):
        """Pide cargar las tablas de la base activa para buscar en ellas."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__("conexiones", **kwargs)
        self.show_root = False
        self.guide_depth = 3
        self.filter_text = ""
        self.search_mode = "auto"
        self.search_total = 0
        self.autoload = False
        self._used_mode = "substring"
        self._snapshot: list[tuple[TreeNode[NodeData], bool]] | None = None
        self._cursor_match = -1
        self.info_cache: dict[tuple[str, str | None, str], TableSchema] = {}
        self.active_db: dict[str, str | None] = {}
        self._in_use: tuple[str | None, str | None] = (None, None)
        self._conn_nodes: dict[str, TreeNode[NodeData]] = {}
        self._labels: dict[str, tuple[Connection, str, bool]] = {}
        self._origin: dict[str, tuple[Environment | None, Policy | None]] = {}
        self.pending_open: set[tuple[str, ...]] = set()
        self.pending_selected: tuple[str, ...] | None = None
        self.vim_keys = NavKeys()

    # ------------------------------------------------------------ conexiones

    def populate(
        self,
        root: FolderNode,
        envs: dict[str, Environment],
        policies: dict[str, Policy],
    ) -> None:
        self.clear()
        self._conn_nodes.clear()
        self._labels.clear()
        self._origin.clear()
        self.info_cache.clear()
        self.root.expand()

        def add(parent: TreeNode[NodeData], node: FolderNode) -> None:
            for sub in node.folders:
                child = parent.add(Text(sub.name), NodeData("folder", sub.name), expand=True)
                add(child, sub)
            for conn in node.connections:
                env = envs.get(conn.environment)
                policy = policies.get(env.policy) if env else None
                self._labels[conn.id] = (conn, self._tone(env, policy), False)
                self._origin[conn.id] = (env, policy)
                leaf = parent.add(
                    self._label(conn.id),
                    NodeData("conn", conn.name, conn.id),
                    allow_expand=False,
                )
                self._conn_nodes[conn.id] = leaf

        add(self.root, root)

    def _tone(self, env: Environment | None, policy: Policy | None) -> str:
        tone = getattr(self.app, "env_tone", None)
        return tone(env, policy) if callable(tone) else env_color(env, policy)

    def retone(self) -> None:
        """Recalcula el color de cada conexión tras cambiar de tema."""
        for conn_id, (env, policy) in self._origin.items():
            conn, _, connected = self._labels[conn_id]
            self._labels[conn_id] = (conn, self._tone(env, policy), connected)
            node = self._conn_nodes.get(conn_id)
            if node is not None:
                node.set_label(self._label(conn_id))
        self.refilter()

    def _label(self, conn_id: str, state: str = "") -> Text:
        conn, color, connected = self._labels[conn_id]
        in_use = connected and self._in_use[0] == conn_id
        dot = "◉" if in_use else "●" if connected else "○"
        name_style = "bold" if in_use else ""
        label = Text.assemble(
            (f"{dot} ", f"bold {color}" if in_use else color),
            (conn.name, name_style),
            (f"  {conn.environment}", f"italic {color}"),
        )
        if state:
            label.append(f"  {state}", style="italic")
        return label

    def conn_node(self, conn_id: str) -> TreeNode[NodeData] | None:
        return self._conn_nodes.get(conn_id)

    def set_conn_state(self, conn_id: str, *, connected: bool, state: str = "") -> None:
        node = self._conn_nodes.get(conn_id)
        if node is None:
            return
        conn, color, _ = self._labels[conn_id]
        self._labels[conn_id] = (conn, color, connected)
        node.set_label(self._label(conn_id, state))
        node.allow_expand = connected
        if not connected:
            node.remove_children()
            self.drop_cache(conn_id)
            self.active_db.pop(conn_id, None)

    def add_databases(
        self,
        conn_id: str,
        databases: list[str],
        active: str | None = None,
        *,
        schemas: bool = False,
    ) -> None:
        """Bases de la conexión; con `schemas` (PostgreSQL) solo la activa se puede expandir."""
        node = self._conn_nodes.get(conn_id)
        if node is None:
            return
        node.remove_children()
        self.active_db[conn_id] = active if schemas else None
        if self._in_use[0] == conn_id and self._in_use[1] is None and active:
            self._in_use = (conn_id, active)  # la base llega después que la conexión
        for db in databases:
            on = schemas and db == active
            in_use = self._in_use == (conn_id, db)
            label: Any = (
                self._db_label(db, on, in_use) if schemas else self._plain_db_label(db, in_use)
            )
            self._add_child(
                node, label, NodeData("db", db, conn_id, db), expandable=on or not schemas
            )
        node.data.loaded = True
        node.expand()

    def _db_label(self, name: str, active: bool, in_use: bool = False) -> Text:
        mark, tone = ("●", tdb_color(self, "tdb-ok")) if active else ("○", muted(self))
        return Text.assemble((f"{mark} ", tone), (name, "bold" if in_use else ""))

    def _plain_db_label(self, name: str, in_use: bool) -> Text:
        """MySQL, MariaDB y Mongo: la base en uso lleva ● y negrita; las demás, solo el nombre."""
        if not in_use:
            return Text(name)
        return Text.assemble(("● ", f"bold {tdb_color(self, 'tdb-ok')}"), (name, "bold"))

    def mark_in_use(self, conn_id: str | None, database: str | None) -> None:
        """Marca la conexión y la base que usa el editor activo (igual en todos los ambientes)."""
        old = self._in_use
        self._in_use = (conn_id, database)
        if old == self._in_use:
            return
        for cid in {old[0], conn_id} - {None}:
            node = self._conn_nodes.get(str(cid))
            if node is None:
                continue
            node.set_label(self._label(str(cid)))
            pg = self.active_db.get(str(cid)) is not None
            for child in node.children:
                data = child.data
                if data is None or data.kind != "db":
                    continue
                in_use = self._in_use == (cid, data.name)
                if pg:
                    child.set_label(
                        self._db_label(data.name, data.name == self.active_db[str(cid)], in_use)
                    )
                else:
                    child.set_label(self._plain_db_label(data.name, in_use))

    def add_schemas(self, node: TreeNode[NodeData], schemas: list[str]) -> None:
        """Esquemas de la base activa (PostgreSQL); `database` del nodo es el ESQUEMA."""
        data = node.data
        node.remove_children()
        for name in schemas:
            self._add_child(
                node, name, NodeData("schema", name, data.conn_id, name), expandable=True
            )
        data.loaded = True
        self.set_loading(node, False)
        node.allow_expand = bool(schemas)
        if self.autoload:
            for child in node.children[:SCHEMA_CAP]:
                child.expand()

    def container_node(
        self, conn_id: str, database: str | None, *, schema: bool
    ) -> TreeNode[NodeData] | None:
        """Nodo de base (o de esquema en PostgreSQL) cuyo `database` es el pedido."""
        conn = self._conn_nodes.get(conn_id)
        if conn is None:
            return None
        want = "schema" if schema else "db"
        stack = list(conn.children)
        while stack:
            node = stack.pop()
            data = node.data
            if data is not None and data.kind == want and data.database == database:
                return node
            stack.extend(node.children)
        return None

    # ---------------------------------------------------------------- nodos

    def _add_child(
        self, parent: TreeNode[NodeData], label: Any, data: NodeData, *, expandable: bool = False
    ) -> TreeNode[NodeData]:
        if isinstance(label, str):
            label = Text(label)  # un nombre con corchetes no es marcado
        data.label = label
        node = parent.add(label, data, allow_expand=expandable)
        if self.pending_open or self.pending_selected is not None:
            self._reopen(node)
        return node

    # ------------------------------------------------------ estado recordado (P3)

    def _reopen(self, node: TreeNode[NodeData]) -> None:
        """Expande o selecciona el nodo recién creado si su camino viene del estado guardado."""
        path = node_path(node)
        if path in self.pending_open:
            self.pending_open.discard(path)
            if node.allow_expand and not node.is_expanded:
                node.expand()
        if self.pending_selected is not None and path == self.pending_selected:
            self.pending_selected = None
            if self._cursor_on_prefix(path):
                self.call_after_refresh(self.move_cursor, node)

    def _cursor_on_prefix(self, path: tuple[str, ...]) -> bool:
        cur = self.cursor_node
        if cur is None or cur.data is None:
            return True
        here = node_path(cur)
        return path[: len(here)] == here

    def restore_state(
        self, expanded: list[tuple[str, ...]], selected: tuple[str, ...] | None
    ) -> None:
        """Aplica lo guardado a los nodos que ya existen (carpetas y conexiones); el resto se
        aplica al aparecer, cuando la conexión carga sus hijos."""
        self.pending_open = set(expanded)
        self.pending_selected = selected
        stack = list(self.root.children)
        best: TreeNode[NodeData] | None = None
        while stack:
            node = stack.pop()
            data = node.data
            if data is None:
                continue
            path = node_path(node)
            if data.kind == "folder":
                if path in self.pending_open:
                    node.expand()
                else:
                    node.collapse()
                self.pending_open.discard(path)
            elif path in self.pending_open and node.allow_expand:
                node.expand()
                self.pending_open.discard(path)
            if selected is not None and path == selected[: len(path)]:
                best = node if best is None or len(path) > len(node_path(best)) else best
            stack.extend(node.children)
        if best is not None:
            node_path_best = node_path(best)
            self.pending_selected = None if node_path_best == selected else selected
            self.call_after_refresh(self.move_cursor, best)

    def state_paths(self) -> tuple[list[tuple[str, ...]], tuple[str, ...] | None]:
        """(caminos expandidos, camino seleccionado) para guardar; con filtro activo usa la
        expansión previa al filtro. Incluye lo pendiente de aplicar (conexiones sin abrir)."""
        out: set[tuple[str, ...]] = set(self.pending_open)
        if self._snapshot is not None:
            out.update(node_path(n) for n, was in self._snapshot if was and n.parent is not None)
            for group in self._groups():
                kind = "view" if group.data.group == "views" else "table"
                base = node_path(group)
                out.update((*base, f"{kind}:{name}") for name in group.data.open)
        else:
            stack = list(self.root.children)
            while stack:
                node = stack.pop()
                if node.data is not None and node.is_expanded:
                    out.add(node_path(node))
                    stack.extend(node.children)
        cur = self.cursor_node
        selected = node_path(cur) if cur is not None and cur.data is not None else None
        pend = self.pending_selected
        if pend is not None:
            if selected is None or pend[: len(selected)] == selected:
                selected = pend
            else:
                self.pending_selected = None
        return sorted(out), selected

    def _table_label(self, kind: str, name: str, hit: list[int] | None = None) -> Text:
        head = icon_of(self, "view" if kind == "view" else "table") + " "
        label = Text.assemble((head, muted(self)), name)
        for start, end in spans_of(hit or []):
            label.stylize(HIT_STYLE, len(head) + start, len(head) + end)
        return label

    def set_loading(self, node: TreeNode[NodeData], on: bool) -> None:
        """Marca el nodo con «cargando…» mientras su carga está en curso."""
        data = node.data
        if data is None:
            return
        data.loading = on
        base = data.label if data.label is not None else Text(data.name)
        base = Text(str(base)) if not isinstance(base, Text) else base.copy()
        if on:
            base.append(f"  {LOADING}", style=muted(self, "italic"))
        node.set_label(base)

    def set_db_children(
        self, node: TreeNode[NodeData], tables: list[str], views: list[str], *, mongo: bool = False
    ) -> None:
        """Rellena una base: `tables (N)` y `views (N)`. MongoDB: colecciones directas, o
        `collections (N)` y `views (N)` cuando la base tiene vistas."""
        data = node.data
        node.remove_children()
        if mongo and not views:
            data.group, data.items = "collections", list(tables)
            self.render_group(node)
        else:
            data.group, data.items = "", []
            specs = [("collections" if mongo else "tables", "table", tables)]
            if views:
                specs.append(("views", "view", views))
            for name, _kind, names in specs:
                child = NodeData("group", name, data.conn_id, data.database, True, group=name)
                child.items = list(names)
                group = self._add_child(node, name, child, expandable=True)
                self.render_group(group)
                group.expand()
        data.loaded = True
        self.set_loading(node, False)
        node.allow_expand = bool(tables or views)
        self.refilter()

    def _groups(self) -> list[TreeNode[NodeData]]:
        """Grupos de tablas, vistas o colecciones, de arriba abajo."""
        out: list[TreeNode[NodeData]] = []
        stack = list(reversed(self.root.children))
        while stack:
            node = stack.pop()
            data = node.data
            if data is not None and data.group in GROUPS:
                out.append(node)
            elif data is not None and data.kind in ("folder", "conn", "db", "schema"):
                stack.extend(reversed(node.children))
        return out

    def render_group(self, node: TreeNode[NodeData]) -> None:
        """Reconstruye los hijos de un grupo con el filtro vigente (sin tocar otros nodos)."""
        data = node.data
        needle = self.filter_text
        hits: dict[str, list[int]] = {}
        if needle:
            for name in data.items:
                found = positions(name, needle, self._used_mode)
                if found is not None:
                    hits[name] = found
        shown = [n for n in data.items if n in hits] if needle else list(data.items)
        now = {c.data.name: c.is_expanded for c in node.children if c.data is not None}
        data.open = {n for n in data.open if n not in now} | {n for n, on in now.items() if on}
        node.remove_children()
        kind = "view" if data.group == "views" else "table"
        for name in shown:
            child = self._add_child(
                node,
                self._table_label(kind, name, hits.get(name)),
                NodeData(kind, name, data.conn_id, data.database),
                expandable=True,
            )
            if name in data.open:
                child.expand()
        if data.kind == "group":
            title = group_title(data.name, len(shown), len(data.items))
            data.label = title
            node.set_label(title)

    def set_filter(self, text: str) -> int:
        """Aplica el buscador a todo lo cargado; devuelve las coincidencias.

        Al empezar a buscar guarda la expansión; con texto expande solo los padres de coincidencias
        y colapsa el resto; al vaciarlo restaura lo guardado.
        """
        text = text.strip()
        if text and self._snapshot is None:
            self._snapshot = [(n, n.is_expanded) for n in self._containers()]
        self.filter_text = text
        groups = self._groups()
        self.search_total = sum(len(g.data.items) for g in groups)
        self._used_mode = (
            effective_mode((n for g in groups for n in g.data.items), text, self.search_mode)
            if text
            else "substring"
        )
        for group in groups:
            self.render_group(group)
        total = sum(len(g.children) for g in groups)
        if text:
            self._reveal(groups)
        else:
            self._restore()
        self._cursor_match = -1
        self._announce(total)
        return total

    def _containers(self) -> list[TreeNode[NodeData]]:
        out: list[TreeNode[NodeData]] = []
        stack = list(self.root.children)
        while stack:
            node = stack.pop()
            if node.data is not None and node.data.kind in CONTAINERS:
                out.append(node)
                stack.extend(node.children)
        return out

    def _reveal(self, groups: list[TreeNode[NodeData]] | None = None) -> None:
        """Expande el camino de cada coincidencia y colapsa los demás contenedores."""
        keep: set[TreeNode[NodeData]] = set()
        for group in groups if groups is not None else self._groups():
            if group.children:
                keep.add(group)
                parent = group.parent
                while parent is not None:
                    keep.add(parent)
                    parent = parent.parent
        for node in self._containers():
            if node in keep:
                if not node.is_expanded:
                    node.expand()
            elif node.is_expanded and node.allow_expand:
                node.collapse()

    def _restore(self) -> None:
        saved, self._snapshot = self._snapshot, None
        self.autoload = False
        for node, was in saved or []:
            if node.parent is None or node.data is None:
                continue
            if was and not node.is_expanded:
                node.expand()
            elif not was and node.is_expanded:
                node.collapse()

    def _announce(self, total: int) -> None:
        self.post_message(
            self.FilterChanged(total, self.search_total, self._used_mode, self.filter_text)
        )

    def refilter(self) -> None:
        """Repinta con el filtro vigente (tema nuevo o tablas recién cargadas)."""
        if self.filter_text:
            groups = self._groups()
            self.search_total = sum(len(g.data.items) for g in groups)
            for group in groups:
                self.render_group(group)
            self._reveal(groups)
            self._announce(sum(len(g.children) for g in groups))

    def match_nodes(self) -> list[TreeNode[NodeData]]:
        """Tablas y vistas que coinciden, de arriba abajo."""
        return [c for g in self._groups() for c in g.children] if self.filter_text else []

    def step_match(self, delta: int) -> None:
        """Mueve el cursor a la coincidencia anterior o siguiente (circular)."""
        nodes = self.match_nodes()
        if not nodes:
            return
        self._cursor_match = (self._cursor_match + delta) % len(nodes)
        target = nodes[self._cursor_match]
        self.call_after_refresh(lambda: self.move_cursor(target))

    def current_match(self) -> TreeNode[NodeData] | None:
        nodes = self.match_nodes()
        return nodes[self._cursor_match] if 0 <= self._cursor_match < len(nodes) else None

    def cycle_mode(self) -> None:
        self.search_mode = next_mode(self.search_mode)
        if self.filter_text:
            self.set_filter(self.filter_text)
            self.step_match(1)
        else:
            self._announce(0)

    def close_search(self) -> None:
        """Esc: limpia el buscador, restaura la expansión previa y devuelve el foco al árbol."""
        box = self.app.query_one(TreeFilter)
        box.value = ""
        if self.filter_text:
            self.set_filter("")
        box.display = False
        self.app.query_one(TreeSearchBar).display = False
        self.focus()

    def fill_table(self, node: TreeNode[NodeData], schema: TableSchema, *, mongo: bool) -> int:
        """Crea `columns`, `keys` e `indexes` bajo una tabla; devuelve el número de columnas."""
        data = node.data
        node.remove_children()
        pk = set(schema.primary_key)
        fks = {c for fk in schema.foreign_keys for c in fk.columns}
        words = ("campos", "índices") if mongo else ("columns", "indexes")

        def sub(name: str, group: str, count: int) -> TreeNode[NodeData]:
            info = NodeData("group", name, data.conn_id, data.database, True, group=group)
            info.table = data.name
            return self._add_child(node, group_title(name, count, count), info, expandable=True)

        cols = sub(words[0], "columns", len(schema.columns))
        for col in schema.columns:
            glyph = "pk" if col.name in pk else ("fk" if col.name in fks else "col")
            tone = tdb_color(self, "tdb-warn" if glyph == "pk" else "tdb-info")
            label = Text.assemble(
                (icon_of(self, glyph) + " ", tone if glyph != "col" else muted(self)),
                col.name,
                (f"  {col.type_name}", muted(self)),
            )
            leaf = NodeData("column", col.name, data.conn_id, data.database)
            leaf.table = data.name
            self._add_leaf(cols, label, leaf)
        cols.expand()
        entries: list[tuple[str, str]] = []
        if schema.primary_key:
            entries.append(("PRIMARY KEY", ", ".join(schema.primary_key)))
        entries += [
            (fk.name, f"{', '.join(fk.columns)} -> {fk.ref_table}({', '.join(fk.ref_columns)})")
            for fk in schema.foreign_keys
        ]
        if entries and not mongo:
            keys = sub("keys", "keys", len(entries))
            for name, detail in entries:
                label = Text.assemble(
                    (icon_of(self, "keys") + " ", muted(self)), name, (f"  {detail}", muted(self))
                )
                self._add_leaf(keys, label, self._leaf("key", name, data))
        if schema.indexes:
            idx = sub(words[1], "indexes", len(schema.indexes))
            for ix in schema.indexes:
                tail = f"  {', '.join(ix.columns)}" + (" unique" if ix.unique else "")
                label = Text.assemble(
                    (icon_of(self, "index") + " ", muted(self)), ix.name, (tail, muted(self))
                )
                self._add_leaf(idx, label, self._leaf("index", ix.name, data))
        data.loaded = True
        self.set_loading(node, False)
        node.allow_expand = bool(schema.columns)
        return len(schema.columns)

    @staticmethod
    def _leaf(kind: str, name: str, parent: NodeData) -> NodeData:
        leaf = NodeData(kind, name, parent.conn_id, parent.database)
        leaf.table = parent.name
        return leaf

    def _add_leaf(self, parent: TreeNode[NodeData], label: Any, data: NodeData) -> None:
        data.label = label
        parent.add_leaf(label, data)

    def drop_cache(
        self, conn_id: str, database: str | None = None, table: str | None = None
    ) -> None:
        """Invalida solo la rama pedida (conexión, base o tabla) de la caché de columnas."""
        for key in [
            k
            for k in self.info_cache
            if k[0] == conn_id
            and (database is None or k[1] == database)
            and (table is None or k[2] == table)
        ]:
            del self.info_cache[key]

    def reset_loaded(self, node: TreeNode[NodeData]) -> None:
        """Deja el nodo sin hijos y por cargar: la próxima expansión vuelve a pedirlos."""
        if node.data is not None:
            node.data.loaded = node.data.loading = False
        node.remove_children()

    def node_at_line(self, line: int) -> TreeNode[NodeData] | None:
        if 0 <= line <= self.last_line:
            return self.get_node_at_line(line)
        return None

    # --------------------------------------------------------- interacción

    def on_key(self, event: events.Key) -> None:
        """Modo normal: escribir con el foco en el árbol empieza la búsqueda (como DataGrip).
        Modo vim: las letras navegan y la búsqueda solo se abre con `/` o `ctrl+f`."""
        if vim_active(self):
            self._vim_key(event)
            return
        self.vim_keys.reset()
        char = event.character
        if not (event.is_printable and char) or char.isspace() or char == "/":
            return
        box = self.app.query_one(TreeFilter)
        event.stop()
        event.prevent_default()
        if box.display:  # la búsqueda ya está abierta pero el foco aún no pasó a la caja
            box.value += char
        else:
            self.action_filter()
            box.value = char
        box.cursor_position = len(box.value)

    # ------------------------------------------------------------ modo vim

    def _vim_key(self, event: events.Key) -> None:
        step = self.vim_keys.feed(token_of(event))
        if step is not None and step[0] and not self._vim_run(*step):
            return
        event.stop()
        event.prevent_default()

    def _vim_run(self, name: str, count: int | None) -> bool:
        """Ejecuta una orden vim del árbol; `False` si la tecla no es suya."""
        times = count or 1
        here = max(self.cursor_line, 0)
        half = max(self.scrollable_content_region.height // 2, 1)
        lines = {
            "j": here + times,
            "k": here - times,
            "ctrl+d": here + half * times,
            "ctrl+u": here - half * times,
            "gg": times - 1,
            "G": self.last_line if count is None else count - 1,
        }
        if name in lines:
            if self.last_line >= 0:
                self.move_cursor_to_line(max(0, min(lines[name], self.last_line)))
        elif name == "h":
            node = self.cursor_node
            top = node is not None and node.parent is self.root
            if not (top and not (node.is_expanded and node.allow_expand)):
                self.action_collapse_node()
        elif name == "l":
            self.action_expand_node()
        elif name == "o":
            self.action_select_cursor()
        elif name in ("n", "N"):
            if not self.match_nodes():
                self.app.notify(
                    "Sin coincidencias que recorrer: / abre la búsqueda",
                    severity="warning",
                    timeout=2,
                )
            for _ in range(min(times, len(self.match_nodes()))):
                self.step_from_cursor(1 if name == "n" else -1)
        else:
            return False
        return True

    def step_from_cursor(self, delta: int) -> None:
        """Siguiente (o anterior) coincidencia respecto al cursor, circular como vim."""
        nodes = self.match_nodes()
        if not nodes:
            return
        here = self.cursor_line
        after = [i for i, n in enumerate(nodes) if (n.line - here) * delta > 0]
        if after:
            index = after[0] if delta > 0 else after[-1]
        else:
            index = 0 if delta > 0 else len(nodes) - 1
        self._cursor_match = index
        self.move_cursor(nodes[index])

    def confirm_search(self) -> None:
        """Enter en el buscador (modo vim): vuelve al árbol con el filtro puesto, para `n`/`N`."""
        node = self.current_match() or next(iter(self.match_nodes()), None)
        self.focus()
        if node is None:
            self.app.notify("Sin coincidencias: esc limpia la búsqueda", severity="warning")
        else:
            self.move_cursor(node)

    def on_blur(self, _event: events.Blur) -> None:
        self.vim_keys.reset()

    def action_filter(self) -> None:
        box = self.app.query_one(TreeFilter)
        box.display = True
        self.app.query_one(TreeSearchBar).display = True
        box.focus()
        self._announce(len(self.match_nodes()))

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "close_search":
            return bool(self.filter_text) or self.app.query_one(TreeFilter).display
        return True

    def render_label(self, node: TreeNode[NodeData], base_style: Any, style: Any) -> Text:
        """Etiqueta recortada con `…` al ancho visible: el árbol no tiene barra horizontal."""
        text = super().render_label(node, base_style, style)
        lines = self._tree_lines_cached
        if lines is None or not 0 <= node._line < len(lines) or lines[node._line].node is not node:
            return text
        room = self.scrollable_content_region.width - lines[node._line]._get_guide_width(
            self.guide_depth, self.show_root
        )
        if room > 1 and text.cell_len > room:
            text.truncate(room, overflow="ellipsis")
        return text

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted[NodeData]) -> None:
        """Tooltip con el nombre completo cuando la etiqueta no cabe."""
        plain = (
            event.node.label.plain if isinstance(event.node.label, Text) else str(event.node.label)
        )
        long = len(plain) + 6 > self.scrollable_content_region.width
        self.tooltip = Text(plain) if long else None

    def action_close_search(self) -> None:
        self.close_search()

    def action_expand_node(self) -> None:
        node = self.cursor_node
        if node is not None and node.allow_expand and not node.is_expanded:
            node.expand()
        elif node is not None and node.children:
            self.action_cursor_down()

    def action_collapse_node(self) -> None:
        node = self.cursor_node
        if node is None:
            return
        if node.is_expanded and node.allow_expand:
            node.collapse()
        else:
            self.action_cursor_parent()

    def action_select_cursor(self) -> None:
        node = self.cursor_node
        if node is not None and node.data is not None and node.data.kind in TABLE_KINDS:
            self.post_message(self.OpenTable(node))
            return
        super().action_select_cursor()

    async def _on_click(self, event: events.Click) -> None:
        """Clic mueve el cursor; abrir conexión o datos exige Enter o doble clic."""
        if event.button != 1:
            event.prevent_default()
            return
        meta = event.style.meta
        node = self.node_at_line(meta["line"]) if "line" in meta else None
        if node is None or node.data is None or meta.get("toggle", False):
            return
        kind = node.data.kind
        if kind == "conn" and event.chain < 2:
            self.cursor_line = meta["line"]
            event.prevent_default()
        elif kind in TABLE_KINDS:
            self.cursor_line = meta["line"]
            event.prevent_default()
            if event.chain >= 2:
                self.post_message(self.OpenTable(node))

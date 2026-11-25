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
from textual import events
from textual.binding import Binding
from textual.message import Message
from textual.widgets import Input, Tree
from textual.widgets._tree import TreeNode

from tdb_tui.model import env_color
from tdb_tui.ui import icon_of, muted, tdb_color

TABLE_KINDS = ("table", "view")
LOADING = "cargando…"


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


def group_title(name: str, shown: int, total: int) -> str:
    """`tables (12)` o `tables (3/12)` cuando el filtro oculta algunas."""
    return f"{name} ({shown})" if shown == total else f"{name} ({shown}/{total})"


def matches(name: str, needle: str) -> bool:
    return needle.casefold() in name.casefold()


class TreeFilter(Input):
    """Campo de filtro del árbol: Esc limpia y devuelve el foco al árbol."""

    DEFAULT_CSS = """
    TreeFilter { height: 1; border: none; padding: 0 1; background: $panel; display: none; }
    TreeFilter:focus { border: none; background: $panel; }
    """
    BINDINGS = [Binding("escape", "clear_filter", "Limpiar filtro", show=False)]

    def action_clear_filter(self) -> None:
        self.value = ""
        self.display = False
        self.app.query_one(ConnectionTree).focus()


class ConnectionTree(Tree[NodeData]):
    """Conexiones -> bases -> grupos -> tablas -> columnas, claves, índices; carga al expandir."""

    BINDINGS = [
        Binding("slash", "filter", "Filtrar", show=False),
        Binding("ctrl+f", "filter", "Filtrar", show=False),
        Binding("right", "expand_node", show=False),
        Binding("left", "collapse_node", show=False),
    ]

    class OpenTable(Message):
        """Enter o doble clic sobre una tabla o vista."""

        def __init__(self, node: TreeNode[NodeData]) -> None:
            super().__init__()
            self.node = node

    def __init__(self, **kwargs: Any) -> None:
        super().__init__("conexiones", **kwargs)
        self.show_root = False
        self.guide_depth = 3
        self.filter_text = ""
        self.info_cache: dict[tuple[str, str | None, str], TableSchema] = {}
        self.active_db: dict[str, str | None] = {}
        self._conn_nodes: dict[str, TreeNode[NodeData]] = {}
        self._labels: dict[str, tuple[Connection, str, bool]] = {}
        self._origin: dict[str, tuple[Environment | None, Policy | None]] = {}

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
                child = parent.add(sub.name, NodeData("folder", sub.name), expand=True)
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

    def _label(self, conn_id: str, state: str = "") -> Text:
        conn, color, connected = self._labels[conn_id]
        dot = "●" if connected else "○"
        label = Text.assemble(
            (f"{dot} ", color), conn.name, (f"  {conn.environment}", f"italic {color}")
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
        for db in databases:
            on = schemas and db == active
            label: Any = self._db_label(db, on) if schemas else db
            self._add_child(
                node, label, NodeData("db", db, conn_id, db), expandable=on or not schemas
            )
        node.data.loaded = True
        node.expand()

    def _db_label(self, name: str, active: bool) -> Text:
        mark, tone = ("●", tdb_color(self, "tdb-ok")) if active else ("○", muted(self))
        return Text.assemble((f"{mark} ", tone), name)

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
        data.label = label
        return parent.add(label, data, allow_expand=expandable)

    def _table_label(self, kind: str, name: str) -> Text:
        return Text.assemble(
            (icon_of(self, "view" if kind == "view" else "table") + " ", muted(self)), name
        )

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

    def render_group(self, node: TreeNode[NodeData]) -> None:
        """Reconstruye los hijos de un grupo con el filtro vigente (sin tocar otros nodos)."""
        data = node.data
        needle = self.filter_text
        shown = [n for n in data.items if matches(n, needle)] if needle else list(data.items)
        node.remove_children()
        kind = "view" if data.group == "views" else "table"
        for name in shown:
            self._add_child(
                node,
                self._table_label(kind, name),
                NodeData(kind, name, data.conn_id, data.database),
                expandable=True,
            )
        if data.kind == "group":
            title = group_title(data.name, len(shown), len(data.items))
            data.label = title
            node.set_label(title)

    def set_filter(self, text: str) -> int:
        """Aplica el filtro incremental a todos los grupos de tablas; devuelve las coincidencias."""
        self.filter_text = text.strip()
        total = 0
        stack = list(self.root.children)
        while stack:
            node = stack.pop()
            data = node.data
            if data is not None and data.group in ("tables", "views", "collections"):
                self.render_group(node)
                total += len(node.children)
            elif data is not None and data.kind in ("folder", "conn", "db", "schema"):
                stack.extend(node.children)
        return total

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

    def action_filter(self) -> None:
        box = self.app.query_one(TreeFilter)
        box.display = True
        box.focus()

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

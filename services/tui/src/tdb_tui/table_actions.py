# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Acciones de tabla de la app: árbol perezoso, panel de datos, contar, DDL, propiedades y peligro.
"""Mixin de `TdbApp` con todo lo que nace de una tabla del árbol (Fase 7.3).

Todo SQL se ejecuta con `session.plan()` + `session.run()` (misma ruta que el editor): lo que
produce un cursor lo recibe un `RunSink`, así el resultado nunca cae en el panel de resultados del
editor. Los metadatos (bases, tablas, estructura, DDL) pasan por `LoadQueue`: una carga a la vez.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from tdb_contracts import ColumnSchema, Engine, StatementKind, TableSchema
from tdb_session.api import PlanRejected, Scope, Session
from textual.widgets import Input, Tree

from tdb_tui.data_model import (
    TableTab,
    clean_order,
    clean_where,
    next_size,
)
from tdb_tui.data_panel import DataPanel
from tdb_tui.export_screen import ExportAllModal
from tdb_tui.files import slug, stamp
from tdb_tui.flow import Request, describe_error
from tdb_tui.grid_copy import LABELS
from tdb_tui.grid_select import area, cells_of
from tdb_tui.menu import ContextMenu, data_items
from tdb_tui.model import columns_word, is_mongo, tables_word
from tdb_tui.schema_tree import ConnectionTree, NodeData, TreeSearchBar
from tdb_tui.screens import ChoiceModal
from tdb_tui.tab_label import TabInfo, engine_tag
from tdb_tui.table_edits import DISCARDING, EDIT_REQUESTS
from tdb_tui.table_screens import DdlModal, PropertiesModal


@dataclass
class RunSink:
    """Destino de una ejecución que no es del editor: recibe el cursor y el cierre."""

    kind: str
    on_cursor: Callable[[Any], None] | None = None
    on_finish: Callable[[bool, str], None] | None = None
    verb: str = "cargar"
    noun: str = "Carga de datos"
    did: str = "se cargó"
    reported: bool = False  # la app ya avisó el motivo (cancelada, bloqueada...): no repetirlo


def only_select(engine: Engine, plan: Any) -> None:
    """Un filtro del usuario no puede producir más de una sentencia ni algo que no sea lectura."""
    if len(plan.statements) != 1:
        raise PlanRejected("la consulta generó más de una sentencia: se rechaza")
    if engine is not Engine.MONGODB and plan.statements[0].kind is not StatementKind.SELECT:
        raise PlanRejected("la consulta generada no es un SELECT: se rechaza")


def schema_from_columns(name: str, columns: list[Any]) -> TableSchema:
    """Respaldo para sesiones sin `table_info`: solo columnas, sin claves ni índices."""
    return TableSchema(name, tuple(ColumnSchema(c.name, c.type_name) for c in columns))


MAX_FILTER_CELLS = 5000


class TableActions:
    """Métodos de `TdbApp` para árbol, panel de datos y menú de tabla."""

    # ----------------------------------------------------------- metadatos

    @property
    def data_panel(self) -> DataPanel:
        return self.main_query(DataPanel)  # type: ignore[attr-defined, no-any-return]

    def _fetch_info(self, session: Session, table: str, database: str | None) -> TableSchema:
        fn = getattr(session, "table_info", None)
        if fn is not None:
            return fn(table, database)  # type: ignore[no-any-return]
        return schema_from_columns(table, session.describe(table, database))

    @staticmethod
    def _fetch_views(session: Session, database: str | None) -> list[str]:
        fn = getattr(session, "list_views", None)
        if fn is None:
            return []
        try:
            return list(fn(database))
        except (AttributeError, NotImplementedError):
            return []

    @staticmethod
    def _fetch_schemas(session: Session, database: str | None) -> list[str]:
        fn = getattr(session, "list_schemas", None)
        if fn is None:
            return ["public"]
        return list(fn(database))

    def _is_pg(self, conn_id: str) -> bool:
        session = self.sessions.get(conn_id)  # type: ignore[attr-defined]
        return session is not None and session.connection.engine is Engine.POSTGRESQL

    def _load_node(self, node: Any) -> None:
        """Carga perezosa de base, esquema (PostgreSQL), tabla o vista."""
        data = node.data
        kinds = ("db", "schema", "table", "view")
        if data is None or data.loaded or data.loading or data.kind not in kinds:
            return
        session = self.sessions.get(data.conn_id)  # type: ignore[attr-defined]
        if session is None:
            return
        tree: ConnectionTree = self.ctree  # type: ignore[attr-defined]
        mongo = is_mongo(session.connection.engine)
        if data.kind == "db" and self._is_pg(data.conn_id):
            if data.database != self.database_of(data.conn_id):  # type: ignore[attr-defined]
                node.collapse()  # solo la base activa tiene esquemas consultables
                return

            def load() -> list[str]:  # type: ignore[misc]
                return self._fetch_schemas(session, data.database)

            def ok(schemas: list[str]) -> None:  # type: ignore[misc]
                tree.add_schemas(node, schemas)
                self.notify(f"{len(schemas)} esquemas en {data.name}")  # type: ignore[attr-defined]

        elif data.kind in ("db", "schema"):

            def load() -> tuple[list[str], list[str]]:  # type: ignore[misc]
                tables = session.list_tables(data.database)
                return tables, self._fetch_views(session, data.database)

            def ok(result: tuple[list[str], list[str]]) -> None:  # type: ignore[misc]
                tables, views = result
                tree.set_db_children(node, tables, views, mongo=mongo)
                self.notify(  # type: ignore[attr-defined]
                    f"{len(tables)} {tables_word(session.connection.engine)} en {data.name}"
                )

        else:
            key = (data.conn_id, data.database, data.name)
            cached = tree.info_cache.get(key)
            if cached is not None:
                self._table_ready(node, cached, mongo)
                return

            def load() -> TableSchema:  # type: ignore[misc]
                return self._fetch_info(session, data.name, data.database)

            def ok(schema: TableSchema) -> None:  # type: ignore[misc]
                tree.info_cache[key] = schema
                self._table_ready(node, schema, mongo)

        def fail(exc: BaseException) -> None:
            tree.set_loading(node, False)
            node.collapse()
            self.notify(  # type: ignore[attr-defined]
                f"No se pudieron cargar los metadatos: {describe_error(exc)}", severity="error"
            )

        tree.set_loading(node, True)
        key_q = ("node", data.kind, data.conn_id, data.database, data.name)
        self.loads.submit(data.conn_id, key_q, load, ok, fail)  # type: ignore[attr-defined]

    def _table_ready(self, node: Any, schema: TableSchema, mongo: bool) -> None:
        data = node.data
        n = self.ctree.fill_table(node, schema, mongo=mongo)  # type: ignore[attr-defined]
        engine = Engine.MONGODB if mongo else None
        self.notify(f"{n} {columns_word(engine)} en {data.name}", routine=True)  # type: ignore[attr-defined]

    def on_tree_node_expanded(self, event: Tree.NodeExpanded) -> None:
        self._load_node(event.node)

    def refresh_node(self, node: Any, data: NodeData) -> None:
        """Invalida solo la rama del nodo (conexión, base, tabla o grupo) y la vuelve a cargar."""
        tree: ConnectionTree = self.ctree  # type: ignore[attr-defined]
        if self.completion is not None:  # type: ignore[attr-defined]
            self.completion.invalidate(data.conn_id)  # type: ignore[attr-defined]
        if data.kind == "conn":
            tree.drop_cache(data.conn_id)
            self._load_databases(data.conn_id)  # type: ignore[attr-defined]
            return
        if data.kind == "group" and node is not None and node.parent is not None:
            self.refresh_node(node.parent, node.parent.data)
            return
        if node is None or data.kind not in ("db", "schema", "table", "view"):
            return
        if data.kind == "db" and self._is_pg(data.conn_id):
            tree.drop_cache(data.conn_id)
        else:
            tree.drop_cache(
                data.conn_id, data.database, None if data.kind in ("db", "schema") else data.name
            )
        tree.reset_loaded(node)
        if node.is_expanded:
            self._load_node(node)
        else:
            node.expand()

    # ------------------------------------------------------------- filtro

    def on_input_changed(self, event: Any) -> None:
        if getattr(event.input, "id", "") == "tree-filter":
            tree: ConnectionTree = self.ctree  # type: ignore[attr-defined]
            tree.set_filter(event.value)
            tree.step_match(1)

    def on_input_submitted(self, event: Any) -> None:
        """Enter en el buscador abre los datos de la coincidencia actual."""
        if getattr(event.input, "id", "") != "tree-filter":
            return
        event.stop()
        tree: ConnectionTree = self.ctree  # type: ignore[attr-defined]
        if self.editor_mode == "vim":  # type: ignore[attr-defined]
            tree.confirm_search()
            return
        node = tree.current_match() or next(iter(tree.match_nodes()), None)
        if node is None:
            self.notify("No hay tablas que abrir con ese filtro", severity="warning")  # type: ignore[attr-defined]
            return
        tree.focus()
        tree.post_message(ConnectionTree.OpenTable(node))

    def on_connection_tree_filter_changed(self, msg: ConnectionTree.FilterChanged) -> None:
        """Contador «N de M», mensaje sin coincidencias y estado de los botones del buscador."""
        tree: ConnectionTree = self.ctree  # type: ignore[attr-defined]
        self.query_one(TreeSearchBar).show(  # type: ignore[attr-defined]
            msg, tree.search_mode, self._search_target() is not None
        )

    def _search_target(self) -> Any:
        """Nodo de la base activa cuya lista (o esquemas, en PostgreSQL) falta cargar."""
        tree: ConnectionTree = self.ctree  # type: ignore[attr-defined]
        node = tree.cursor_node
        while node is not None and (node.data is None or node.data.kind != "conn"):
            node = node.parent
        conn_id = node.data.conn_id if node is not None else self.current_conn  # type: ignore[attr-defined]
        if not conn_id or conn_id not in self.sessions:  # type: ignore[attr-defined]
            return None
        found = tree.container_node(conn_id, self.database_of(conn_id), schema=False)  # type: ignore[attr-defined]
        return found if found is not None and not found.data.loaded else None

    def on_connection_tree_load_active(self, _msg: ConnectionTree.LoadActive) -> None:
        """Carga las tablas de la base activa con la cola serializada (en PostgreSQL, esquemas)."""
        node = self._search_target()
        if node is None:
            self.notify("La base activa ya está cargada", timeout=2)  # type: ignore[attr-defined]
            return
        self.ctree.autoload = True  # type: ignore[attr-defined]
        node.expand()

    # --------------------------------------------------------- panel de datos

    def _show_data_panel(self) -> None:
        for sel in ("#split-data", "#data-panel"):
            self.query_one(sel).display = True  # type: ignore[attr-defined]
        self.call_after_refresh(self.pane_layout.apply)  # type: ignore[attr-defined]

    def _hide_data_panel(self) -> None:
        panel = self.data_panel
        focused = self.focused  # type: ignore[attr-defined]
        inside = focused is not None and panel in focused.ancestors_with_self
        for sel in ("#split-data", "#data-panel"):
            self.query_one(sel).display = False  # type: ignore[attr-defined]
        if inside:
            self.focus_editor()  # type: ignore[attr-defined]

    def action_toggle_data_panel(self) -> None:
        panel = self.data_panel
        if panel.display:
            self._hide_data_panel()
            self.notify("Panel de datos oculto", timeout=2)  # type: ignore[attr-defined]
        elif panel.tabs:
            self._show_data_panel()
            self.notify("Panel de datos visible", timeout=2)  # type: ignore[attr-defined]
        else:
            self.notify(  # type: ignore[attr-defined]
                "No hay tablas abiertas: doble clic o Enter sobre una tabla del árbol",
                severity="warning",
            )

    def open_table(self, conn_id: str, database: str | None, table: str, is_view: bool) -> None:
        """Abre (o reutiliza) la pestaña de datos de la tabla y carga su primera página."""
        conn = self.connection(conn_id)  # type: ignore[attr-defined]
        session = self.sessions.get(conn_id)  # type: ignore[attr-defined]
        if conn is None or session is None:
            self.notify("La conexión no está abierta", severity="warning")  # type: ignore[attr-defined]
            return
        panel = self.data_panel
        self._show_data_panel()
        idx = panel.find((conn_id, database, table))
        if idx is not None:
            panel.activate(idx)
            panel.grid.focus()
            if panel.tabs[idx].stub:
                self.load_stub(panel.tabs[idx])
                return
            self.notify(f"{panel.tabs[idx].title} ya está abierta", timeout=2)  # type: ignore[attr-defined]
            return
        _, policy = self._env_of(conn)  # type: ignore[attr-defined]
        tab = TableTab(
            conn_id,
            database,
            table,
            conn.name,
            is_view,
            page_size=self.data_page_size,  # type: ignore[attr-defined]
            read_only=bool(policy and policy.read_only)
            or bool(getattr(session, "read_only", False)),
            mongo=is_mongo(conn.engine),
        )
        panel.tone, panel.meta = self._tab_tone, self._tab_meta
        panel.add_tab(tab)
        tab.loading = True
        panel.render_rows()
        panel.grid.focus()
        self._tab_schema_then_page(tab, session)

    def _tab_meta(self, tab: TableTab) -> TabInfo:
        conn = self.connection(tab.conn_id)  # type: ignore[attr-defined]
        env, policy = self._env_of(conn)  # type: ignore[attr-defined]
        return TabInfo(
            tab.title,
            self.icon("view" if tab.is_view else "table"),  # type: ignore[attr-defined]
            engine_tag(conn.engine) if conn else "",
            conn.environment if conn else "",
            self.env_badge(env, policy) if conn else None,  # type: ignore[attr-defined]
            flash=f"data:{id(tab)}" in self.flashing,  # type: ignore[attr-defined]
        )

    def _tab_tone(self, tab: TableTab) -> str:
        env, policy = self._env_of(self.connection(tab.conn_id))  # type: ignore[attr-defined]
        return self.env_tone(env, policy)  # type: ignore[attr-defined, no-any-return]

    def _tab_schema_then_page(self, tab: TableTab, session: Session) -> None:
        tree: ConnectionTree = self.ctree  # type: ignore[attr-defined]
        cached = tree.info_cache.get(tab.key)
        if cached is not None:
            tab.schema = cached
            tab.is_view = bool(getattr(cached, "is_view", tab.is_view))
            self._load_page(tab)
            return

        def ok(schema: TableSchema) -> None:
            tree.info_cache[tab.key] = schema
            tab.schema = schema
            tab.is_view = bool(getattr(schema, "is_view", tab.is_view))
            self._load_page(tab)

        def fail(exc: BaseException) -> None:
            self.notify(  # type: ignore[attr-defined]
                f"No se pudo leer la estructura de {tab.table}: {describe_error(exc)}",
                severity="warning",
            )
            self._load_page(tab)

        self.loads.submit(  # type: ignore[attr-defined]
            tab.conn_id,
            ("info", tab.key),
            lambda: self._fetch_info(session, tab.table, tab.database),
            ok,
            fail,
        )

    def _tab_alive(self, tab: TableTab, gen: int | None = None) -> bool:
        return tab in self.data_panel.tabs and (gen is None or tab.generation == gen)

    def _load_page(self, tab: TableTab, page: int | None = None) -> None:
        """Pide la página `page` (o la actual) con plan + run; el guard decide la confirmación."""
        session = self.sessions.get(tab.conn_id)  # type: ignore[attr-defined]
        if session is None:
            tab.loading = False
            self.data_panel.render_rows()
            self.notify("La conexión de esta pestaña ya no está abierta", severity="warning")  # type: ignore[attr-defined]
            return
        if self._busy_warning():  # type: ignore[attr-defined]
            tab.loading = False
            self.data_panel.render_rows()
            return
        old_page = tab.page
        if page is not None:
            tab.page = max(page, 0)
        tab.generation += 1
        gen = tab.generation
        tab.loading = True
        limit, offset = tab.window()
        where, order = tab.where, tab.order_by
        self.data_panel.render_rows()

        def build() -> Request:
            sql = session.select_table_sql(  # type: ignore[attr-defined]
                tab.table, tab.database, where=where, order_by=order, limit=limit, offset=offset
            )
            tab.sql = sql
            return Request(sql, Scope.ALL)

        def on_cursor(cursor: Any) -> None:
            self._data_cursor(tab, gen, cursor)

        def on_finish(ok: bool, error: str) -> None:
            if not self._tab_alive(tab, gen):
                return
            tab.loading = False
            if self.data_panel.current is not tab:
                self.flash_tab(f"data:{id(tab)}")  # type: ignore[attr-defined]
            if not ok:
                tab.page = old_page
                tab.error = error
                if not sink.reported:
                    self.notify(  # type: ignore[attr-defined]
                        f"No se pudieron cargar los datos de {tab.table}: {error}",
                        severity="error",
                        timeout=10,
                    )
            self.data_panel.render_rows()

        sink = RunSink("data", on_cursor, on_finish)
        self._launch(tab.conn_id, session, build=build, sink=sink)  # type: ignore[attr-defined]

    def _data_cursor(self, tab: TableTab, gen: int, cursor: Any) -> None:
        size = tab.page_size + 1

        def ok(page: Any) -> None:
            self._dispose(cursor)  # type: ignore[attr-defined]
            if not self._tab_alive(tab, gen):
                return
            tab.loading = False
            tab.set_page_rows(page.columns, list(page.rows))
            self.reapply_pending(tab)  # type: ignore[attr-defined]
            self.data_panel.render_rows()
            self.notify(  # type: ignore[attr-defined]
                f"{len(tab.rows)} filas de {tab.title} ({tab.status().split(' | ')[0]})",
                routine=True,
            )

        def fail(exc: BaseException) -> None:
            self._dispose(cursor)  # type: ignore[attr-defined]
            if not self._tab_alive(tab, gen):
                return
            tab.loading = False
            tab.error = describe_error(exc)
            self.data_panel.render_rows()
            self.notify(  # type: ignore[attr-defined]
                f"No se pudo leer el resultado: {tab.error}", severity="error"
            )

        self._bg(lambda: cursor.fetch(size), ok, fail, name="data-fetch")  # type: ignore[attr-defined]

    def on_data_panel_request(self, msg: DataPanel.Request) -> None:
        panel = self.data_panel
        tab = panel.current
        action = msg.action
        if action == "copy_format":
            self.open_copy_formats("#d-copy-fmt")  # type: ignore[attr-defined]
            return
        if action.startswith("tab:"):
            panel.activate(int(action[4:]))
            return
        if action.startswith("close:"):
            self.close_data_tab(int(action[6:]))
            return
        if tab is None:
            self.notify("No hay una tabla abierta", severity="warning")  # type: ignore[attr-defined]
            return
        if tab.stub and self._stub_request(tab, action, panel):
            return
        if action in EDIT_REQUESTS:
            self.edit_request(action)  # type: ignore[attr-defined]
            return
        moves = action in DISCARDING and not (
            (action == "prev" and not tab.can_prev()) or (action == "next" and not tab.can_next())
        )
        if moves and tab.applying:
            self.notify("Espera: se están aplicando los cambios", severity="warning")  # type: ignore[attr-defined]
            return
        if moves and not tab.edits.empty:
            self.confirm_discard(tab, lambda: self.on_data_panel_request(msg))  # type: ignore[attr-defined]
            return
        if action == "apply_filters":
            where, order = panel.filters()
            tab.where, tab.order_by = clean_where(where), clean_order(order)
            tab.pending = False
            tab.total = None
            self._load_page(tab, 0)
        elif action == "reload":
            self._load_page(tab)
        elif action == "prev":
            if tab.can_prev():
                self._load_page(tab, tab.page - 1)
        elif action == "next":
            if tab.can_next():
                self._load_page(tab, tab.page + 1)
        elif action == "page_size":
            tab.page_size = self.data_page_size = next_size(tab.page_size)  # type: ignore[attr-defined]
            tab.total = None
            self._load_page(tab, 0)
        elif action == "copy_cell":
            self._copy_data(panel.cell_text(), "No hay celda seleccionada")
        elif action == "copy_row":
            self._copy_data(panel.row_text(), "No hay fila seleccionada")
        elif action == "export":
            self.export_table(tab.conn_id, tab.database, tab.table, tab.where, tab.order_by)

    def _stub_request(self, tab: TableTab, action: str, panel: DataPanel) -> bool:
        """Pestaña restaurada sin datos: recargar, Enter o clic la cargan; lo demás espera."""
        if action == "apply_filters":
            where, order = panel.filters()
            tab.where, tab.order_by, tab.pending = clean_where(where), clean_order(order), False
        elif action not in ("reload", "edit_cell"):
            if action in EDIT_REQUESTS or action in ("prev", "next", "page_size"):
                self.notify("Primero carga los datos de la tabla", severity="warning")  # type: ignore[attr-defined]
                return True
            return False
        self.load_stub(tab)
        return True

    def load_stub(self, tab: TableTab) -> None:
        """Primera carga de una pestaña restaurada; si la conexión está cerrada, conecta primero."""
        if not tab.stub:
            return
        if tab.conn_id not in self.sessions:  # type: ignore[attr-defined]
            if self.connection(tab.conn_id) is None:  # type: ignore[attr-defined]
                self.notify("La conexión de esta tabla ya no existe", severity="warning")  # type: ignore[attr-defined]
                return
            self.after_connect(tab.conn_id, lambda: self.load_stub(tab))  # type: ignore[attr-defined]
            return
        session = self.sessions[tab.conn_id]  # type: ignore[attr-defined]
        if not self._tab_alive(tab):
            return
        tab.stub = False
        _, policy = self._env_of(self.connection(tab.conn_id))  # type: ignore[attr-defined]
        tab.read_only = bool(policy and policy.read_only) or bool(
            getattr(session, "read_only", False)
        )
        tab.loading = True
        self.data_panel.render_rows()
        self._tab_schema_then_page(tab, session)

    def _copy_data(self, text: str | None, empty: str) -> None:
        if text is None:
            self.notify(empty, severity="warning")  # type: ignore[attr-defined]
        else:
            self.copy_to_clipboard(text)  # type: ignore[attr-defined]

    def on_connection_tree_open_table(self, msg: ConnectionTree.OpenTable) -> None:
        data = msg.node.data
        if data is not None:
            self.open_table(data.conn_id, data.database, data.name, data.kind == "view")

    def close_data_tab(self, index: int | None = None) -> None:
        panel = self.data_panel
        target = panel.tabs[panel.active if index is None else index] if panel.tabs else None
        if target is not None and (not target.edits.empty or target.restored_pending):
            self.confirm_discard(target, lambda: self.close_data_tab(index))  # type: ignore[attr-defined]
            return
        tab = panel.close(index)
        if tab is None:
            return
        tab.generation += 1
        self.notify(f"Pestaña de datos cerrada: {tab.title}", timeout=2)  # type: ignore[attr-defined]
        if not panel.tabs:
            self._hide_data_panel()

    def tabs_of(
        self, conn_id: str, table: str | None = None, database: Any = ...
    ) -> list[TableTab]:
        """Pestañas de datos de una conexión, o solo las de una de sus tablas."""
        found = [t for t in self.data_panel.tabs if t.conn_id == conn_id]
        if table is None:
            return found
        return [t for t in found if t.table == table and database in (..., t.database)]

    def close_tabs_of(self, conn_id: str, table: str | None = None, database: Any = ...) -> None:
        """Cierra las pestañas de datos de una conexión (o de una tabla) sin avisar una a una.

        Quien la llama por una acción del usuario pregunta antes con `pending_warning`.
        """
        panel = self.data_panel
        doomed = self.tabs_of(conn_id, table, database)
        for i in reversed(range(len(panel.tabs))):
            if any(panel.tabs[i] is t for t in doomed):
                panel.tabs[i].generation += 1
                panel.close(i)
        if not panel.tabs and panel.display:
            self._hide_data_panel()

    def pending_warning(self, conn_id: str, table: str | None = None, database: Any = ...) -> str:
        """Aviso de los cambios sin enviar que se perderían al cerrar esas pestañas, o vacío."""
        lost = [
            t.title
            for t in self.tabs_of(conn_id, table, database)
            if not t.edits.empty or t.restored_pending
        ]
        return f"Se perderán los cambios pendientes de {', '.join(lost)}." if lost else ""

    def confirm_db_change(self, conn_id: str, proceed: Callable[[], None]) -> None:
        """PostgreSQL ve una base por conexión: cambiarla cierra sus pestañas de datos."""
        warning = self.pending_warning(conn_id) if self._is_pg(conn_id) else ""
        if not warning:
            proceed()
            return

        def answer(yes: Any) -> None:
            if yes:
                proceed()
            else:
                self.notify("Cambio de base cancelado", severity="warning")  # type: ignore[attr-defined]

        self.push_screen(  # type: ignore[attr-defined]
            ChoiceModal("Cambiar de base", warning, "Cambiar", "Cancelar", danger=True), answer
        )

    def _data_menu(self, x: int, y: int) -> None:
        panel = self.data_panel
        tab = panel.current
        items = data_items(
            self.grid_keymap(),  # type: ignore[attr-defined]
            has_rows=bool(tab and tab.rows),
            copy_label=LABELS[self.theme_state.copy.format],  # type: ignore[attr-defined]
            has_prev=bool(tab and tab.can_prev()),
            has_next=bool(tab and tab.can_next()),
            editable=bool(tab and tab.loaded and not tab.edit_state()[1]),
            cell_pending=self._cell_pending(tab),
            numeric=self.selection_stats(panel.grid) is not None,  # type: ignore[attr-defined]
            selected=bool(panel.grid.selection_rects()),
            filterable=bool(tab and tab.loaded and tab.rows) and self._filter_column() is not None,
        )
        self.push_screen(  # type: ignore[attr-defined]
            ContextMenu(items, x, y), lambda choice: self._data_choice(choice)
        )

    def _cell_pending(self, tab: TableTab | None) -> bool:
        """La celda bajo el cursor tiene un cambio local (o su fila es nueva o está borrada)."""
        if tab is None or not tab.columns:
            return False
        coord = self.data_panel.grid.cursor_coordinate
        n = len(tab.rows)
        if coord.row >= n:
            return coord.row < tab.view_rows
        pending = tab.edits.updates.get(coord.row, {})
        return tab.columns[min(coord.column, len(tab.columns) - 1)].name in pending

    def _data_choice(self, choice: str | None) -> None:
        panel = self.data_panel
        if choice is None:
            return
        if action := self.copy_choices("data").get(choice):  # type: ignore[attr-defined]
            action()
        elif choice == "copy_cell":
            self._copy_data(panel.cell_text(), "No hay celda seleccionada")
        elif choice == "copy_row":
            self._copy_data(panel.row_text(), "No hay fila seleccionada")
        elif choice == "copy_column":
            self._copy_data(panel.column_text(), "No hay columna seleccionada")
        elif choice == "filter_selection":
            self.filter_by_selection()
        elif choice == "close_tab":
            self.close_data_tab()
        else:
            self.on_data_panel_request(DataPanel.Request(choice))

    # ------------------------------------------------- filtrar por selección

    def _selected_cells(self) -> list[tuple[int, int]]:
        """Celdas de la selección de la tabla o, sin ella, la del cursor."""
        grid = self.data_panel.grid
        rects = grid.selection_rects()
        if not rects:
            return [(grid.cursor_row, grid.cursor_column)]
        return cells_of(rects) if area(rects) <= MAX_FILTER_CELLS else []

    def _filter_column(self) -> int | None:
        columns = {c for _, c in self._selected_cells()}
        return columns.pop() if len(columns) == 1 else None

    def filter_by_selection(self) -> None:
        """Pone en WHERE «columna entre los valores seleccionados»; el texto lo arma la sesión."""
        tab = self.data_panel.current
        if tab is None or tab.stub or not tab.loaded:
            self.notify("Primero carga los datos de la tabla", severity="warning")  # type: ignore[attr-defined]
            return
        session = self.sessions.get(tab.conn_id)  # type: ignore[attr-defined]
        if session is None:
            self.notify("La conexión de esta pestaña ya no está abierta", severity="warning")  # type: ignore[attr-defined]
            return
        col = self._filter_column()
        if col is None:
            self.notify(  # type: ignore[attr-defined]
                f"Filtrar por selección usa una sola columna (hasta {MAX_FILTER_CELLS} celdas)",
                severity="warning",
            )
            return
        # los valores del servidor: lo pendiente aún no existe allí y las filas nuevas tampoco
        rows = [r for r, _ in self._selected_cells() if r < len(tab.rows)]
        if not rows:
            self.notify(  # type: ignore[attr-defined]
                "Las filas nuevas sin enviar no sirven de filtro", severity="warning"
            )
            return
        values = [tab.rows[r][col] for r in rows]
        try:
            column = tab.columns[col]
            where = session.filter_condition(
                column.name, values, base=tab.where, column_type=column.type_name
            )
        except Exception as exc:  # noqa: BLE001
            self.notify(f"No se pudo filtrar: {describe_error(exc)}", severity="error")  # type: ignore[attr-defined]
            return

        def apply() -> None:
            self.data_panel.query_one("#d-where", Input).value = where
            self.on_data_panel_request(DataPanel.Request("apply_filters"))

        if tab.edits.empty:
            apply()
        else:
            self.confirm_discard(tab, apply)  # type: ignore[attr-defined]

    # ---------------------------------------------------------- menú de tabla

    def can_quote(self, session: Session | None, data: NodeData) -> tuple[bool, bool]:
        """(puede vaciar, puede eliminar) según las funciones de citado que ofrezca la sesión."""
        if session is None:
            return False, False
        drop = "drop_view_sql" if data.kind == "view" else "drop_table_sql"
        return hasattr(session, "truncate_table_sql"), hasattr(session, drop)

    async def _table_choice(self, choice: str, data: NodeData) -> bool:
        """Elecciones del menú de tablas, vistas y grupos; `False` si no es una de ellas."""
        session = self.sessions.get(data.conn_id)  # type: ignore[attr-defined]
        if choice == "open_data":
            self.open_table(data.conn_id, data.database, data.name, data.kind == "view")
        elif choice == "count_rows":
            self.count_rows(data)
        elif choice == "view_ddl":
            self.show_ddl(data)
        elif choice == "properties":
            self.show_properties(data)
        elif choice == "copy_qname":
            name = f"{data.database}.{data.name}" if data.database else data.name
            self.copy_to_clipboard(name)  # type: ignore[attr-defined]
        elif choice == "copy_select" and session is not None:
            self._copy_select(session, data)
        elif choice == "export_data":
            self.export_table(data.conn_id, data.database, data.name)
        elif choice == "use_db":
            self.use_database_of(data)
        elif choice in ("truncate", "drop"):
            self.danger(data, choice)
        else:
            return False
        return True

    def _copy_select(self, session: Session, data: NodeData) -> None:
        try:
            sql = session.select_table_sql(data.name, data.database, limit=100)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            self.notify(f"No se pudo generar el SELECT: {describe_error(exc)}", severity="error")  # type: ignore[attr-defined]
            return
        self.copy_to_clipboard(sql)  # type: ignore[attr-defined]

    def use_database_of(self, data: NodeData) -> None:
        session = self.sessions.get(data.conn_id)  # type: ignore[attr-defined]
        if session is None or data.kind != "db" or not data.database:
            return
        name = data.database
        if self._is_pg(data.conn_id) and name == self.database_of(data.conn_id):  # type: ignore[attr-defined]
            self.set_console_database(data.conn_id, name)  # type: ignore[attr-defined]
            self.notify(f"{name} ya es la base activa")  # type: ignore[attr-defined]
            return

        def ok(_: Any) -> None:
            self.current_db[data.conn_id] = name  # type: ignore[attr-defined]
            self.set_console_database(data.conn_id, name)  # type: ignore[attr-defined]
            if self.completion is not None:  # type: ignore[attr-defined]
                self.completion.invalidate(data.conn_id)  # type: ignore[attr-defined]
            self.refresh_status()  # type: ignore[attr-defined]
            self.notify(f"Base activa: {name}")  # type: ignore[attr-defined]

        def switch() -> None:
            self.loads.submit(  # type: ignore[attr-defined]
                data.conn_id,
                ("use", name),
                lambda: session.use_database(name),
                ok,
                lambda e: self.notify(  # type: ignore[attr-defined]
                    f"No se pudo cambiar de base: {describe_error(e)}", severity="error"
                ),
            )

        self.confirm_db_change(data.conn_id, switch)

    def _title_of(self, data: NodeData) -> str:
        return f"{data.database}.{data.name}" if data.database else data.name

    def show_ddl(self, data: NodeData) -> None:
        session = self.sessions.get(data.conn_id)  # type: ignore[attr-defined]
        if session is None:
            return
        title = self._title_of(data)

        def ok(ddl: str) -> None:
            self.push_screen(DdlModal(title, ddl, self.copy_to_clipboard))  # type: ignore[attr-defined]

        self.loads.submit(  # type: ignore[attr-defined]
            data.conn_id,
            ("ddl", data.database, data.name),
            lambda: session.table_ddl(data.name, data.database),  # type: ignore[attr-defined]
            ok,
            lambda e: self.notify(  # type: ignore[attr-defined]
                f"No se pudo obtener el DDL de {title}: {describe_error(e)}", severity="error"
            ),
        )

    def show_properties(self, data: NodeData) -> None:
        session = self.sessions.get(data.conn_id)  # type: ignore[attr-defined]
        if session is None:
            return
        title = self._title_of(data)
        mongo = is_mongo(session.connection.engine)
        tree: ConnectionTree = self.ctree  # type: ignore[attr-defined]
        key = (data.conn_id, data.database, data.name)

        def ok(schema: TableSchema) -> None:
            tree.info_cache[key] = schema
            self.push_screen(PropertiesModal(title, schema, mongo=mongo))  # type: ignore[attr-defined]

        cached = tree.info_cache.get(key)
        if cached is not None:
            ok(cached)
            return
        self.loads.submit(  # type: ignore[attr-defined]
            data.conn_id,
            ("info", key),
            lambda: self._fetch_info(session, data.name, data.database),
            ok,
            lambda e: self.notify(  # type: ignore[attr-defined]
                f"No se pudieron leer las propiedades de {title}: {describe_error(e)}",
                severity="error",
            ),
        )

    # -------------------------------------------------------- contar y peligro

    def count_rows(self, data: NodeData) -> None:
        session = self.sessions.get(data.conn_id)  # type: ignore[attr-defined]
        if session is None or self._busy_warning():  # type: ignore[attr-defined]
            return
        title = self._title_of(data)

        def build() -> Request:
            return Request(session.count_rows_sql(data.name, data.database), Scope.ALL)  # type: ignore[attr-defined]

        def on_cursor(cursor: Any) -> None:
            def ok(page: Any) -> None:
                self._dispose(cursor)  # type: ignore[attr-defined]
                try:
                    n = int(page.rows[0][0])
                except (IndexError, TypeError, ValueError):
                    self.notify(f"No se pudo leer el conteo de {title}", severity="error")  # type: ignore[attr-defined]
                    return
                self.notify(f"{title}: {n} filas")  # type: ignore[attr-defined]
                panel = self.data_panel
                idx = panel.find((data.conn_id, data.database, data.name))
                if idx is not None:
                    panel.tabs[idx].total = n
                    panel.render_rows()

            def fail(exc: BaseException) -> None:
                self._dispose(cursor)  # type: ignore[attr-defined]
                self.notify(f"No se pudo contar {title}: {describe_error(exc)}", severity="error")  # type: ignore[attr-defined]

            self._bg(lambda: cursor.fetch(1), ok, fail, name="count-fetch")  # type: ignore[attr-defined]

        def on_finish(ok: bool, error: str) -> None:
            if not ok and not sink.reported:
                self.notify(f"No se pudo contar {title}: {error}", severity="error", timeout=10)  # type: ignore[attr-defined]

        sink = RunSink("count", on_cursor, on_finish, "contar", "Conteo", "se contó")
        self._launch(data.conn_id, session, build=build, sink=sink)  # type: ignore[attr-defined]

    def danger(self, data: NodeData, which: str) -> None:
        """TRUNCATE o DROP: confirma con un modal propio y luego pasa por plan + run (guard)."""
        session = self.sessions.get(data.conn_id)  # type: ignore[attr-defined]
        can_truncate, can_drop = self.can_quote(session, data)
        if session is None or not (can_truncate if which == "truncate" else can_drop):
            self.notify("pendiente de API de citado", severity="warning")  # type: ignore[attr-defined]
            return
        title = self._title_of(data)
        view = data.kind == "view"
        verb = "Vaciar" if which == "truncate" else ("Eliminar vista" if view else "Eliminar tabla")
        if which == "truncate":
            if is_mongo(session.connection.engine):
                what = f"Se eliminarán todos los documentos de {title}."
            else:
                what = f"Se eliminarán todas las filas de {title}."
        elif view:
            what = f"Se eliminará la vista {title}."
        else:
            what = f"Se eliminará la tabla {title} con todos sus datos."
        if lost := self.pending_warning(data.conn_id, data.name, data.database):
            what = f"{what} {lost}"

        def go(yes: Any) -> None:
            if not yes:
                self.notify(f"{verb} {title} cancelado", severity="warning")  # type: ignore[attr-defined]
                return
            self._run_danger(session, data, which, title, view)

        self.push_screen(  # type: ignore[attr-defined]
            ChoiceModal(
                f"{verb} {title}",
                f"{what} Esta acción no se puede deshacer.\n\n"
                "El guard de la política aún puede pedir otra confirmación o bloquearlo.",
                verb,
                "Cancelar",
                danger=True,
            ),
            go,
        )

    def _run_danger(
        self, session: Session, data: NodeData, which: str, title: str, view: bool
    ) -> None:
        if self._busy_warning():  # type: ignore[attr-defined]
            return
        if which == "truncate":
            maker = session.truncate_table_sql  # type: ignore[attr-defined]
        else:
            maker = session.drop_view_sql if view else session.drop_table_sql  # type: ignore[attr-defined]

        def build() -> Request:
            return Request(maker(data.name, data.database), Scope.ALL)

        def on_finish(ok: bool, error: str) -> None:
            if not ok:
                if not sink.reported:
                    self.notify(  # type: ignore[attr-defined]
                        f"No se pudo ejecutar sobre {title}: {error}", severity="error", timeout=10
                    )
                return
            if which == "truncate":
                self.notify(f"{title} vaciada")  # type: ignore[attr-defined]
                panel = self.data_panel
                idx = panel.find((data.conn_id, data.database, data.name))
                if idx is not None:
                    panel.tabs[idx].total = None
                    panel.tabs[idx].edits.clear()
                    panel.tabs[idx].restored_pending = ""
                    self._load_page(panel.tabs[idx], 0)
            else:
                self.notify(f"{title} eliminada")  # type: ignore[attr-defined]
                self.close_tabs_of(data.conn_id, data.name, data.database)
                self._refresh_parent_db(data)

        sink = RunSink("ddl", None, on_finish, "ejecutar", "Operación", "se ejecutó")
        self._launch(data.conn_id, session, build=build, sink=sink)  # type: ignore[attr-defined]

    def _refresh_parent_db(self, data: NodeData) -> None:
        """Recarga la base (o el esquema en PostgreSQL) que contiene la tabla o vista tocada."""
        tree: ConnectionTree = self.ctree  # type: ignore[attr-defined]
        node = tree.container_node(data.conn_id, data.database, schema=self._is_pg(data.conn_id))
        if node is not None and node.data is not None:
            self.refresh_node(node, node.data)

    # --------------------------------------------------------------- exportar

    def export_table(
        self,
        conn_id: str,
        database: str | None,
        table: str,
        where: str = "",
        order_by: str = "",
    ) -> None:
        """Modal de «Exportar todo» con el SELECT completo (sin límite) de la tabla."""
        session = self.sessions.get(conn_id)  # type: ignore[attr-defined]
        conn = self.connection(conn_id)  # type: ignore[attr-defined]
        if session is None or conn is None:
            self.notify("La conexión no está abierta", severity="warning")  # type: ignore[attr-defined]
            return
        if self._busy_warning():  # type: ignore[attr-defined]
            return
        try:
            sql = session.select_table_sql(  # type: ignore[attr-defined]
                table, database, where=where, order_by=order_by, limit=None, offset=0
            )
        except Exception as exc:  # noqa: BLE001
            self.notify(f"No se pudo generar el SELECT: {describe_error(exc)}", severity="error")  # type: ignore[attr-defined]
            return
        stem = f"{slug(conn.id)}-{slug(table)}-{stamp()}"
        self.push_screen(  # type: ignore[attr-defined]
            ExportAllModal(self.export_dir, stem, sql),  # type: ignore[attr-defined]
            lambda choice: self._export_all_chosen(choice, conn_id, sql),  # type: ignore[attr-defined]
        )

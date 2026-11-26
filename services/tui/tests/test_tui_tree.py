# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del árbol de esquema: grupos, carga perezosa serializada, filtro, recarga de rama.
from __future__ import annotations

from fake_session import FakeFactory
from tdb_contracts import Column, ColumnSchema, ForeignKeySchema, IndexSchema, TableSchema
from tdb_tui import load_queue as LQ
from tdb_tui.schema_tree import ConnectionTree, TreeFilter
from test_tui_mongo import MONGO
from tui_helpers import (
    POLICIES,
    SIZE,
    make_app,
    notices,
    open_conn,
    run,
    settle,
    tree_find,
    wait_for,
    write_config,
)


def labels(node):
    return [c.label.plain for c in node.children]


async def expand_db(app, pilot, name="app"):
    tree = app.query_one(ConnectionTree)
    tree_find(tree, name).expand()
    await settle(app, pilot)
    return tree


def schema_with_keys():
    return TableSchema(
        "orders",
        (
            ColumnSchema("id", "int", False),
            ColumnSchema("user_id", "int"),
            ColumnSchema("total", "decimal(10,2)"),
        ),
        ("id",),
        (IndexSchema("PRIMARY", ("id",), True), IndexSchema("idx_user", ("user_id",))),
        (ForeignKeySchema("fk_user", ("user_id",), "users", ("id",)),),
    )


def test_base_muestra_grupos_tables_y_views_con_contadores(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            app.sessions["loc"].views["app"] = ["v_users"]
            tree = await expand_db(app, pilot)
            db = tree_find(tree, "app")
            assert labels(db) == ["tables (2)", "views (1)"]
            assert [c.label.plain.split()[-1] for c in db.children[0].children] == [
                "users",
                "orders",
            ]
            assert [c.data.kind for c in db.children[1].children] == ["view"]
            assert any("2 tablas en app" in m for m in notices(app))

    run(go())


def test_tabla_se_expande_en_columns_keys_indexes_con_pk_fk_y_tipo(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            app.sessions["loc"].infos["orders"] = schema_with_keys()
            tree = await expand_db(app, pilot)
            orders = tree_find(tree, "orders")
            orders.expand()
            await settle(app, pilot)
            assert labels(orders) == ["columns (3)", "keys (2)", "indexes (2)"]
            cols = [c.label.plain for c in orders.children[0].children]
            icons = app.icon
            assert cols[0].startswith(icons("pk") + " id") and "int" in cols[0]
            assert cols[1].startswith(icons("fk") + " user_id")
            assert cols[2].startswith(icons("col") + " total") and cols[2].endswith("decimal(10,2)")
            keys = [c.label.plain for c in orders.children[1].children]
            assert "PRIMARY KEY" in keys[0] and "fk_user" in keys[1] and "users(id)" in keys[1]
            assert any("3 columnas en orders" in m for m in notices(app))

    run(go())


def test_columnas_atenuadas_usan_el_color_muted_del_tema(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            tree = await expand_db(app, pilot)
            users = tree_find(tree, "users")
            users.expand()
            await settle(app, pilot)
            leaf = users.children[0].children[0].label
            typed = [s for s in leaf.spans if "int" == leaf.plain[s.start : s.end].strip()]
            assert typed and str(typed[0].style) != ""

    run(go())


def test_carga_perezosa_muestra_cargando_y_se_quita_al_terminar(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"meta_delay": 0.15}))
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            tree = app.query_one(ConnectionTree)
            db = tree_find(tree, "app")
            db.expand()
            await wait_for(lambda: "cargando…" in db.label.plain, pilot)
            assert db.data.loading
            await settle(app, pilot, timeout=2)
            assert "cargando" not in db.label.plain and not db.data.loading
            assert labels(db) == ["tables (2)"]

    run(go())


def test_error_de_carga_notifica_colapsa_y_deja_reintentar(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            s.fail_calls["table_info"] = RuntimeError("sin permiso")
            tree = await expand_db(app, pilot)
            users = tree_find(tree, "users")
            users.expand()
            await settle(app, pilot)
            assert any("sin permiso" in m for m in notices(app, "error"))
            assert not users.is_expanded and not users.data.loaded and not users.data.loading
            del s.fail_calls["table_info"]
            users.expand()
            await settle(app, pilot)
            assert users.data.loaded and labels(users)[0].startswith("columns")

    run(go())


def test_expandir_muchos_nodos_a_la_vez_nunca_lanza_dos_cargas(tmp_path):
    async def go():
        app = make_app(
            tmp_path, FakeFactory(session_opts={"strict_busy": True, "meta_delay": 0.02})
        )
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            tree = await expand_db(app, pilot)
            for name in ("users", "orders"):
                tree_find(tree, name).expand()
            tree_find(tree, "other").expand()
            app.ctree.node_at_line(0)
            await settle(app, pilot, timeout=3)
            await wait_for(lambda: tree_find(tree, "orders").data.loaded, pilot, timeout=3)
            assert s.max_concurrent == 1
            assert not notices(app, "error")

    run(go())


def test_session_busy_se_reintenta_sin_marcar_fallo(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            app.loads.retry_delay = 0.01
            s = app.sessions["loc"]
            s.busy_for["table_info"] = 3
            tree = await expand_db(app, pilot)
            users = tree_find(tree, "users")
            users.expand()
            await wait_for(lambda: users.data.loaded, pilot, timeout=3)
            assert app.loads.retries == 3
            assert not notices(app, "error")

    run(go())


def test_filtro_incremental_por_subcadena_y_esc_limpia(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            tree = await expand_db(app, pilot)
            tree.focus()
            await pilot.press("slash")
            box = app.query_one(TreeFilter)
            assert box.display and app.focused is box
            await pilot.press("o", "r", "d")
            await pilot.pause()
            grp = tree_find(tree, "app").children[0]
            assert grp.label.plain == "tables (1/2)" and labels(grp) == [
                f"{app.icon('table')} orders"
            ]
            await pilot.press("backspace", "backspace", "backspace")
            await pilot.pause()
            assert grp.label.plain == "tables (2)"
            await pilot.press("U")
            await pilot.pause()
            assert grp.label.plain == "tables (1/2)"  # sin distinguir mayúsculas
            await pilot.press("escape")
            await pilot.pause()
            assert box.value == "" and not box.display and app.focused is tree
            assert tree_find(tree, "app").children[0].label.plain == "tables (2)"

    run(go())


def test_ctrl_f_tambien_abre_el_filtro_y_no_toca_conexiones_ni_bases(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            tree = await expand_db(app, pilot)
            conn, db = tree.conn_node("loc"), tree_find(tree, "app")
            tree.focus()
            await pilot.press("ctrl+f")
            await pilot.press("z", "z", "z")
            await pilot.pause()
            assert tree.conn_node("loc") is conn and tree_find(tree, "app") is db
            assert db.children[0].label.plain == "tables (0/2)"
            assert not db.children[0].children

    run(go())


def test_filtro_escrito_en_el_editor_no_abre_el_filtro_del_arbol(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.active_editor().focus()
            await pilot.press("slash")
            assert not app.query_one(TreeFilter).display
            assert app.active_editor().text == "/"

    run(go())


def test_recargar_una_tabla_invalida_solo_esa_rama(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            tree = await expand_db(app, pilot)
            for name in ("users", "orders"):
                tree_find(tree, name).expand()
            await settle(app, pilot)
            assert s.calls.count("table_info") == 2 and s.calls.count("list_tables") == 1
            users = tree_find(tree, "users")
            s.columns["users"] = [
                Column("id", "int"),
                Column("email", "text"),
                Column("age", "int"),
            ]
            app.refresh_node(users, users.data)
            await settle(app, pilot)
            assert s.calls.count("table_info") == 3 and s.calls.count("list_tables") == 1
            assert labels(users)[0] == "columns (3)"
            assert tree_find(tree, "orders").data.loaded  # la otra rama sigue intacta
            assert ("loc", "app", "orders") in tree.info_cache

    run(go())


def test_recargar_un_grupo_recarga_su_base(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            tree = await expand_db(app, pilot)
            s.tables["app"].append("extra")
            group = tree_find(tree, "app").children[0]
            app.refresh_node(group, group.data)
            await settle(app, pilot)
            assert tree_find(tree, "extra") is not None and s.calls.count("list_tables") == 2

    run(go())


def test_sabotaje_cargador_concurrente_se_detecta_con_una_sesion_estricta(tmp_path, monkeypatch):
    """Si el cargador deja de serializar, la sesión estricta ve concurrencia (o SessionBusy)."""

    def sin_serializar(self, conn_id):
        lane = self._lane(conn_id)
        for _ in range(len(lane.queue)):
            lane.inflight = False
            LQ.LoadQueue.__dict__["_pump_orig"](self, conn_id)

    monkeypatch.setattr(LQ.LoadQueue, "_pump_orig", LQ.LoadQueue._pump, raising=False)
    monkeypatch.setattr(LQ.LoadQueue, "_pump", sin_serializar)

    async def go():
        app = make_app(
            tmp_path, FakeFactory(session_opts={"strict_busy": True, "meta_delay": 0.03})
        )
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            tree = app.query_one(ConnectionTree)
            tree_find(tree, "app").expand()
            tree_find(tree, "other").expand()
            await pilot.pause()
            await wait_for(lambda: s.max_concurrent > 1 or app.loads.retries, pilot, timeout=3)
            await settle(app, pilot, timeout=3)  # que los workers entreguen antes de cerrar

    run(go())


# ---------------------------------------------------------------- MongoDB


def mongo_app(tmp_path, **opts):
    cfg = write_config(tmp_path / "cfgm", MONGO, POLICIES)
    return make_app(tmp_path, FakeFactory(session_opts=opts), config_path=cfg)


def test_mongo_base_coleccion_campos_e_indices(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mg")
            await wait_for(lambda: app.ctree.conn_node("mg").children, pilot)
            tree = app.ctree
            db = tree.conn_node("mg").children[0]
            db.expand()
            await wait_for(lambda: any("colecciones en" in m for m in notices(app)), pilot)
            assert [c.data.kind for c in db.children] == ["table", "table"]
            coll = db.children[0]
            coll.expand()
            await wait_for(lambda: any("campos en" in m for m in notices(app)), pilot)
            assert labels(coll)[0].startswith("campos (") and labels(coll)[1].startswith("índices")

    run(go())


def test_sesion_sin_table_info_cae_a_describe(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            type(s).table_info_backup = type(s).table_info
            try:
                del type(s).table_info
                tree = await expand_db(app, pilot)
                users = tree_find(tree, "users")
                users.expand()
                await settle(app, pilot)
                assert "describe" in s.calls and labels(users) == ["columns (2)"]
            finally:
                type(s).table_info = type(s).table_info_backup

    run(go())


def test_la_conexion_y_la_base_en_uso_se_marcan_igual_en_cualquier_ambiente(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            tree = app.query_one(ConnectionTree)
            tree.mark_in_use("loc", "other")
            node = tree.conn_node("loc")
            assert node.label.plain.startswith("◉ ")
            assert [c.label.plain for c in node.children if c.label.plain.startswith("● ")] == [
                "● other"
            ]
            tree.mark_in_use("prod", None)  # otra conexión en uso: la anterior vuelve a ●
            assert tree.conn_node("loc").label.plain.startswith("● ")

    run(go())


def test_arbol_sin_barra_horizontal_y_con_nombres_largos_recortados(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await settle(app, pilot)
            tree = app.query_one(ConnectionTree)
            tree.root.add_leaf("n" * 120)
            await settle(app, pilot)
            assert tree.styles.overflow_x == "hidden" and not tree.show_horizontal_scrollbar
            strip = tree.render_line(tree.last_line)
            assert "…" in "".join(segment.text for segment in strip)

    run(go())

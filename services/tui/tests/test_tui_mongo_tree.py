# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# MongoDB en el árbol de la tui: vistas en su grupo y Vaciar/Eliminar con modal de peligro y guard.
from __future__ import annotations

import pytest
from fake_session import FakeFactory
from tdb_contracts import Engine
from tdb_tui import menu as M
from tdb_tui.menu import ContextMenu
from tdb_tui.schema_tree import ConnectionTree
from tdb_tui.screens import ChoiceModal, ConfirmRunModal
from test_tui_mongo import MONGO
from tui_helpers import (
    POLICIES,
    SIZE,
    gate_sample,
    make_app,
    menu_choose_click,
    notices,
    open_conn,
    run,
    settle,
    tree_find,
    wait_for,
    wait_screen,
    write_config,
)

MG = "mg"


def mk(tmp_path):
    cfg = write_config(tmp_path / "cfgm", MONGO, POLICIES)
    return make_app(tmp_path, FakeFactory(), config_path=cfg)


async def ready(app, pilot, views):
    await open_conn(app, pilot, MG)
    app.sessions[MG].views["app"] = list(views)
    tree = app.query_one(ConnectionTree)
    tree_find(tree, "app").expand()
    await settle(app, pilot)
    return tree


async def right_click(app, pilot, tree, name):
    node = tree_find(tree, name)
    await pilot.click(ConnectionTree, offset=(10, node.line), button=3)
    await pilot.pause()
    assert isinstance(app.screen, ContextMenu), name


def labels(node):
    return [c.label.plain for c in node.children]


def test_sin_vistas_las_colecciones_cuelgan_directo_de_la_base(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot, [])
            assert [c.data.kind for c in tree_find(tree, "app").children] == ["table", "table"]
            assert tree_find(tree, "views (1)") is None

    run(go())


def test_con_vistas_salen_los_grupos_collections_y_views_con_nodos_view(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot, ["v_users"])
            s = app.sessions[MG]
            assert any(op == "list_views" for op, _ in s.scopes)
            db = tree_find(tree, "app")
            assert labels(db) == ["collections (2)", "views (1)"]
            view = tree_find(tree, "v_users")
            assert view.data.kind == "view" and view.data.database == "app"
            assert tree_find(tree, "users").data.kind == "table"

    run(go())


def test_el_filtro_no_rompe_los_grupos_de_mongo_con_vistas(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot, ["v_users"])
            assert tree.set_filter("v_") == 1
            assert labels(tree_find(tree, "app")) == ["collections (0/2)", "views (1)"]
            tree.set_filter("")
            assert labels(tree_find(tree, "app")) == ["collections (2)", "views (1)"]

    run(go())


def test_el_menu_de_coleccion_y_vista_mongo_habilita_vaciar_y_eliminar_sin_tooltip():
    for kind in ("table", "view"):
        items = {i.key: i for i in M.tree_items(kind, engine=Engine.MONGODB)}
        assert items["drop"].enabled and items["drop"].tooltip == ""
        if kind == "table":
            assert items["truncate"].enabled and items["truncate"].tooltip == ""
            assert not items["view_ddl"].enabled
    sin_api = {i.key: i for i in M.tree_items("table", engine=Engine.MONGODB, can_truncate=False)}
    assert not sin_api["truncate"].enabled and sin_api["truncate"].tooltip


@pytest.mark.parametrize("name", gate_sample(["users", "v_users"], 2))
def test_el_menu_real_de_mongo_ofrece_los_peligrosos_habilitados(tmp_path, name):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot, ["v_users"])
            await right_click(app, pilot, tree, name)
            keys = {i.key: i.enabled for i in app.screen.items if i.key in ("truncate", "drop")}
            assert keys == ({"truncate": True, "drop": True} if name == "users" else {"drop": True})

    run(go())


def test_vaciar_coleccion_mongo_confirma_y_pasa_por_plan_y_run_con_delete_many(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot, [])
            s = app.sessions[MG]
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "truncate")
            modal = await wait_screen(app, pilot, ChoiceModal)
            assert "todos los documentos de app.users" in str(modal.query_one("#msg").render())
            await pilot.click("#yes")
            modal = await wait_screen(app, pilot, ConfirmRunModal)
            assert "deleteMany" in str(modal.query_one("#list").render())
            await pilot.click("#confirm")
            await wait_for(lambda: "app.users vaciada" in notices(app), pilot)
            assert s.plan_calls[-1].script.endswith(".deleteMany({});")
            assert "TRUNCATE" not in s.plan_calls[-1].script and len(s.run_calls) == 1

    run(go())


def test_eliminar_vista_mongo_usa_drop_view_sql_y_recarga_la_base(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot, ["v_users"])
            s = app.sessions[MG]
            await right_click(app, pilot, tree, "v_users")
            await menu_choose_click(app, pilot, "drop")
            await wait_screen(app, pilot, ChoiceModal)
            await pilot.click("#yes")
            await wait_screen(app, pilot, ConfirmRunModal)
            await pilot.click("#confirm")
            await wait_for(lambda: "app.v_users eliminada" in notices(app), pilot)
            assert "drop_view_sql" in s.calls and "drop_table_sql" not in s.calls
            assert s.plan_calls[-1].script.endswith('getCollection("v_users").drop();')
            assert [op for op, _ in s.scopes].count("list_views") == 2

    run(go())

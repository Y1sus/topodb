# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Árbol PostgreSQL, modales de peligro, vistas en el autocompletado y avisos de cancelación.
from __future__ import annotations

import pytest
from fake_session import FakeFactory, Forced
from tdb_contracts import Action, Engine
from tdb_tui import menu as M
from tdb_tui.autocomplete import SessionCatalog
from tdb_tui.menu import ContextMenu
from tdb_tui.schema_tree import ConnectionTree
from tdb_tui.screens import BlockedModal, ChoiceModal, ConfirmRunModal
from textual.widgets import Button
from tui_helpers import (
    SIZE,
    make_app,
    menu_choose_click,
    notices,
    open_conn,
    run,
    settle,
    settle_data,
    tree_find,
    wait_for,
    wait_screen,
)

PG = "prod"


def mk(tmp_path, **opts):
    return make_app(tmp_path, FakeFactory(session_opts=opts))


def labels(node):
    return [c.label.plain for c in node.children]


async def right_click(app, pilot, tree, node):
    await pilot.click(ConnectionTree, offset=(10, node.line), button=3)
    await pilot.pause()
    assert isinstance(app.screen, ContextMenu)


async def pg_ready(app, pilot, *, schema: str | None = "public"):
    """Conecta la conexión PostgreSQL y expande la base activa (y un esquema si se pide)."""
    await open_conn(app, pilot, PG)
    tree = app.query_one(ConnectionTree)
    tree_find(tree, "ventas").expand()
    await settle(app, pilot)
    if schema:
        tree_find(tree, schema).expand()
        await settle(app, pilot)
    return tree


def keys(menu):
    return [i.key for i in menu.items if not i.separator]


# --------------------------------------------------------------- árbol de PostgreSQL


def test_pg_arbol_bases_esquemas_grupos_y_tablas_con_el_esquema_como_database(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await pg_ready(app, pilot)
            s = app.sessions[PG]
            conn = tree.conn_node(PG)
            assert labels(conn) == ["● ventas", "○ otra"]
            assert [n.data.kind for n in conn.children] == ["db", "db"]
            assert labels(tree_find(tree, "ventas")) == ["public", "facturas"]
            public = tree_find(tree, "public")
            assert public.data.kind == "schema" and public.data.database == "public"
            assert labels(public) == ["tables (2)"]
            assert [c.data.name for c in public.children[0].children] == ["users", "orders"]
            assert all(c.data.database == "public" for c in public.children[0].children)
            # nunca se manda la base como esquema (el bug original devolvía 0 tablas)
            tables_args = {a for op, a in s.scopes if op == "list_tables"}
            assert tables_args == {"public"}
            tree_find(tree, "facturas").expand()
            await settle(app, pilot)
            assert {a for op, a in s.scopes if op == "list_tables"} == {"public", "facturas"}
            assert "ventas" not in {a for _, a in s.scopes}

    run(go())


def test_sabotaje_si_el_arbol_pasara_la_base_como_esquema_la_prueba_lo_detecta(
    tmp_path, monkeypatch
):
    """El sabotaje reproduce el bug: la base como `database=`; el árbol de arriba quedaría vacío."""

    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, PG)
            s = app.sessions[PG]
            real = s.list_tables
            monkeypatch.setattr(s, "list_tables", lambda database=None: real("ventas"))
            tree = app.query_one(ConnectionTree)
            tree_find(tree, "ventas").expand()
            await settle(app, pilot)
            tree_find(tree, "public").expand()
            await settle(app, pilot)
            assert tree_find(tree, "users") is None  # lo que verían sin el arreglo

    run(go())


def test_pg_vistas_en_su_grupo_y_las_tablas_usan_el_esquema(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, PG)
            app.sessions[PG].views["public"] = ["v_users"]
            tree = app.query_one(ConnectionTree)
            tree_find(tree, "ventas").expand()
            await settle(app, pilot)
            tree_find(tree, "public").expand()
            await settle(app, pilot)
            public = tree_find(tree, "public")
            assert labels(public) == ["tables (2)", "views (1)"]
            tree_find(tree, "users").expand()
            await settle(app, pilot)
            tree_find(tree, "v_users").expand()
            await settle(app, pilot)
            s = app.sessions[PG]
            assert {a for op, a in s.scopes if op in ("table_info", "describe")} == {"public"}

    run(go())


def test_pg_base_no_activa_no_se_expande_y_su_menu_ofrece_hacerla_activa(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await pg_ready(app, pilot, schema=None)
            otra = tree_find(tree, "otra")
            assert not otra.allow_expand
            before = app.sessions[PG].calls.count("list_schemas")
            otra.expand()
            await settle(app, pilot)
            assert len(otra.children) == 0
            assert app.sessions[PG].calls.count("list_schemas") == before
            await right_click(app, pilot, tree, otra)
            items = {i.key: i for i in app.screen.items if not i.separator}
            assert items["use_db"].enabled and not items["open"].enabled
            await menu_choose_click(app, pilot, "use_db")
            await wait_for(lambda: labels(tree.conn_node(PG)) == ["○ ventas", "● otra"], pilot)
            s = app.sessions[PG]
            assert s.current_db == "otra" and "Base activa: otra" in notices(app)
            tree_find(tree, "otra").expand()
            await settle(app, pilot)
            assert labels(tree_find(tree, "otra")) == ["public"]
            assert not tree_find(tree, "ventas").allow_expand

    run(go())


def test_pg_la_base_activa_no_ofrece_hacerla_activa_y_avisa_si_se_fuerza(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await pg_ready(app, pilot, schema=None)
            ventas = tree_find(tree, "ventas")
            await right_click(app, pilot, tree, ventas)
            items = {i.key: i for i in app.screen.items if not i.separator}
            assert items["open"].enabled and not items["use_db"].enabled
            await pilot.press("escape")
            app.use_database_of(ventas.data)
            await settle(app, pilot)
            assert "ventas ya es la base activa" in notices(app)
            assert "use_database" not in app.sessions[PG].calls

    run(go())


def test_pg_cambiar_de_base_desde_la_barra_recarga_el_arbol_y_cierra_pestanas(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await pg_ready(app, pilot)
            node = tree_find(tree, "users")
            await pilot.click(ConnectionTree, offset=(10, node.line), times=2)
            await settle_data(app, pilot)
            assert app.data_panel.tabs
            await pilot.press("f4")
            await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
            await menu_choose_click(app, pilot, "otra")
            await wait_for(lambda: labels(tree.conn_node(PG)) == ["○ ventas", "● otra"], pilot)
            assert not app.data_panel.tabs

    run(go())


def test_pg_recargar_un_esquema_solo_recarga_ese_esquema(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await pg_ready(app, pilot)
            s = app.sessions[PG]
            s.tables["public"].append("extra")
            await right_click(app, pilot, tree, tree_find(tree, "public"))
            await menu_choose_click(app, pilot, "refresh")
            await wait_for(lambda: tree_find(tree, "extra") is not None, pilot)
            assert [a for op, a in s.scopes if op == "list_tables"] == ["public", "public"]

    run(go())


def test_pg_menu_de_esquema_y_modelo_de_menus():
    pg = Engine.POSTGRESQL
    assert keys_of(M.tree_items("schema", engine=pg)) == [
        "open",
        "new_console",
        "refresh",
        "copy_name",
    ]
    inactive = {i.key: i for i in M.tree_items("db", engine=pg, active=False)}
    active = {i.key: i for i in M.tree_items("db", engine=pg, active=True)}
    assert not inactive["open"].enabled and inactive["use_db"].enabled
    assert active["open"].enabled and not active["use_db"].enabled
    for engine in (Engine.MYSQL, Engine.MARIADB, Engine.MONGODB):
        for flag in (True, False):
            mysql = {i.key: i for i in M.tree_items("db", engine=engine, active=flag)}
            assert mysql["open"].enabled and mysql["use_db"].enabled


def keys_of(items):
    return [i.key for i in items if not i.separator]


def test_mysql_no_tiene_nivel_de_esquema_ni_llama_a_list_schemas(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            tree = app.query_one(ConnectionTree)
            assert labels(tree.conn_node("loc")) == ["app", "other"]
            tree_find(tree, "app").expand()
            await settle(app, pilot)
            assert labels(tree_find(tree, "app")) == ["tables (2)"]
            assert "list_schemas" not in app.sessions["loc"].calls

    run(go())


@pytest.mark.parametrize("seed", range(6))
def test_propiedad_pg_el_arbol_refleja_cada_esquema_y_solo_pasa_esquemas(tmp_path, seed):
    import random

    rnd = random.Random(seed)  # noqa: S311
    schemas = [f"s{i}" for i in range(rnd.randint(1, 4))]
    tables = {s: [f"{s}_t{j}" for j in range(rnd.randint(0, 4))] for s in schemas}
    views = {s: [f"{s}_v{j}" for j in range(rnd.randint(0, 2))] for s in schemas}

    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, PG)
            s = app.sessions[PG]
            s.schemas["ventas"] = schemas
            s.tables, s.views = tables, views
            tree = app.query_one(ConnectionTree)
            tree_find(tree, "ventas").expand()
            await settle(app, pilot)
            assert labels(tree_find(tree, "ventas")) == schemas
            for name in schemas:
                tree_find(tree, name).expand()
                await settle(app, pilot)
                node = tree_find(tree, name)
                got = {c.data.name: [t.data.name for t in c.children] for c in node.children}
                want = {"tables": tables[name]}
                if views[name]:
                    want["views"] = views[name]
                assert got == want
            used = {a for op, a in s.scopes if op in ("list_tables", "list_views")}
            assert used <= set(schemas) and "ventas" not in used

    run(go())


# ------------------------------------------------------------ Vaciar y Eliminar


async def my_ready(app, pilot):
    await open_conn(app, pilot, "loc")
    app.sessions["loc"].views["app"] = ["v_users"]
    tree = app.query_one(ConnectionTree)
    tree_find(tree, "app").expand()
    await settle(app, pilot)
    return tree


def test_vaciar_muestra_su_modal_de_peligro_y_no_ejecuta_nada_antes_de_confirmar(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await my_ready(app, pilot)
            s = app.sessions["loc"]
            await right_click(app, pilot, tree, tree_find(tree, "users"))
            await menu_choose_click(app, pilot, "truncate")
            modal = await wait_screen(app, pilot, ChoiceModal, "#yes")
            text = str(modal.query_one("#msg").render())
            assert "Se eliminarán todas las filas de app.users." in text
            assert "Esta acción no se puede deshacer" in text
            assert modal.query_one("#yes", Button).variant == "error"
            assert app.focused is modal.query_one("#no", Button)
            assert s.plan_calls == [] and s.run_calls == []  # sabotaje: ejecutar sin confirmar
            await pilot.press("enter")  # Enter sobre el foco por defecto = Cancelar
            await settle(app, pilot)
            assert s.plan_calls == [] and s.run_calls == []
            assert any("cancelado" in m for m in notices(app, "warning"))

    run(go())


def test_eliminar_tabla_y_vista_usan_textos_distintos_y_boton_de_peligro(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await my_ready(app, pilot)
            for name, phrase in (
                ("users", "Se eliminará la tabla app.users con todos sus datos."),
                ("v_users", "Se eliminará la vista app.v_users."),
            ):
                await right_click(app, pilot, tree, tree_find(tree, name))
                await menu_choose_click(app, pilot, "drop")
                modal = await wait_screen(app, pilot, ChoiceModal, "#yes")
                assert phrase in str(modal.query_one("#msg").render())
                assert modal.query_one("#yes", Button).variant == "error"
                await pilot.press("escape")
                await settle(app, pilot)
            assert app.sessions["loc"].plan_calls == []

    run(go())


def test_vaciar_no_aparece_en_vistas_y_el_guard_bloquea_con_su_modal(tmp_path):
    async def go():
        app = mk(tmp_path, forced=Forced(Action.BLOCK, None, "producción"))
        async with app.run_test(size=SIZE) as pilot:
            tree = await my_ready(app, pilot)
            s = app.sessions["loc"]
            await right_click(app, pilot, tree, tree_find(tree, "v_users"))
            assert "truncate" not in keys(app.screen) and "drop" in keys(app.screen)
            await menu_choose_click(app, pilot, "drop")
            await wait_screen(app, pilot, ChoiceModal, "#yes")
            await pilot.click("#yes")
            await wait_screen(app, pilot, BlockedModal)
            assert s.run_calls == [] and s.executed == []
            assert not [m for m in notices(app, "error") if "No se pudo ejecutar" in m]

    run(go())


def test_vaciar_confirmado_pasa_por_el_guard_y_declinarlo_no_repite_el_aviso(tmp_path):
    async def go():
        app = mk(tmp_path, forced=Forced(Action.CONFIRM))
        async with app.run_test(size=SIZE) as pilot:
            tree = await my_ready(app, pilot)
            s = app.sessions["loc"]
            await right_click(app, pilot, tree, tree_find(tree, "users"))
            await menu_choose_click(app, pilot, "truncate")
            await wait_screen(app, pilot, ChoiceModal, "#yes")
            await pilot.click("#yes")
            await wait_screen(app, pilot, ConfirmRunModal)
            assert s.run_calls == []
            await pilot.press("escape")
            await settle(app, pilot)
            assert s.run_calls == []
            assert "Operación cancelada: no se ejecutó nada" in notices(app, "warning")
            assert not [m for m in notices(app, "error") if "No se pudo ejecutar" in m]

    run(go())


def test_pg_eliminar_tabla_recarga_el_esquema_y_usa_su_nombre_calificado(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await pg_ready(app, pilot)
            s = app.sessions[PG]
            await right_click(app, pilot, tree, tree_find(tree, "orders"))
            await menu_choose_click(app, pilot, "drop")
            await wait_screen(app, pilot, ChoiceModal, "#yes")
            s.tables["public"].remove("orders")
            await pilot.click("#yes")
            await wait_screen(app, pilot, ConfirmRunModal)
            assert s.plan_calls[-1].script == 'DROP TABLE "public"."orders"'
            modal = app.screen
            modal.query_one("#typed").value = "production"
            await pilot.pause()
            await pilot.click("#confirm")
            await wait_for(lambda: "public.orders eliminada" in notices(app), pilot)
            await wait_for(lambda: tree_find(tree, "orders") is None, pilot)
            assert tree_find(tree, "users") is not None
            assert [a for op, a in s.scopes if op == "list_tables"] == ["public", "public"]

    run(go())


# ------------------------------------------------------------------ aviso al declinar


def test_declinar_contar_filas_solo_avisa_la_cancelacion(tmp_path):
    async def go():
        app = mk(tmp_path, forced=Forced(Action.CONFIRM))
        async with app.run_test(size=SIZE) as pilot:
            tree = await my_ready(app, pilot)
            await right_click(app, pilot, tree, tree_find(tree, "users"))
            await menu_choose_click(app, pilot, "count_rows")
            await wait_screen(app, pilot, ConfirmRunModal)
            await pilot.press("escape")
            await settle(app, pilot)
            await wait_for(lambda: "Conteo cancelada: no se contó nada" in notices(app), pilot)
            assert notices(app, "error") == []
            assert not [m for m in notices(app) if "No se pudo contar" in m]

    run(go())


def test_declinar_la_carga_de_datos_solo_avisa_la_cancelacion(tmp_path):
    async def go():
        app = mk(tmp_path, forced=Forced(Action.CONFIRM))
        async with app.run_test(size=SIZE) as pilot:
            tree = await my_ready(app, pilot)
            node = tree_find(tree, "users")
            await pilot.click(ConnectionTree, offset=(10, node.line), times=2)
            await wait_screen(app, pilot, ConfirmRunModal)
            await pilot.press("escape")
            await settle(app, pilot)
            await wait_for(lambda: not app.data_panel.current.loading, pilot)
            assert notices(app, "error") == []

    run(go())


def test_un_fallo_real_del_conteo_si_se_avisa_como_error(tmp_path):
    async def go():
        app = mk(tmp_path, fail_on="COUNT")
        async with app.run_test(size=SIZE) as pilot:
            tree = await my_ready(app, pilot)
            app.count_rows(tree_find(tree, "users").data)
            await settle(app, pilot)
            await wait_for(lambda: any("contar" in m.lower() for m in notices(app, "error")), pilot)

    run(go())


# ----------------------------------------------------------------- autocompletado


def test_catalogo_suma_las_vistas_a_las_tablas_en_la_misma_cola(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            s = app.sessions["loc"]
            s.views["app"] = ["v_users", "users"]  # un duplicado no se repite
            jobs: list = []
            cat = SessionCatalog(
                s,
                lambda fn, ok, err: jobs.append((fn, ok, err)),
                lambda: None,
                lambda m: None,
            )
            assert cat.tables("app") == []
            assert len(jobs) == 1  # una sola carga (tablas y vistas juntas)
            fn, ok, _ = jobs[0]
            ok(fn())
            assert cat.tables("app") == ["users", "orders", "v_users"]

    run(go())


def test_catalogo_sin_list_views_o_en_mongo_no_pide_vistas(tmp_path):
    class Bare:
        connection = None

        def list_tables(self, database=None):
            return ["a"]

    class Boom(Bare):
        def list_views(self, database=None):
            raise NotImplementedError

    for sess in (Bare(), Boom()):
        out: list = []
        cat = SessionCatalog(
            sess, lambda fn, ok, err, out=out: out.append(fn()), lambda: None, lambda m: None
        )
        cat.tables(None)
        assert out == [["a"]]

    class Mongo(Bare):
        class connection:  # noqa: N801
            engine = Engine.MONGODB

        def list_views(self, database=None):
            raise AssertionError("MongoDB no tiene vistas SQL")

    out = []
    SessionCatalog(
        Mongo(), lambda fn, ok, err: out.append(fn()), lambda: None, lambda m: None
    ).tables(None)
    assert out == [["a"]]


def test_las_vistas_llegan_al_popup_de_autocompletado_de_tablas(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "loc", "")
            s = app.sessions["loc"]
            s.views["app"] = ["v_users"]
            cat = app.completion.catalog_for("loc")
            cat.tables(None)
            await wait_for(lambda: "v_users" in cat.tables(None), pilot)
            assert ed is not None

    run(go())

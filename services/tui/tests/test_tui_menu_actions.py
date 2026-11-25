# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Acciones de los menús contextuales: editor, resultados y árbol, más helpers de CSV/JSON.
import json

from fake_session import FakeFactory
from tdb_contracts import Column, Connection, Engine
from tdb_tui.history_screen import HistoryScreen
from tdb_tui.menu import ContextMenu
from tdb_tui.model import tab_title
from tdb_tui.widgets import ConnectionTree, SqlEditor
from test_tui_connect import find
from tui_helpers import (
    SIZE,
    make_app,
    menu_choose_click,
    menu_choose_keys,
    notices,
    open_conn,
    run,
    settle,
    wait_screen,
)

COLS = (Column("id", "int"), Column("name", "text"))
ROWS = [(2, "dos"), (1, "uno"), (3, None)]


def test_titulo_de_pestana():
    conn = Connection("c", "Mi conexión", Engine.MYSQL, "h", 1, "u", environment="local")
    assert tab_title(3, conn) == "Consulta 3 [Mi conexión]"
    assert tab_title(3, None) == "Consulta 3"


async def right_click_results(app, pilot):
    app.results.set_result(COLS, list(ROWS), True, None)
    await pilot.pause()
    app.results.table.move_cursor(row=0, column=1)
    await pilot.click("#res-table", offset=(5, 2), button=3)
    await pilot.pause()
    assert isinstance(app.screen, ContextMenu)


def test_menu_resultados_copia_columna_y_como_csv_json(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await right_click_results(app, pilot)
            await menu_choose_click(app, pilot, "copy_column")
            assert app.clipboard == "dos\nuno\n"
            await right_click_results(app, pilot)
            await menu_choose_click(app, pilot, "copy_csv")
            assert app.clipboard.splitlines()[:2] == ["id,name", "2,dos"]
            await right_click_results(app, pilot)
            await menu_choose_keys(app, pilot, "copy_json")
            assert json.loads(app.clipboard)[1] == {"id": 1, "name": "uno"}
            assert any("filas como JSON" in m for m in notices(app))

    run(go())


def test_copiar_como_es_identico_al_archivo_de_exportar_incluso_con_nombres_repetidos(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            cols = (Column("id", "int"), Column("id", "int"), Column("n", "text"))
            rows = [(1, 2, "=SUM(A1)"), (3, None, "x,y")]
            app.results.set_result(cols, rows, False, None)
            await pilot.pause()
            for fmt in ("csv", "json"):
                app.copy_loaded(fmt)
                await settle(app, pilot)
                copied = app.clipboard
                app.export(fmt)
                await settle(app, pilot)
                (exported,) = (tmp_path / "exports").glob(f"*.{fmt}")
                assert copied == exported.read_text(encoding="utf-8")
                exported.unlink()
            data = json.loads(copied)
            assert len(data[0]) == 3 and data[0]["n"] == "=SUM(A1)"

    run(go())


def test_menu_resultados_ordena_ascendente_y_descendente(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await right_click_results(app, pilot)
            app.results.table.move_cursor(row=0, column=0)
            await menu_choose_click(app, pilot, "sort_desc")
            assert [r[0] for r in (app.results.rows[i] for i in app.results.order)] == [3, 2, 1]
            assert any("descendente" in m for m in notices(app))
            await right_click_results(app, pilot)
            app.results.table.move_cursor(row=0, column=0)
            await menu_choose_click(app, pilot, "sort_asc")
            assert [app.results.rows[i][0] for i in app.results.order] == [1, 2, 3]

    run(go())


def test_menu_resultados_siguiente_pagina_y_deshabilitados_sin_filas(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            items = app.menu_model("results")
            by_key = {i.key: i for i in items}
            assert not by_key["copy_cell"].enabled and not by_key["next_page"].enabled
            app.results.set_result(COLS, list(ROWS), True, None)
            by_key = {i.key: i for i in app.menu_model("results")}
            assert by_key["copy_cell"].enabled and by_key["next_page"].enabled
            app.results.set_result(COLS, list(ROWS), False, None)
            assert not {i.key: i for i in app.menu_model("results")}["next_page"].enabled

    run(go())


def test_menu_editor_ejecuta_todo_explain_e_historial(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "loc", "select 1;\nselect 2;")
            s = app.sessions["loc"]
            await pilot.click(SqlEditor, offset=(12, 0), button=3)
            await pilot.pause()
            await menu_choose_click(app, pilot, "execute_all")
            assert len(s.plan_calls) == 1 and s.plan_calls[-1].scope.value == "all"
            ed.move_cursor((0, 3))
            await pilot.click(SqlEditor, offset=(12, 0), button=3)
            await pilot.pause()
            await menu_choose_click(app, pilot, "explain")
            assert any("select 1" in c.script.lower() for c in s.plan_calls[1:])
            await pilot.click(SqlEditor, offset=(12, 0), button=3)
            await pilot.pause()
            await menu_choose_click(app, pilot, "history")
            await wait_screen(app, pilot, HistoryScreen)

    run(go())


def test_menu_editor_exportar_sin_resultados_avisa(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.click(SqlEditor, offset=(12, 0), button=3)
            await pilot.pause()
            await menu_choose_click(app, pilot, "export_csv")
            assert any("No hay resultados que exportar" in m for m in notices(app, "warning"))

    run(go())


async def tree_menu(app, pilot, label):
    tree = app.query_one(ConnectionTree)
    node = find(tree, label)
    await pilot.click(ConnectionTree, offset=(8, node.line), button=3)
    await pilot.pause()
    assert isinstance(app.screen, ContextMenu)
    return tree


def test_menu_arbol_conexion_estados_habilitados(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await tree_menu(app, pilot, "Local MySQL")
            en = {i.key: i.enabled for i in app.screen.items if not i.separator}
            assert en["open"] and not en["disconnect"] and not en["reconnect"]
            assert not en["new_console"] and en["forget"] and en["copy_name"]
            await pilot.press("escape")
            await open_conn(app, pilot, "loc")
            await tree_menu(app, pilot, "Local MySQL")
            en = {i.key: i.enabled for i in app.screen.items if not i.separator}
            assert not en["open"] and en["disconnect"] and en["reconnect"] and en["new_console"]

    run(go())


def test_menu_arbol_desconectar_y_reconectar(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            await tree_menu(app, pilot, "Local MySQL")
            await menu_choose_click(app, pilot, "reconnect")
            assert "Reconectado" in notices(app)
            await tree_menu(app, pilot, "Local MySQL")
            await menu_choose_click(app, pilot, "disconnect")
            assert "loc" not in app.sessions
            assert "Desconectado de Local MySQL" in notices(app)

    run(go())


def test_menu_arbol_recargar_vuelve_a_listar_bases_y_tablas(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            s = app.sessions["loc"]
            tree = app.query_one(ConnectionTree)
            find(tree, "app").expand()
            await settle(app, pilot)
            s.databases.append("nueva")
            await tree_menu(app, pilot, "Local MySQL")
            await menu_choose_click(app, pilot, "refresh")
            assert find(tree, "nueva") is not None
            s.tables["app"].append("extra")
            await tree_menu(app, pilot, "app")
            await menu_choose_click(app, pilot, "refresh")
            assert find(tree, "extra") is not None

    run(go())


def test_menu_arbol_olvidar_contrasena_pide_confirmacion(tmp_path):
    async def go():
        calls = []

        def forget(conn):
            calls.append(conn.id)
            return True

        app = make_app(tmp_path, FakeFactory(), forget_password=forget)
        async with app.run_test(size=SIZE) as pilot:
            await tree_menu(app, pilot, "Prod PG")
            await menu_choose_click(app, pilot, "forget")
            await pilot.pause()
            assert calls == []
            await pilot.click("#yes")
            await settle(app, pilot)
            assert calls == ["prod"]

    run(go())

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del menú contextual de tabla, vista, base y columna, y de sus acciones.
from __future__ import annotations

import pytest
from fake_session import FakeFactory
from tdb_contracts import Engine
from tdb_tui import menu as M
from tdb_tui.app import TdbApp
from tdb_tui.export_screen import ExportAllModal
from tdb_tui.menu import ContextMenu
from tdb_tui.schema_tree import ConnectionTree, NodeData
from tdb_tui.screens import ChoiceModal, ConfirmRunModal
from tdb_tui.table_screens import DdlModal, PropertiesModal, properties_text
from textual.widgets import Input
from tui_helpers import (
    SIZE,
    gate_sample,
    make_app,
    menu_choose_click,
    menu_choose_keys,
    notices,
    open_conn,
    run,
    settle,
    settle_data,
    tree_find,
    wait_for,
    wait_screen,
)


def mk(tmp_path, **opts):
    return make_app(tmp_path, FakeFactory(session_opts=opts))


async def ready(app, pilot):
    await open_conn(app, pilot, "loc")
    app.sessions["loc"].views["app"] = ["v_users"]
    tree = app.query_one(ConnectionTree)
    tree_find(tree, "app").expand()
    await settle(app, pilot)
    return tree


async def right_click(app, pilot, tree, name):
    node = tree_find(tree, name)
    await pilot.click(ConnectionTree, offset=(10, node.line), button=3)
    await pilot.pause()
    assert isinstance(app.screen, ContextMenu), name
    return node


def keys_of(items):
    return [i.key for i in items if not i.separator]


# ------------------------------------------------------------------ modelo


def test_menu_de_tabla_tiene_todo_lo_pedido_en_su_orden():
    items = M.tree_items("table", engine=Engine.MYSQL)
    assert keys_of(items) == [
        "open_data",
        "select100",
        "count_rows",
        "view_ddl",
        "copy_as",
        "export_data",
        "refresh",
        "properties",
        "danger_head",
        "truncate",
        "drop",
    ]
    sub = next(i for i in items if i.key == "copy_as")
    assert keys_of(sub.children) == ["copy_name", "copy_qname", "copy_select"]
    assert next(i for i in items if i.key == "open_data").hint == "enter"
    head = items.index(next(i for i in items if i.key == "danger_head"))
    assert items[head - 1].separator and not items[head].selectable


def test_menu_de_vista_no_tiene_vaciar_y_el_de_base_y_columna_son_los_pedidos():
    view = M.tree_items("view", engine=Engine.MYSQL)
    assert "truncate" not in keys_of(view) and "drop" in keys_of(view)
    assert keys_of(M.tree_items("db")) == ["open", "use_db", "new_console", "refresh", "copy_name"]
    assert keys_of(M.tree_items("column")) == ["copy_name"]
    assert keys_of(M.tree_items("group")) == ["refresh"]


def test_sin_api_de_citado_vaciar_y_eliminar_estan_deshabilitados_con_tooltip():
    items = {i.key: i for i in M.tree_items("table", can_truncate=False, can_drop=False)}
    for key in ("truncate", "drop"):
        assert not items[key].enabled and items[key].tooltip == "pendiente de API de citado"
    assert not items["truncate"].selectable
    ok = {i.key: i for i in M.tree_items("table")}
    assert ok["truncate"].enabled and ok["truncate"].tooltip == ""


def test_en_mongodb_no_hay_ddl_pero_vaciar_y_eliminar_estan_habilitados():
    items = {i.key: i for i in M.tree_items("table", engine=Engine.MONGODB)}
    assert not items["view_ddl"].enabled
    assert items["drop"].enabled and items["truncate"].enabled


def test_menu_items_estatico_expone_las_claves_de_tabla():
    data = NodeData("table", "users", "loc", "app")
    claves = [k for k, _ in TdbApp.menu_items("tree", data, Engine.MYSQL)]
    assert {"open_data", "count_rows", "view_ddl", "copy_qname", "properties"} <= set(claves)


# ------------------------------------------------- todo ítem es alcanzable


@pytest.mark.parametrize("part", [0, 1, 2])
@pytest.mark.parametrize("how", ["clic", "teclado"])
@pytest.mark.parametrize("node", gate_sample(["users", "app", "v_users", "id"], 2))
def test_todo_item_habilitado_se_elige_por_clic_y_por_teclado(
    tmp_path, monkeypatch, node, how, part
):
    chosen: list[str] = []

    async def spy(self, kind, choice, target, data):
        if choice is not None:
            chosen.append(choice)

    monkeypatch.setattr(TdbApp, "_menu_choice", spy)

    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            if node == "id":
                tree_find(tree, "users").expand()
                await settle(app, pilot)
                tree_find(tree, "columns").expand()
                await settle(app, pilot)
            await right_click(app, pilot, tree, node)
            items = app.screen.items
            every = [i.key for i in M.leaves(items) if i.selectable]
            expected = every[part::3]
            await pilot.press("escape")
            await pilot.pause()
            for key in expected:
                await right_click(app, pilot, tree, node)
                pick = menu_choose_click if how == "clic" else menu_choose_keys
                await pick(app, pilot, key)
            assert chosen == expected
            assert part or every  # el menú nunca queda sin ítems elegibles

    run(go())


def test_los_items_deshabilitados_no_se_eligen_y_muestran_tooltip(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            s = app.sessions["loc"]
            type(s).truncate_table_sql_backup = type(s).truncate_table_sql
            del type(s).truncate_table_sql
            try:
                await right_click(app, pilot, tree, "users")
                menu = app.screen
                idx = next(i for i, it in enumerate(menu.items) if it.key == "truncate")
                assert not menu.items[idx].enabled
                await pilot.hover(offset=(menu.root.region.x + 3, menu.root.row_of(idx)))
                await pilot.pause()
                assert menu.root.tooltip == "pendiente de API de citado"
                await pilot.click(offset=(menu.root.region.x + 3, menu.root.row_of(idx)))
                await pilot.pause()
                assert isinstance(app.screen, ContextMenu)  # no se cerró ni ejecutó
                await pilot.press("escape")
            finally:
                type(s).truncate_table_sql = type(s).truncate_table_sql_backup
            assert not any("TRUNCATE" in e for e in s.executed)

    run(go())


# ------------------------------------------------------------------ acciones


def test_contar_filas_notifica_el_numero_y_no_toca_el_panel_de_resultados(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            s = app.sessions["loc"]
            s.count_value = 1234
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "count_rows")
            await wait_for(lambda: any("app.users: 1234 filas" in m for m in notices(app)), pilot)
            assert s.executed[-1] == "SELECT COUNT(*) FROM `app`.`users`"
            assert app.results.rows == [] and app.run_state is None

    run(go())


def test_ver_ddl_abre_modal_de_solo_lectura_con_boton_copiar(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            app.sessions["loc"].ddls["users"] = "CREATE TABLE users (\n  id int\n);"
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "view_ddl")
            modal = await wait_screen(app, pilot, DdlModal)
            area = modal.query_one("#ddl-text")
            assert area.read_only and area.language == "sql" and "CREATE TABLE users" in area.text
            await pilot.click("#copy")
            await settle(app, pilot)
            assert app.clipboard.startswith("CREATE TABLE users")
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, DdlModal)

    run(go())


def test_error_al_pedir_el_ddl_notifica(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            app.sessions["loc"].fail_calls["table_ddl"] = RuntimeError("sin permiso")
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "view_ddl")
            await wait_for(lambda: any("sin permiso" in m for m in notices(app, "error")), pilot)

    run(go())


def test_propiedades_muestra_columnas_claves_e_indices(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "properties")
            modal = await wait_screen(app, pilot, PropertiesModal)
            text = str(modal.query_one("#props").render())
            assert "Columnas (2)" in text and "Clave primaria: id" in text and "PRIMARY" in text
            await pilot.press("escape")

    run(go())


def test_properties_text_cubre_fks_y_valores_por_defecto():
    from tdb_contracts import ColumnSchema, ForeignKeySchema, TableSchema

    schema = TableSchema(
        "o",
        (ColumnSchema("id", "int", False, "0", "auto_increment"), ColumnSchema("u", "int")),
        ("id",),
        (),
        (ForeignKeySchema("fk", ("u",), "users", ("id",), "CASCADE"),),
    )
    text = properties_text(schema)
    assert "auto_increment" in text and "fk  (u) -> users(id)  ON DELETE CASCADE" in text
    assert "Campos (2)" in properties_text(schema, mongo=True)


def test_copiar_nombre_calificado_y_select_usan_la_sesion(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "copy_qname")
            assert app.clipboard == "app.users"
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "copy_select")
            assert app.clipboard == "SELECT * FROM `app`.`users` LIMIT 100"
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "copy_name")
            assert app.clipboard == "users"

    run(go())


def test_exportar_datos_abre_el_modal_con_el_select_completo(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "export_data")
            modal = await wait_screen(app, pilot, ExportAllModal)
            assert modal._sql == "SELECT * FROM `app`.`users`"
            await pilot.press("escape")
            await settle(app, pilot)
            assert any("cancelada" in m for m in notices(app, "warning"))

    run(go())


def test_abrir_datos_desde_el_menu_y_hacer_activa_la_base(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "open_data")
            assert [t.table for t in app.data_panel.tabs] == ["users"]
            await right_click(app, pilot, tree, "other")
            await menu_choose_click(app, pilot, "use_db")
            await wait_for(lambda: "Base activa: other" in notices(app), pilot)
            assert app.sessions["loc"].current_db == "other"

    run(go())


def test_recargar_desde_el_menu_de_grupo_y_de_tabla(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            s = app.sessions["loc"]
            s.tables["app"].append("extra")
            await right_click(app, pilot, tree, "tables")
            await menu_choose_click(app, pilot, "refresh")
            assert tree_find(tree, "extra") is not None

    run(go())


# ------------------------------------------------------------------ peligro


def test_vaciar_pide_confirmacion_y_manda_la_sentencia_por_plan_y_run(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            s = app.sessions["loc"]
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "truncate")
            await wait_screen(app, pilot, ChoiceModal)
            await pilot.click("#no")
            await settle(app, pilot)
            assert s.plan_calls == [] and s.run_calls == []
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "truncate")
            await wait_screen(app, pilot, ChoiceModal)
            await pilot.click("#yes")
            await settle(app, pilot)
            await wait_for(lambda: "app.users vaciada" in notices(app), pilot)
            assert s.plan_calls[-1].script == "TRUNCATE TABLE `app`.`users`"
            assert s.executed[-1] == "TRUNCATE TABLE `app`.`users`" and len(s.run_calls) == 1

    run(go())


def test_eliminar_exige_tecleo_del_guard_y_cierra_pestanas_y_recarga_la_base(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            s = app.sessions["loc"]
            node = tree_find(tree, "users")
            await pilot.click(ConnectionTree, offset=(10, node.line), times=2)
            await settle_data(app, pilot)
            assert app.data_panel.tabs
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "drop")
            await wait_screen(app, pilot, ChoiceModal)
            await pilot.click("#yes")
            modal = await wait_screen(app, pilot, ConfirmRunModal)
            assert "DROP TABLE `app`.`users`" in str(modal.query_one("#list").render())
            modal.query_one("#typed", Input).value = "production"
            await pilot.pause()
            await pilot.click("#confirm")
            await wait_for(lambda: "app.users eliminada" in notices(app), pilot)
            assert not app.data_panel.tabs
            assert s.calls.count("list_tables") == 2  # la base se volvió a listar

    run(go())


def test_si_el_guard_bloquea_el_drop_no_se_ejecuta(tmp_path):
    from fake_session import Forced
    from tdb_contracts import Action

    async def go():
        app = make_app(
            tmp_path, FakeFactory(session_opts={"forced": Forced(Action.BLOCK, None, "no")})
        )
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            s = app.sessions["loc"]
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "drop")
            await wait_screen(app, pilot, ChoiceModal)
            await pilot.click("#yes")
            await settle(app, pilot)
            await pilot.pause()
            assert s.run_calls == []

    run(go())


def test_eliminar_vista_usa_drop_view_sql(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            s = app.sessions["loc"]
            await right_click(app, pilot, tree, "v_users")
            await menu_choose_click(app, pilot, "drop")
            await wait_screen(app, pilot, ChoiceModal)
            await pilot.click("#yes")
            await wait_screen(app, pilot, ConfirmRunModal)
            assert s.plan_calls[-1].script == "DROP VIEW `app`.`v_users`"

    run(go())


def test_exportar_datos_pide_el_select_sin_tope_ni_aviso(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            s = app.sessions["loc"]
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "export_data")
            modal = await wait_screen(app, pilot, ExportAllModal)
            assert s.select_calls[-1] == ("users", "app", "", "", None, 0)
            assert "LIMIT" not in modal._sql.upper()
            assert not notices(app, "warning")
            await pilot.press("escape")

    run(go())


def test_exportar_datos_si_la_sesion_rechaza_el_select_avisa_y_no_abre_el_modal(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            s = app.sessions["loc"]

            def rechaza(*a, **kw):
                raise ValueError("limit inválido")

            s.select_table_sql = rechaza
            await right_click(app, pilot, tree, "users")
            await menu_choose_click(app, pilot, "export_data")
            await settle(app, pilot)
            assert not isinstance(app.screen, ExportAllModal)
            assert any("No se pudo generar el SELECT" in m for m in notices(app, "error"))

    run(go())

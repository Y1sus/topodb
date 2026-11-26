# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del panel de datos de tabla: abrir, filtros, paginación, botones, menús y aislamiento.
from __future__ import annotations

import pytest
from fake_session import FakeFactory, Forced
from tdb_contracts import Action
from tdb_tui import data_model as D
from tdb_tui.data_panel import DataPanel, DataTabBar
from tdb_tui.export_screen import ExportAllModal
from tdb_tui.menu import ContextMenu
from tdb_tui.schema_tree import ConnectionTree
from tdb_tui.screens import BlockedModal, ConfirmRunModal
from textual.widgets import Input
from tui_helpers import (
    SIZE,
    click_when_idle,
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


async def ready(app, pilot, rows=450, **opts):
    """Conecta y expande la base `app` con tablas visibles."""
    await open_conn(app, pilot, "loc")
    tree = app.query_one(ConnectionTree)
    tree_find(tree, "app").expand()
    await settle(app, pilot)
    return tree


async def dbl(app, pilot, tree, name):
    node = tree_find(tree, name)
    await pilot.click(ConnectionTree, offset=(10, node.line), times=2)
    await settle_data(app, pilot)
    await pilot.pause()
    return node


def sess(app):
    return app.sessions["loc"]


def mk(tmp_path, rows=450, **opts):
    return make_app(tmp_path, FakeFactory(session_opts={"rows": rows, **opts}))


# ------------------------------------------------------------------- puro


def test_ventana_de_pagina_pide_una_fila_de_mas_y_calcula_el_offset():
    for size in D.PAGE_SIZES:
        for page in range(6):
            assert D.page_window(page, size) == (size + 1, page * size)
    assert D.page_window(-3, 100) == (101, 0)


def test_ciclo_de_tamanos_y_textos_de_rango():
    seen, size = [], 100
    for _ in range(5):
        seen.append(size)
        size = D.next_size(size)
    assert seen == [100, 200, 500, 1000, 100] and D.next_size(7) == D.DEFAULT_PAGE_SIZE
    assert D.range_text(0, 200, True) == "filas 1-200 (hay más)"
    assert D.range_text(200, 50, False, 250) == "filas 201-250 de 250"
    assert D.range_text(0, 0, False) == "sin filas" and "desde 401" in D.range_text(400, 0, False)


def test_filtros_aceptan_la_palabra_clave_opcional():
    assert D.clean_where("  WHERE id > 5 ") == "id > 5"
    assert (
        D.clean_where("where\nx=1") == "x=1"
        and D.clean_where("whereabouts = 1") == "whereabouts = 1"
    )
    assert D.clean_order("Order  By id DESC") == "id DESC" and D.clean_order("") == ""


def test_la_pagina_con_una_fila_de_mas_marca_has_next_y_la_recorta():
    tab = D.TableTab("c", "d", "t", page_size=3)
    tab.set_page_rows((), [(1,), (2,), (3,), (4,)])
    assert tab.has_next and tab.rows == [(1,), (2,), (3,)]
    tab.set_page_rows((), [(1,), (2,)])
    assert not tab.has_next and len(tab.rows) == 2
    assert tab.key == ("c", "d", "t") and tab.title == "d.t"
    assert tab.primary_key == ()


# -------------------------------------------------------------- abrir y reusar


def test_doble_clic_abre_una_sola_pestana_con_titulo_conexion_y_esquema(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            panel = app.data_panel
            assert not panel.display
            await dbl(app, pilot, tree, "users")
            assert panel.display and [t.title for t in panel.tabs] == ["app.users [Local MySQL]"]
            tab = panel.current
            assert tab.schema is not None and tab.schema.primary_key == ("id",)
            assert (tab.database, tab.table, tab.page, tab.where) == ("app", "users", 0, "")
            assert len(tab.rows) == 200 and tab.has_next
            await dbl(app, pilot, tree, "users")
            assert len(panel.tabs) == 1
            assert any("ya está abierta" in m for m in notices(app))
            assert sess(app).calls.count("table_info") == 1  # cacheado por el árbol
            assert app.focused is panel.grid

    run(go())


def test_enter_en_una_tabla_abre_datos_y_no_la_expande(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            node = tree_find(tree, "orders")
            tree.focus()
            tree.move_cursor(node)
            await pilot.pause()
            await pilot.press("enter")
            await settle_data(app, pilot)
            assert [t.table for t in app.data_panel.tabs] == ["orders"]
            assert not node.is_expanded

    run(go())


def test_un_clic_simple_solo_mueve_el_cursor(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            node = tree_find(tree, "users")
            await pilot.click(ConnectionTree, offset=(10, node.line))
            await settle_data(app, pilot)
            assert tree.cursor_node is node and not app.data_panel.tabs

    run(go())


def test_vista_se_abre_como_pestana_de_datos(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            sess(app).views["app"] = ["v_users"]
            tree = app.query_one(ConnectionTree)
            tree_find(tree, "app").expand()
            await settle_data(app, pilot)
            await dbl(app, pilot, tree, "v_users")
            tab = app.data_panel.current
            assert tab.table == "v_users" and tab.is_view

    run(go())


def test_sabotaje_si_la_pestana_se_duplica_la_comprobacion_lo_detecta(tmp_path, monkeypatch):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            monkeypatch.setattr(DataPanel, "find", lambda self, key: None)
            await dbl(app, pilot, tree, "users")
            await dbl(app, pilot, tree, "users")
            assert (
                len(app.data_panel.tabs) == 2
            )  # con `find` roto hay duplicado: el test real falla

    run(go())


# ------------------------------------------------------------- filtros y SQL


def test_where_y_order_by_se_aplican_con_enter_y_van_a_select_table_sql(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            s = sess(app)
            first = s.select_calls[-1]
            assert first == ("users", "app", "", "", 201, 0)
            panel = app.data_panel
            panel.query_one("#d-where", Input).value = "WHERE id > 5"
            panel.query_one("#d-order", Input).value = "ORDER BY name DESC"
            panel.query_one("#d-where", Input).focus()
            await pilot.press("enter")
            await settle_data(app, pilot)
            assert s.select_calls[-1] == ("users", "app", "id > 5", "name DESC", 201, 0)
            assert "WHERE id > 5 ORDER BY name DESC LIMIT 201" in s.executed[-1]
            assert (panel.current.where, panel.current.order_by) == ("id > 5", "name DESC")

    run(go())


def test_los_filtros_son_por_pestana_y_aplicar_vuelve_a_la_pagina_uno(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            panel = app.data_panel
            await pilot.click("#d-next")
            await settle_data(app, pilot)
            assert panel.current.page == 1
            panel.query_one("#d-where", Input).value = "id < 100"
            panel.query_one("#d-where", Input).focus()
            await pilot.press("enter")
            await settle_data(app, pilot)
            assert panel.current.page == 0
            await dbl(app, pilot, tree, "orders")
            assert panel.query_one("#d-where", Input).value == ""
            panel.activate(0)
            assert panel.query_one("#d-where", Input).value == "id < 100"

    run(go())


def test_filtro_malicioso_con_dos_sentencias_se_rechaza_antes_de_confirmar(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            s = sess(app)
            runs = len(s.run_calls)
            panel = app.data_panel
            panel.query_one("#d-where", Input).value = "1=1; DROP TABLE users"
            panel.query_one("#d-where", Input).focus()
            await pilot.press("enter")
            await settle_data(app, pilot)
            assert not isinstance(app.screen, ConfirmRunModal)
            assert len(s.run_calls) == runs
            assert any("más de una sentencia" in m for m in notices(app, "error"))
            assert not panel.current.loading
            assert panel.current.where == "1=1; DROP TABLE users"  # el usuario puede corregirlo

    run(go())


def test_pagina_fallida_conserva_la_pagina_anterior(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            panel = app.data_panel
            sess(app).fail_on = "OFFSET"
            await pilot.click("#d-next")
            await settle_data(app, pilot)
            assert panel.current.page == 0 and not panel.current.loading
            assert any("No se pudieron cargar los datos" in m for m in notices(app, "error"))

    run(go())


# ---------------------------------------------------------------- paginación


def test_paginacion_recorre_paginas_con_offset_correcto_y_botones_habilitados(tmp_path):
    async def go():
        app = mk(tmp_path, rows=450)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            panel, s = app.data_panel, sess(app)
            tab = panel.current
            assert (len(tab.rows), tab.has_next, panel.query_one("#d-prev").disabled) == (
                200,
                True,
                True,
            )
            await click_when_idle(app, pilot, "#d-next")
            await wait_for(lambda: tab.page == 1 and not tab.loading, pilot, 5)
            await settle_data(app, pilot)
            assert s.select_calls[-1][-2:] == (201, 200) and tab.rows[0][0] == 200
            assert "filas 201-400" in panel.query_one("#d-status").render().plain
            await click_when_idle(app, pilot, "#d-next")
            await wait_for(lambda: tab.page == 2 and not tab.loading, pilot, 5)
            await settle_data(app, pilot)
            assert s.select_calls[-1][-2:] == (201, 400) and len(tab.rows) == 50
            assert not tab.has_next and panel.query_one("#d-next").disabled
            await click_when_idle(app, pilot, "#d-prev")
            await wait_for(lambda: tab.page == 1 and not tab.loading, pilot, 5)
            await settle_data(app, pilot)
            assert tab.page == 1 and tab.rows[0][0] == 200

    run(go())


def test_tamano_de_pagina_cicla_reinicia_la_pagina_y_lo_recuerdan_las_nuevas(tmp_path):
    async def go():
        app = mk(tmp_path, rows=1200)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            panel, s = app.data_panel, sess(app)
            await pilot.click("#d-next")
            await settle_data(app, pilot)
            await pilot.click("#d-size")
            await settle_data(app, pilot)
            tab = panel.current
            assert (tab.page_size, tab.page, len(tab.rows)) == (500, 0, 500)
            assert s.select_calls[-1][-2:] == (501, 0)
            assert str(panel.query_one("#d-size").label) == "500 filas"
            await dbl(app, pilot, tree, "orders")
            assert panel.current.page_size == 500

    run(go())


# ------------------------------------------------------------------- botones


def test_todos_los_botones_del_panel_responden_a_un_clic_real(tmp_path):
    async def go():
        app = mk(tmp_path, rows=450)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            panel, s = app.data_panel, sess(app)
            n = len(s.select_calls)
            await pilot.click("#d-reload")
            await settle_data(app, pilot)
            assert len(s.select_calls) == n + 1
            await pilot.click("#d-next")
            await settle_data(app, pilot)
            assert panel.current.page == 1
            await pilot.click("#d-prev")
            await settle_data(app, pilot)
            assert panel.current.page == 0
            await pilot.click("#d-size")
            await settle_data(app, pilot)
            assert panel.current.page_size == 500
            panel.move_cursor_to(2, 1)
            await pilot.click("#d-copy-cell")
            await settle_data(app, pilot)
            assert app.clipboard == "row2"
            await pilot.click("#d-copy-row")
            await settle_data(app, pilot)
            assert app.clipboard == "2\trow2"
            await pilot.click("#d-export")
            modal = await wait_screen(app, pilot, ExportAllModal)
            assert "SELECT * FROM `app`.`users`" in modal._sql and "LIMIT" not in modal._sql
            await pilot.press("escape")

    run(go())


def test_posiciones_estables_al_cambiar_el_foco_en_el_panel_de_datos(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            panel = app.data_panel
            ids = [
                "#data-tabs",
                "#d-where",
                "#d-order",
                "#d-reload",
                "#d-prev",
                "#d-next",
                "#d-size",
                "#d-copy-cell",
                "#d-copy-row",
                "#d-export",
                "#d-table",
                "#d-status",
            ]
            base = {i: panel.query_one(i).region for i in ids}
            for focus in ("#d-where", "#d-order", "#d-reload", "#d-next", "#d-table", "#d-where"):
                panel.query_one(focus).focus()
                await pilot.pause()
                assert {i: panel.query_one(i).region for i in ids} == base, focus
            for split in ("#split-data", "#split-side"):
                app.query_one(split).focus()
                await pilot.pause()
                assert {i: panel.query_one(i).region for i in ids} == base

    run(go())


def test_cerrar_con_ctrl_w_y_con_la_x_y_ocultar_el_panel(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            await dbl(app, pilot, tree, "orders")
            panel = app.data_panel
            assert [t.table for t in panel.tabs] == ["users", "orders"] and panel.active == 1
            bar = panel.query_one(DataTabBar)
            close_zone = next(z for z in bar.zones if z[3] and z[2] == 1)
            await pilot.click(DataTabBar, offset=(close_zone[0], 0))
            await settle_data(app, pilot)
            assert [t.table for t in panel.tabs] == ["users"]
            panel.grid.focus()
            editors = len(app.editors.query("TabPane"))
            await pilot.press("ctrl+w")
            await settle_data(app, pilot)
            assert not panel.tabs and not panel.display
            assert len(app.editors.query("TabPane")) == editors  # no cerró un editor

    run(go())


def test_clic_en_una_pestana_la_activa_y_el_panel_se_oculta_y_muestra(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=(200, 40)) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            await dbl(app, pilot, tree, "orders")
            panel = app.data_panel
            bar = panel.query_one(DataTabBar)
            first = next(z for z in bar.zones if not z[3] and z[2] == 0)
            await pilot.click(DataTabBar, offset=(first[0] + 2, 0))
            await settle_data(app, pilot)
            assert panel.active == 0
            await pilot.press("ctrl+shift+b")
            await pilot.pause()
            assert not panel.display and not app.query_one("#split-data").display
            await pilot.press("alt+d")
            await pilot.pause()
            assert panel.display and len(panel.tabs) == 2

    run(go())


def test_ocultar_sin_tablas_abiertas_avisa(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            app.action_toggle_data_panel()
            await pilot.pause()
            assert any("No hay tablas abiertas" in m for m in notices(app, "warning"))

    run(go())


def test_el_divisor_del_panel_de_datos_se_arrastra_y_respeta_minimos(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            panel = app.data_panel
            before = panel.size.width
            sp = app.query_one("#split-data")
            await pilot.mouse_down("#split-data")
            await pilot.hover(offset=(sp.region.x - 20, 8))
            await pilot.mouse_up(offset=(sp.region.x - 20, 8))
            await pilot.pause()
            assert panel.size.width > before
            await pilot.mouse_down("#split-data")
            await pilot.hover(offset=(0, 8))
            await pilot.mouse_up(offset=(0, 8))
            await pilot.pause()
            work = app.query_one("#work").size.width
            assert app.query_one("#left").size.width >= 24 and panel.size.width <= work - 25

    run(go())


# ------------------------------------------------- aislamiento y guard


def test_los_datos_de_tabla_no_aparecen_en_el_panel_de_resultados_ni_en_mensajes(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "loc", "select 1;")
            tree = app.query_one(ConnectionTree)
            tree_find(tree, "app").expand()
            await settle_data(app, pilot)
            await dbl(app, pilot, tree, "users")
            assert app.results.rows == [] and app.results.message_lines == []
            assert app.data_panel.current.rows
            ed.focus()
            await pilot.press("f5")
            await settle_data(app, pilot)
            assert len(app.results.rows) == 200 and len(app.data_panel.current.rows) == 200
            assert app.results.source is not None

    run(go())


def test_carga_con_confirmacion_del_guard_muestra_el_modal_y_cancelar_no_ejecuta(tmp_path):
    async def go():
        app = make_app(
            tmp_path,
            FakeFactory(session_opts={"forced": Forced(Action.CONFIRM, None, "tabla grande")}),
        )
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            node = tree_find(tree, "users")
            await pilot.click(ConnectionTree, offset=(10, node.line), times=2)
            await wait_screen(app, pilot, ConfirmRunModal)
            await pilot.click("#cancel")
            await settle_data(app, pilot)
            assert sess(app).run_calls == []
            assert any("cancelada" in m for m in notices(app, "warning"))
            assert not app.data_panel.current.loading

    run(go())


def test_carga_bloqueada_por_la_politica_muestra_el_motivo(tmp_path):
    async def go():
        app = make_app(
            tmp_path, FakeFactory(session_opts={"forced": Forced(Action.BLOCK, None, "no")})
        )
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            node = tree_find(tree, "users")
            await pilot.click(ConnectionTree, offset=(10, node.line), times=2)
            await wait_screen(app, pilot, BlockedModal)
            assert sess(app).run_calls == []

    run(go())


def test_si_el_editor_esta_ejecutando_la_carga_avisa_y_no_se_queda_cargando(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            ed = app.active_editor()
            sess(
                app
            ).pause_at = 1  # la ejecución se sostiene hasta `release`: sin carreras de tiempo
            sess(app).release.clear()
            ed.text = "select 1;"
            ed.focus()
            await pilot.press("f5")
            await wait_for(lambda: app.run_state is not None, pilot)
            node = tree_find(tree, "users")
            await pilot.click(ConnectionTree, offset=(10, node.line), times=2)
            await pilot.pause()
            assert any("Ya hay una ejecución en curso" in m for m in notices(app, "warning"))
            assert not app.data_panel.current.loading
            sess(app).release.set()
            await wait_for(lambda: app.run_state is None, pilot, timeout=10)
            await settle(app, pilot, timeout=5)

    run(go())


def test_menu_de_celdas_copia_y_navega_paginas(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            await pilot.click("#d-table", offset=(5, 3), button=3)
            await pilot.pause()
            assert isinstance(app.screen, ContextMenu)
            keys = [i.key for i in app.screen.items if not i.separator]
            assert keys == [
                "edit_cell",
                "set_null",
                "revert_cell",
                "delete_row",
                "dup_row",
                "copy_cell",
                "copy_row",
                "copy_column",
                "copy_selection",
                "copy_as",
                "copy_sum",
                "copy_format",
                "filter_selection",
                "reload",
                "prev",
                "next",
                "export",
                "close_tab",
            ]
            await menu_choose_click(app, pilot, "copy_row")
            assert app.clipboard.split("\t")[1].startswith("row")
            await pilot.click("#d-table", offset=(5, 3), button=3)
            await pilot.pause()
            await menu_choose_click(app, pilot, "next")
            await settle_data(app, pilot)
            assert app.data_panel.current.page == 1

    run(go())


def test_desconectar_cierra_las_pestanas_de_esa_conexion(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            app.disconnect("loc")
            await settle_data(app, pilot)
            assert not app.data_panel.tabs and not app.data_panel.display

    run(go())


@pytest.mark.parametrize("size", [(60, 20), (200, 60)])
def test_el_panel_cabe_en_los_tamanos_extremos(tmp_path, size):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=size) as pilot:
            tree = await ready(app, pilot)
            node = tree_find(tree, "users")
            tree.focus()
            tree.move_cursor(node)
            await pilot.press("enter")
            await settle_data(app, pilot)
            panel = app.data_panel
            assert panel.display and panel.size.width >= 1 and panel.size.height >= 1
            r = panel.region
            assert r.right <= size[0] and r.bottom <= size[1]
            assert app.query_one("#left").size.width >= 1

    run(go())


def test_filtro_que_la_sesion_rechaza_con_valueerror_se_avisa_sin_quedar_cargando(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            tree = await ready(app, pilot)
            await dbl(app, pilot, tree, "users")
            s = sess(app)
            real = s.select_table_sql

            def estricta(*a, where="", **kw):
                if where:
                    raise ValueError("where no se pudo aislar como una sola sentencia de lectura")
                return real(*a, where=where, **kw)

            s.select_table_sql = estricta
            panel = app.data_panel
            panel.query_one("#d-where", Input).value = "a; b"
            panel.query_one("#d-where", Input).focus()
            await pilot.press("enter")
            await settle_data(app, pilot)
            assert any("no se pudo aislar" in m for m in notices(app, "error"))
            assert not panel.current.loading and app.run_state is None
            assert len(panel.current.rows) == 200  # conserva lo anterior

    run(go())


def test_clic_en_las_marcas_alcanza_las_pestanas_que_no_caben(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=(140, 40)) as pilot:
            await ready(app, pilot)
            for i in range(9):
                app.open_table("loc", "app", f"tabla_larga_{i}", False)
                await settle_data(app, pilot)
            panel = app.data_panel
            bar = panel.query_one(DataTabBar)
            seen = {panel.active}
            for mark in ("‹", "›"):
                for _ in range(len(panel.tabs)):
                    await pilot.pause()
                    line = bar.render().plain.split("\n")[0]
                    if mark not in line:
                        break
                    before = panel.active
                    await pilot.click(DataTabBar, offset=(line.index(mark), 0))
                    await settle_data(app, pilot)
                    assert panel.active != before
                    seen.add(panel.active)
                assert mark not in bar.render().plain.split("\n")[0]
            assert {0, len(panel.tabs) - 1} <= seen

    run(go())

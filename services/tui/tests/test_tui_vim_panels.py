# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modo vim fuera del editor (árbol y cuadrículas), foco visible, salto entre paneles y árbol oculto.
from __future__ import annotations

import pytest
from fake_session import FakeFactory
from tdb_contracts import ColumnSchema, TableSchema
from tdb_tui import layout as L
from tdb_tui.grid_edit import CellEditor
from tdb_tui.layout import Splitter
from tdb_tui.menu import ContextMenu
from tdb_tui.schema_tree import ConnectionTree, TreeFilter
from tdb_tui.theme import CATPPUCCIN, contrast
from tdb_tui.vim_nav import NavKeys
from tdb_tui.widgets import SqlEditor
from textual.color import Color
from textual.widgets import DataTable, TabbedContent, Tabs
from tui_helpers import (
    SIZE,
    gate_sample,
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
    write_config,
)

SCHEMA = TableSchema(
    "users", (ColumnSchema("id", "int", False), ColumnSchema("name", "text")), ("id",)
)
PANELS = ("#sidebar", "#editors SqlEditor", "#results", "#data-panel")


def app_in(tmp_path, mode: str, rows: int = 30):
    cfg = write_config(tmp_path / "cfg")
    (cfg / "theme.toml").write_text(f'[editor]\nmode = "{mode}"\n', encoding="utf-8")
    return make_app(tmp_path, FakeFactory(session_opts={"rows": rows}), config_path=cfg)


async def tables_loaded(app, pilot):
    await open_conn(app, pilot, "loc", "select * from t;")
    tree = app.query_one(ConnectionTree)
    tree_find(tree, "app").expand()
    await settle(app, pilot)
    return tree


async def with_data(app, pilot):
    tree = await tables_loaded(app, pilot)
    app.sessions["loc"].infos["users"] = SCHEMA
    tree.post_message(ConnectionTree.OpenTable(tree_find(tree, "users")))
    await wait_for(lambda: app.data_panel.tabs, pilot)
    await settle_data(app, pilot)
    await pilot.pause()
    return app.data_panel


def on(tree) -> str:
    return tree.cursor_node.data.name


# ------------------------------------------------------------------- puro


def test_contadores_y_teclas_dobles():
    keys = NavKeys(("g", "d"))
    assert keys.feed("5") is None and keys.feed("j") == ("j", 5)
    assert keys.feed("1") is None and keys.feed("0") is None and keys.feed("G") == ("G", 10)
    assert keys.feed("0") == ("0", None)  # sin contador, 0 es «primera columna»
    assert keys.feed("g") is None and keys.feed("g") == ("gg", None)
    assert keys.feed("d") is None and keys.feed("j") == ("", None)  # dj se cancela
    assert keys.feed("j") == ("j", None)


# ------------------------------------------------------------------- árbol


def test_arbol_vim_navega_sin_buscar_y_alt_v_aplica_al_instante(tmp_path):
    async def go():
        app = app_in(tmp_path, "vim")
        async with app.run_test(size=SIZE) as pilot:
            tree = await tables_loaded(app, pilot)
            box = app.query_one(TreeFilter)
            tree.focus()
            tree.move_cursor(tree_find(tree, "app"))
            await pilot.press("x", "z", "q")
            assert not box.display and box.value == "" and app.focused is tree
            await pilot.press("l")  # ya expandida: entra al primer hijo
            assert on(tree) == "tables"
            await pilot.press("j")
            assert on(tree) == "users"
            await pilot.press("j")
            assert on(tree) == "orders"
            await pilot.press("k", "h")  # en una tabla colapsada, h sube al padre
            assert on(tree) == "tables"
            await pilot.press("h")
            assert not tree.cursor_node.is_expanded
            await pilot.press("l")
            assert tree.cursor_node.is_expanded
            await pilot.press("G")
            assert tree.cursor_line == tree.last_line
            await pilot.press("g", "g")
            assert tree.cursor_line == 0
            await pilot.press("3", "j")
            assert tree.cursor_line == 3
            await pilot.press("ctrl+u")
            assert tree.cursor_line == 0
            await pilot.press("ctrl+d")
            assert tree.cursor_line == tree.last_line
            tree.move_cursor(tree_find(tree, "users"))
            await pilot.press("o")
            await settle_data(app, pilot)
            assert [t.table for t in app.data_panel.tabs] == ["users"]
            await pilot.press("alt+v")
            await settle(app, pilot)
            tree.focus()
            await pilot.pause()
            await pilot.press("u")
            await pilot.pause()
            assert box.display and box.value == "u"  # modo normal: escribir busca

    run(go())


def test_arbol_vim_busca_con_barra_n_recorre_y_esc_cierra(tmp_path):
    async def go():
        app = app_in(tmp_path, "vim")
        async with app.run_test(size=SIZE) as pilot:
            tree = await tables_loaded(app, pilot)
            box = app.query_one(TreeFilter)
            tree.focus()
            await pilot.press("n")
            assert any("/ abre la búsqueda" in m for m in notices(app, "warning"))
            await pilot.press("slash", "r", "s")  # users, orders
            await settle(app, pilot)
            assert box.display and box.value == "rs"
            await pilot.press("alt+l")  # en el buscador sigue cargando la base, no salta
            assert app.focused is box
            await pilot.press("enter")
            await settle(app, pilot)
            assert app.focused is tree and tree.filter_text == "rs" and not app.data_panel.tabs
            assert on(tree) == "users"
            await pilot.press("n")
            assert on(tree) == "orders"
            await pilot.press("n")
            assert on(tree) == "users"  # circular
            await pilot.press("N")
            assert on(tree) == "orders"
            await pilot.press("escape")
            await settle(app, pilot)
            assert not box.display and tree.filter_text == "" and app.focused is tree
            await pilot.press("ctrl+f")
            await pilot.pause()
            assert box.display and app.focused is box

    run(go())


# ------------------------------------------------------------------- foco


def snapshot(app):
    return {s: app.query_one(s).region for s in (*PANELS, "#tree", "#d-table", "#res-table")}


@pytest.mark.parametrize("mode", gate_sample(["vim", "normal"], 1))
def test_el_panel_enfocado_se_nota_y_nada_se_mueve(tmp_path, mode):
    async def go():
        app = app_in(tmp_path, mode)
        async with app.run_test(size=SIZE) as pilot:
            panel = await with_data(app, pilot)
            await pilot.press("f5")
            await settle_data(app, pilot)
            base = snapshot(app)
            cases = (
                ("#tree", "#sidebar", "Árbol"),
                ("#editors SqlEditor", "#editors SqlEditor", "Editor"),
                ("#res-table", "#results", "Resultados"),
                ("#d-table", "#data-panel", "Datos · cuadrícula"),
                ("#d-where", "#data-panel", "Datos · filtros"),
                ("#d-reload", "#data-panel", "Datos · botones"),
            )
            for target, boxed, title in cases:
                app.query_one(target).focus()
                await settle(app, pilot)
                kinds = {s: app.query_one(s).styles.border_top[0] for s in PANELS}
                assert set(kinds.values()) == {"round"}, target  # borde fino siempre
                edges = {s: app.query_one(s).styles.border_top[1] for s in PANELS}
                assert all(edges[boxed] != c for s, c in edges.items() if s != boxed), target
                heads = {s: str(app.query_one(s).border_title) for s in PANELS}
                assert heads[boxed].startswith(f"▌ {title}"), heads
                assert [h.startswith("▌") for h in heads.values()].count(True) == 1, heads
                colors = {s: app.query_one(s).styles.border_title_color for s in PANELS}
                assert all(colors[boxed] != c for s, c in colors.items() if s != boxed)
                assert snapshot(app) == base, target
            app.results.query_one("#res-tabs").active = "msg-pane"
            app.query_one("#msglog").focus()
            await settle(app, pilot)
            assert str(app.results.border_title).startswith("▌ Mensajes")
            grid_cursor = panel.grid.get_component_styles("datatable--cursor").background
            panel.grid.focus()
            await settle(app, pilot)
            assert panel.grid.get_component_styles("datatable--cursor").background != grid_cursor

    run(go())


@pytest.mark.parametrize("mode", gate_sample(["normal", "vim"], 1))
def test_alt_hjkl_salta_entre_paneles_y_ignora_el_arbol_oculto(tmp_path, mode):
    async def go():
        app = app_in(tmp_path, mode)
        async with app.run_test(size=SIZE) as pilot:
            panel = await with_data(app, pilot)
            ed = app.active_editor()
            results = app.query_one("#res-table", DataTable)
            tree = app.query_one(ConnectionTree)
            ed.focus()
            await settle(app, pilot)

            async def go_to(key, widget):
                await pilot.press(key)
                await settle(app, pilot)
                assert app.focused is widget, (key, app.focused)

            await go_to("alt+j", results)
            await go_to("alt+h", tree)
            await go_to("alt+l", results)  # vuelve al último usado de los vecinos
            await go_to("alt+k", ed)
            await go_to("alt+l", panel.grid)
            await go_to("alt+k", app.query_one("#d-where"))
            await go_to("alt+j", panel.grid)
            await go_to("alt+h", ed)
            assert ed.text == "select * from t;"
            await pilot.press("ctrl+b")
            await settle(app, pilot)
            await go_to("alt+h", ed)  # no hay panel a la izquierda

    run(go())


def cell(app, x: int, y: int):
    at_x = 0
    for seg in app.screen._compositor.render_strips()[y]:
        at_x += seg.cell_length
        if at_x > x:
            return seg.style
    raise AssertionError((x, y))


def ratio(style) -> float:
    def color(c):
        return Color(*c.get_truecolor())

    return contrast(color(style.color), color(style.bgcolor))


@pytest.mark.parametrize("theme", gate_sample(["catppuccin-latte", *CATPPUCCIN[:3]], 1))
def test_cabeceras_e_iconos_cumplen_contraste_en_pantalla(tmp_path, theme):
    async def go():
        app = app_in(tmp_path, "vim")
        async with app.run_test(size=SIZE) as pilot:
            app.theme = theme
            await with_data(app, pilot)
            await open_conn(app, pilot, "prod")
            for target in ("#tree", "#editors SqlEditor", "#res-table", "#d-table"):
                app.query_one(target).focus()
                await settle(app, pilot)
                for selector, word in zip(PANELS, ("Árbol", "Editor", "Res", "Datos"), strict=True):
                    y = app.query_one(selector).region.y
                    row = "".join(s.text for s in app.screen._compositor.render_strips()[y])
                    x = row.index(word, app.query_one(selector).region.x)
                    assert ratio(cell(app, x, y)) >= 4.5, (theme, target, word)
                side = app.query_one("#sidebar")
                icon_at = glyph_x(app, side, "⇤")
                assert ratio(cell(app, icon_at, side.region.y)) >= 4.5, (theme, target)
            await pilot.press("ctrl+b")
            await settle(app, pilot)
            rail = app.query_one("#side-rail")
            assert ratio(cell(app, 0, rail.region.y)) >= 4.5, theme

    run(go())


# ------------------------------------------------------------------- cuadrículas


async def at(pilot, table, *keys):
    await pilot.press(*keys)
    return table.cursor_row, table.cursor_column


def test_resultados_vim_navega_copia_ordena_y_avisa_solo_lectura(tmp_path):
    async def go():
        app = app_in(tmp_path, "vim")
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc", "select * from t;")
            await pilot.press("f5")
            await settle(app, pilot)
            table = app.results.table
            table.focus()
            await pilot.pause()
            last = table.row_count - 1
            assert await at(pilot, table, "j", "j", "l") == (2, 1)
            assert await at(pilot, table, "k", "h") == (1, 0)
            assert await at(pilot, table, "G") == (last, 0)
            assert await at(pilot, table, "g", "g") == (0, 0)
            assert await at(pilot, table, "$") == (0, 1)
            assert await at(pilot, table, "0") == (0, 0)
            assert await at(pilot, table, "$", "^") == (0, 0)
            assert await at(pilot, table, "1", "2", "j") == (12, 0)
            down = (await at(pilot, table, "ctrl+d"))[0]
            assert down > 12 and (await at(pilot, table, "ctrl+u"))[0] == 12
            await at(pilot, table, "g", "g", "j", "l", "y")
            assert app.clipboard == "row1"
            await pilot.press("y")
            assert app.clipboard == "1\trow1"
            await pilot.press("o")
            assert app.results.sort_col is None
            for key in gate_sample(["i", "a", "enter", "u"], 1):
                await pilot.press(key)
            assert any("solo lectura" in m for m in notices(app, "warning"))
            await pilot.press("s")
            await pilot.pause()
            assert app.results.sort_col == 1

    run(go())


def test_grid_de_datos_vim_edita_deshace_borra_e_inserta(tmp_path):
    async def go():
        app = app_in(tmp_path, "vim", rows=5)
        async with app.run_test(size=SIZE) as pilot:
            panel = await with_data(app, pilot)
            grid, tab = panel.grid, panel.current
            grid.focus()
            await pilot.pause()
            assert await at(pilot, grid, "j", "l") == (1, 1)
            assert await at(pilot, grid, "G", "g", "g", "j") == (1, 1)
            await pilot.press("i")
            await pilot.pause()
            editor = panel.query_one(CellEditor)
            assert editor.display and editor.has_focus
            assert editor.region.y == grid.region.y + 1 + 1  # sobre la celda, con el borde
            assert editor.region.x > grid.region.x
            await pilot.press("end", "h", "j", "d", "d", "o")
            assert editor.value.endswith("hjddo") and tab.edits.empty
            await pilot.press("escape")
            await pilot.pause()
            assert not panel.editing and tab.edits.empty and grid.has_focus
            await pilot.press("a")
            await pilot.pause()
            editor.value = "nuevo"
            await pilot.press("enter")
            await pilot.pause()
            assert tab.edits.updates[1] == {"name": "nuevo"}
            await pilot.press("u")
            await pilot.pause()
            assert tab.edits.empty
            await pilot.press("d", "d")
            await pilot.pause()
            assert tab.edits.deletes == {1}
            await pilot.press("o")
            await pilot.pause()
            assert len(tab.edits.inserts) == 1 and grid.cursor_row == tab.view_rows - 1
            await pilot.press("g", "g", "y")
            assert app.clipboard == "0"

    run(go())


def test_modo_normal_no_intercepta_las_letras(tmp_path):
    async def go():
        app = app_in(tmp_path, "normal", rows=5)
        async with app.run_test(size=SIZE) as pilot:
            panel = await with_data(app, pilot)
            tab = panel.current
            panel.grid.focus()
            await pilot.pause()
            await pilot.press("j", "l", "d", "d", "o", "i")
            await pilot.pause()
            assert panel.grid.cursor_coordinate == (0, 0) and tab.edits.empty and not panel.editing
            await pilot.press("f5")
            await settle_data(app, pilot)
            table = app.results.table
            table.focus()
            await pilot.pause()
            assert await at(pilot, table, "j", "l", "G") == (0, 0)
            await pilot.press("o")
            await pilot.pause()
            assert app.results.sort_col == 0

    run(go())


# ------------------------------------------------------------------- árbol oculto


def glyph_x(app, widget, glyph: str) -> int:
    strip = app.screen._compositor.render_strips()[widget.region.y]
    return "".join(seg.text for seg in strip).index(glyph)


def test_ocultar_con_clic_mostrar_con_la_tira_foco_tamanos_y_persistencia(tmp_path):
    async def go():
        app = app_in(tmp_path, "vim", rows=5)
        async with app.run_test(size=SIZE) as pilot:
            await with_data(app, pilot)
            side, rail = app.query_one("#sidebar"), app.query_one("#side-rail")
            tree = app.query_one(ConnectionTree)
            tree.focus()
            await settle(app, pilot)
            assert not rail.display
            data_w = app.data_panel.region.width
            results_h = app.query_one("#results").region.height
            x = glyph_x(app, side, "⇤")
            await pilot.hover(offset=(x, side.region.y))
            assert side.tooltip == "Ocultar árbol (ctrl+b)"
            await pilot.hover("#results", offset=(5, 3))
            await pilot.pause()
            assert side.tooltip is None
            await pilot.hover(offset=(x, side.region.y))
            await pilot.hover(ConnectionTree, offset=(3, 3))
            await pilot.pause()
            assert side.tooltip is None
            await pilot.click(offset=(x, side.region.y))
            await settle(app, pilot)
            assert not side.display and rail.display and rail.region.width == 1
            assert app.focused is app.active_editor()
            assert app.data_panel.region.width == data_w
            assert app.query_one("#results").region.height == results_h
            assert rail.tooltip == "Mostrar árbol (ctrl+b)"
            tree.focus()  # nada puede dejar el foco en un widget oculto
            await settle(app, pilot)
            assert app.focused is app.active_editor()
            assert glyph_x(app, rail, "⇥") == 0
        state, error = L.load_layout(tmp_path / "state" / "layout.toml")
        assert error is None and state.sidebar_hidden
        again = app_in(tmp_path, "vim", rows=5)
        async with again.run_test(size=SIZE) as pilot:
            await settle(again, pilot)
            assert not again.query_one("#sidebar").display
            assert again.focused is again.active_editor()
            assert again.query_one("#side-rail").tooltip == "Mostrar árbol (ctrl+b)"
            await pilot.click("#side-rail")
            await settle(again, pilot)
            assert again.query_one("#sidebar").display and again.focused is again.ctree
            assert not again.query_one("#side-rail").display
        assert not L.load_layout(tmp_path / "state" / "layout.toml")[0].sidebar_hidden

    run(go())


def test_menu_del_arbol_oculta_y_el_foco_en_resultados_se_queda(tmp_path):
    async def go():
        app = app_in(tmp_path, "normal")
        async with app.run_test(size=SIZE) as pilot:
            tree = app.query_one(ConnectionTree)
            await pilot.click(ConnectionTree, offset=(5, tree.region.height - 1), button=3)
            menu = await wait_screen(app, pilot, ContextMenu)
            item = next(i for i in menu.items if i.key == "hide_tree")
            assert item.label == "⇤ Ocultar árbol" and item.hint == "ctrl+b"
            await menu_choose_click(app, pilot, "hide_tree")
            assert not app.query_one("#sidebar").display
            assert app.focused is app.active_editor()  # oculto desde un modal: nada colgado
            await pilot.press("ctrl+b")
            await settle(app, pilot)
            assert app.focused is tree
            app.results.table.focus()
            await settle(app, pilot)
            await pilot.press("ctrl+b")
            await settle(app, pilot)
            assert app.focused is app.results.table

    run(go())


def test_tab_salta_de_panel_en_panel_sin_paradas_intermedias(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_data(app, pilot)
            app.query_one("#tree").focus()
            await pilot.pause()
            for step in (app.action_focus_next, app.action_focus_previous):
                for _ in range(16):
                    step()
                    assert not isinstance(app.focused, (Splitter, Tabs)), app.focused
            app.query_one("#tree").focus()
            await settle(app, pilot)
            app.action_focus_next()
            assert isinstance(app.focused, SqlEditor)  # del árbol al texto, directo
            app.action_focus_previous()
            assert app.focused.id == "tree"
            splitter = app.query(Splitter).first()
            splitter.focus()  # con el ratón sigue siendo enfocable para moverlo con flechas
            await pilot.pause()
            assert app.focused is splitter

    run(go())


def test_ctrl_avpag_alterna_resultados_y_mensajes_con_el_foco_ahi(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            tabs = app.results.query_one("#res-tabs", TabbedContent)
            app.query_one("#res-table").focus()
            await pilot.pause()
            for pane, target in (("msg-pane", "msglog"), ("res-pane", "res-table")):
                await pilot.press("alt+ctrl+right")
                await settle(app, pilot)
                assert tabs.active == pane
                assert app.focused.id == target

    run(go())

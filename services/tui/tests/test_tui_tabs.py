# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pestañas visibles: etiqueta con icono, ambiente y modificada, cierre con clic, atajos y desborde.
from __future__ import annotations

from fake_session import FakeFactory
from tdb_tui import theme as T
from tdb_tui.data_panel import DataTabBar
from tdb_tui.schema_tree import ConnectionTree
from tdb_tui.tab_label import TabInfo, tab_label
from textual.theme import BUILTIN_THEMES
from tui_helpers import (
    SIZE,
    gate_sample,
    make_app,
    open_conn,
    run,
    settle,
    settle_data,
    tree_find,
    wait_for,
)


def tab_of(app, n=1):
    return app.editors.get_tab(f"tab-{n}")


def test_etiqueta_lleva_icono_modificada_y_cierre_con_el_color_del_ambiente():
    info = TabInfo("Consulta 1", ">", "my", "production", ("#aa0000", "#ffffff"), True)
    label = tab_label(info, "x", "dim")
    assert label.plain == "> Consulta 1 ● x"  # sin insignia de ambiente ni motor: ya salen arriba
    assert any("#aa0000" in str(sp.style) for sp in label.spans)  # toda la pestaña del color
    assert tab_label(TabInfo("a"), "x", "dim").plain == "a x"


def test_contraste_de_pestanas_en_los_cuatro_temas():
    for name in gate_sample(T.CATPPUCCIN, 2):
        pal = T.palette_of(T.canonical_theme(BUILTIN_THEMES[name]))
        assert T.contrast(pal.text, pal.panel) >= T.MIN_CONTRAST  # activa
        assert T.contrast(pal.text, pal.surface) >= T.MIN_CONTRAST  # inactivas
        for raw in ("#00aa00", "#ff0000", None):
            bg, fg = T.env_badge(raw, "warn", pal)
            assert T.contrast(T.Color.parse(fg), T.Color.parse(bg)) >= T.MIN_CONTRAST
            assert T.contrast(T.Color.parse(T.env_text(raw, "warn", pal)), pal.panel) >= 4.5


def test_modificada_aparece_al_escribir_y_se_apaga_al_ejecutar(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "loc")
            assert "●" not in tab_of(app).label.plain
            ed.text = "select 1;"
            await settle(app, pilot)
            assert "●" in tab_of(app).label.plain
            ed.focus()
            await pilot.press("f5")
            await settle(app, pilot)
            await wait_for(lambda: "●" not in tab_of(app).label.plain, pilot)

    run(go())


def test_clic_en_la_x_cierra_esa_pestana_y_no_la_activa(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await app.action_new_tab()
            await settle(app, pilot)
            assert app.editors.active == "tab-2"
            first = tab_of(app, 1)
            await pilot.click(first, offset=(first.region.width - 3, 0))
            await wait_for(lambda: app.editors.tab_count == 1, pilot)
            assert [p.id for p in app.editors.query("TabPane")] == ["tab-2"]

    run(go())


def test_ctrl_pagedown_y_pageup_recorren_editores_y_pestanas_de_datos(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=(200, 40)) as pilot:
            await app.action_new_tab()
            await settle(app, pilot)
            await pilot.press("alt+ctrl+right")
            await pilot.pause()
            assert app.editors.active == "tab-1"  # circular: de la última a la primera
            await pilot.press("alt+ctrl+left")
            await pilot.pause()
            assert app.editors.active == "tab-2"
            await open_conn(app, pilot, "loc")
            tree = app.query_one(ConnectionTree)
            tree_find(tree, "app").expand()
            await settle(app, pilot)
            for name in ("users", "orders"):
                await pilot.click(ConnectionTree, offset=(10, tree_find(tree, name).line), times=2)
                await settle_data(app, pilot)
            panel = app.data_panel
            panel.grid.focus()
            assert panel.active == 1
            await pilot.press("alt+ctrl+right")
            assert panel.active == 0
            await pilot.press("alt+ctrl+left")
            assert panel.active == 1

    run(go())


def test_desborde_de_pestanas_de_datos_muestra_la_activa_y_marca_los_lados():
    async def go():
        from textual.app import App

        class Host(App):
            def compose(self):
                yield DataTabBar()

        app = Host()
        async with app.run_test(size=(40, 6)) as pilot:
            bar = app.query_one(DataTabBar)
            infos = [
                (TabInfo(f"tabla_{i}", "#", "my", "dev", ("#00aa00", "#000000")), "#00aa00")
                for i in range(8)
            ]
            bar.set_tabs(infos, 7)
            await pilot.pause()
            text = bar.render().plain
            assert text.startswith("‹") and "tabla_7" in text and bar.first > 0
            shown = {z[2] for z in bar.zones if z[0] > 0}
            assert shown <= set(range(bar.first, 8)) and 7 in shown
            assert (0, 1, bar.first - 1, False) in bar.zones  # `‹` lleva a la oculta anterior
            bar.set_tabs(infos, 0)
            await pilot.pause()
            assert "›" in bar.render().plain.splitlines()[0] and bar.first == 0

    run(go())


def test_pestanas_del_editor_separadas_exactamente_una_celda(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            await app.action_new_tab()
            await app.action_new_tab()
            await settle(app, pilot)
            tabs = list(app.editors.query("Tab"))
            assert len(tabs) == 3
            gaps = {b.region.x - a.region.right for a, b in zip(tabs, tabs[1:], strict=False)}
            assert gaps == {1}
            for t in tabs:  # el color cubre toda la pestaña: el hueco visible es solo el margen
                assert t.label.plain.startswith(" ") and t.label.plain.endswith(" ")
                assert t.region.width == len(t.label.plain)
                assert any(sp.start == 0 and sp.end == len(t.label.plain) for sp in t.label.spans)

    run(go())

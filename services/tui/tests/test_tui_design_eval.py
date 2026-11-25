# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de diseño: renderiza cada modal en los 4 Catppuccin y mide el contraste real de cada celda.
import pytest
from fake_session import FakeFactory
from tdb_tui import theme as T
from tdb_tui.flow import Gate, GateKind
from tdb_tui.screens import ConfirmRunModal
from test_tui_design import KINDS, fake_plan, worst_case
from textual.color import Color
from tui_helpers import GATE_FULL, make_app, run

DECORATION = set("─│╭╮╰╯━╸╺▁▂▃▄▅▆▇█▔▏▎▐▌▊▕▀▖▗▘▝▙▛▜▟└├┌┐┘┤┬┴┼✓●")
THRESHOLD = 4.5


def cell_problems(app):
    """Celdas de texto de la tarjeta con contraste menor al umbral, medidas sobre el render real."""
    screen = app.screen
    card = next(c for c in screen.children if c.__class__.__name__ in ("Vertical",))
    region = card.region
    strips = screen._compositor.render_strips()
    bad = []
    for y in range(region.y, region.bottom):
        for seg in strips[y].crop(region.x + 1, region.right - 1):
            style = seg.style
            if style is None or style.color is None or style.bgcolor is None:
                continue
            fg = style.color.get_truecolor()
            bg = style.bgcolor.get_truecolor()
            fgc, bgc = Color(*fg), Color(*bg)
            for ch in seg.text:
                if ch.strip() and ch not in DECORATION and T.contrast(fgc, bgc) < THRESHOLD:
                    bad.append((y, ch, fgc.hex6, bgc.hex6, round(T.contrast(fgc, bgc), 2)))
    return bad


GATE_THEMES = ("catppuccin-mocha", "catppuccin-latte")


@pytest.mark.parametrize("name", T.CATPPUCCIN if GATE_FULL else GATE_THEMES)
@pytest.mark.parametrize("kind", KINDS)
def test_eval_contraste_real_de_cada_modal_en_cada_tema(tmp_path, kind, name):
    async def go():
        app = make_app(tmp_path, FakeFactory(), theme_env={})
        async with app.run_test(size=(100, 40)) as pilot:
            app.theme = name
            await pilot.pause()
            app.push_screen(worst_case(kind, tmp_path))
            await pilot.pause()
            await pilot.pause()
            assert cell_problems(app) == []

    run(go())


@pytest.mark.parametrize("name", T.CATPPUCCIN if GATE_FULL else GATE_THEMES)
def test_eval_contraste_real_de_la_pantalla_principal(tmp_path, name):
    async def go():
        app = make_app(tmp_path, FakeFactory(), theme_env={})
        async with app.run_test(size=(120, 40)) as pilot:
            app.theme = name
            await pilot.pause()
            await pilot.pause()
            strips = app.screen._compositor.render_strips()
            bad = []
            for y, strip in enumerate(strips):
                for seg in strip:
                    st = seg.style
                    if st is None or st.color is None or st.bgcolor is None:
                        continue
                    fgc = Color(*st.color.get_truecolor())
                    bgc = Color(*st.bgcolor.get_truecolor())
                    for ch in seg.text:
                        if ch.strip() and ch not in DECORATION and T.contrast(fgc, bgc) < 4.5:
                            bad.append((y, ch, fgc.hex6, bgc.hex6))
            assert bad == []

    run(go())


def test_el_eval_detecta_texto_ilegible(tmp_path):
    """Sabotaje: un modal con color de texto fijo de bajo contraste debe aparecer en el eval."""

    class Gris(ConfirmRunModal):
        DEFAULT_CSS = "Gris #list { color: #555566; background: #444455; }"

    async def go():
        app = make_app(tmp_path, FakeFactory(), theme_env={})
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            app.push_screen(Gris(fake_plan(2), Gate(GateKind.CONFIRM, None, ("a",)), "x"))
            await pilot.pause()
            await pilot.pause()
            assert cell_problems(app) != []

    run(go())


@pytest.mark.parametrize("name", T.CATPPUCCIN if GATE_FULL else GATE_THEMES)
def test_eval_contraste_real_con_el_panel_de_datos_y_el_arbol_completo(tmp_path, name):
    from tdb_tui.schema_tree import ConnectionTree
    from tui_helpers import open_conn, settle, tree_find

    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"rows": 30}), theme_env={})
        async with app.run_test(size=(140, 40)) as pilot:
            app.theme = name
            await open_conn(app, pilot, "loc")
            tree = app.query_one(ConnectionTree)
            tree_find(tree, "app").expand()
            await settle(app, pilot)
            tree_find(tree, "users").expand()
            await settle(app, pilot)
            node = tree_find(tree, "orders")
            await pilot.click(ConnectionTree, offset=(10, node.line), times=2)
            await settle(app, pilot)
            await pilot.pause()
            assert app.data_panel.display and app.data_panel.current.rows
            strips = app.screen._compositor.render_strips()
            bad = []
            for y, strip in enumerate(strips):
                for seg in strip:
                    st = seg.style
                    if st is None or st.color is None or st.bgcolor is None:
                        continue
                    fgc = Color(*st.color.get_truecolor())
                    bgc = Color(*st.bgcolor.get_truecolor())
                    for ch in seg.text:
                        if ch.strip() and ch not in DECORATION and T.contrast(fgc, bgc) < 4.5:
                            bad.append((y, ch, fgc.hex6, bgc.hex6))
            assert bad == []

    run(go())

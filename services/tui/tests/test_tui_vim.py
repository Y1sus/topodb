# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modo vim del editor: alternar y persistir, teclas, ejecución, autocompletado, ratón y `:`.
import tomllib

from tdb_tui import theme as T
from tdb_tui.context_bar import ContextBar
from tdb_tui.marks import MarkState
from tdb_tui.screens import ChoiceModal
from tdb_tui.vim_footer import ModeBadge
from tui_helpers import (
    SIZE,
    click_when_idle,
    gate_sample,
    make_app,
    notices,
    open_conn,
    run,
    settle,
    wait_for,
    wait_screen,
    write_config,
)


def vim_config(tmp_path, theme: str = '[editor]\nmode = "vim"\n'):
    cfg = write_config(tmp_path / "cfg")
    (cfg / "theme.toml").write_text(theme, encoding="utf-8")
    return cfg


def scenario(tmp_path, body, text="", row=0, col=0, theme='[editor]\nmode = "vim"\n'):
    """App en modo vim con la consola conectada, `text` cargado y el cursor en (row, col)."""

    async def go():
        app = make_app(tmp_path, config_path=vim_config(tmp_path, theme))
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, text=text)
            ed.focus()
            ed.move_cursor((row, col))
            await settle(app, pilot)
            await body(app, pilot, ed)
            if ed.vim is not None:
                assert ed.vim.engine.internal_errors == []

    run(go())


async def keys(pilot, text: str) -> None:
    await pilot.press(*["space" if c == " " else c for c in text])


def mode_of(app) -> str:
    badges = app.screen_stack[0].query(ModeBadge)
    return badges.first().mode if badges else ""


def test_alternar_persiste_solo_el_modo_y_se_hereda_al_reabrir(tmp_path):
    original = '# mío\ntheme = "nord"\n[notifications]\nmode = "quiet"\n'

    async def go():
        cfg = vim_config(tmp_path, original)
        app = make_app(tmp_path, config_path=cfg)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, text="select 1;")
            ed.focus()
            assert ed.vim is None and mode_of(app) == ""
            await pilot.press("alt+v")
            await settle(app, pilot)
            assert ed.vim is not None and ed.text == "select 1;"
            assert mode_of(app) == "NORMAL"
            saved = (cfg / "theme.toml").read_text()
            assert saved.startswith(original)
            assert tomllib.loads(saved)["editor"] == {"mode": "vim"}
            assert tomllib.loads(saved)["notifications"] == {"mode": "quiet"}
            other = await app.action_new_tab()
            await settle(app, pilot)
            assert other.vim is not None
        again = make_app(tmp_path, config_path=cfg, state_dir=tmp_path / "otro")
        async with again.run_test(size=SIZE) as pilot:
            assert again.active_editor().vim is not None
            await pilot.press("alt+v")
            await settle(again, pilot)
            assert again.active_editor().vim is None
            assert (cfg / "theme.toml").read_text() == saved.replace('"vim"', '"normal"')

    run(go())


def test_theme_toml_invalido_no_rompe_y_el_modo_vale_solo_la_sesion(tmp_path):
    async def body(app, pilot, ed):
        assert ed.vim is None
        await pilot.press("alt+v")
        await settle(app, pilot)
        assert ed.vim is not None
        assert (app.config_path / "theme.toml").read_text() == broken
        assert any("solo esta sesión" in m for m in notices(app, "warning"))
        app.load_theme(announce=True)
        assert ed.vim is not None

    broken = '[editor]\nmode = "emacs"\n'
    scenario(tmp_path, body, theme=broken)


def test_insert_operadores_y_deshacer_se_reflejan_en_el_textarea(tmp_path):
    async def body(app, pilot, ed):
        await keys(pilot, "ihola ")
        assert ed.text == "hola select dos;\nborrar;" and mode_of(app) == "INSERT"
        await pilot.press("delete")
        await settle(app, pilot)
        assert ed.text == "hola elect dos;\nborrar;" and mode_of(app) == "INSERT"
        await keys(pilot, "s")
        await pilot.press("escape")
        assert mode_of(app) == "NORMAL" and ed.cursor_location == (0, 5)
        await pilot.press("ctrl+d", "ctrl+k")
        assert ed.text == "hola select dos;\nborrar;"
        await keys(pilot, "0dwj")
        assert ed.text == "select dos;\nborrar;"
        await keys(pilot, "dd")
        assert ed.text == "select dos;"
        await keys(pilot, "u")
        assert ed.text == "select dos;\nborrar;" and ed.cursor_location[0] == 1
        await pilot.press("ctrl+r")
        assert ed.text == "select dos;"
        await keys(pilot, ":nada")
        assert str(ed.border_subtitle) == ":nada▏"
        await pilot.press("enter")
        assert "E492" in str(ed.border_subtitle) and ed.has_class("-beep")

    scenario(tmp_path, body, text="select dos;\nborrar;")


def test_ctrl_enter_en_normal_ejecuta_la_sentencia_del_cursor_y_visual_la_seleccion(tmp_path):
    async def body(app, pilot, ed):
        session = app.sessions["loc"]
        await pilot.press("ctrl+enter")
        await wait_for(lambda: session.run_calls and app.run_state is None, pilot)
        assert [s.text for s in session.run_calls[-1].plan.statements] == ["select 2;"]
        await keys(pilot, "ggVj")
        await keys(pilot, ":run")
        await pilot.press("enter")
        await wait_for(lambda: len(session.run_calls) == 2 and app.run_state is None, pilot)
        ran = [s.text for s in session.run_calls[-1].plan.statements]
        assert ran == ["select 1;", "select 2;"]

    scenario(tmp_path, body, text="select 1;\nselect 2;\nselect 3;", row=1, col=3)


def test_esc_sale_de_insert_y_en_normal_cancela_la_ejecucion(tmp_path):
    async def body(app, pilot, ed):
        session = app.sessions["loc"]
        session.release.clear()
        session.hold_at = 1
        await pilot.press("f5")
        await wait_for(lambda: app.run_state and app.run_state.handle, pilot)
        await keys(pilot, "i")
        await pilot.press("escape")
        assert ed.vim.mode.value == "NORMAL" and not app.run_state.cancel_requested
        await pilot.press("escape")
        assert app.run_state is None or app.run_state.cancel_requested
        session.release.set()
        await wait_for(lambda: app.run_state is None, pilot)
        assert ed.marks.first_rows()[0].state is MarkState.CANCELLED

    scenario(tmp_path, body, text="select sleep(5);")


def test_las_marcas_se_conservan_al_editar_otra_linea(tmp_path):
    async def body(app, pilot, ed):
        await pilot.press("f5")
        await wait_for(lambda: app.run_state is None and ed.marks.marks, pilot)
        await settle(app, pilot)
        await keys(pilot, "joselect 9;")
        await pilot.press("escape")
        await keys(pilot, "dd")
        await settle(app, pilot)
        assert ed.marks.first_rows()[0].state is MarkState.OK

    scenario(tmp_path, body, text="select 1;\nselect 2;")


def test_autocompletado_en_insert_tab_acepta_y_en_normal_se_cierra(tmp_path):
    async def body(app, pilot, ed):
        ctl = app.completion
        await keys(pilot, "A us")
        await pilot.press("ctrl+space")
        await wait_for(lambda: ctl.is_open, pilot)
        label = ctl.popup.current.insert
        await pilot.press("tab")
        await settle(app, pilot)
        assert ed.text.endswith(f"from {label}") and ed.vim.mode.value == "INSERT"
        await keys(pilot, " x")
        await pilot.press("escape")
        assert ed.text.endswith(f"{label} x") and not ctl.is_open
        await pilot.press("ctrl+space")
        await settle(app, pilot)
        assert not ctl.is_open
        await keys(pilot, "u")
        assert ed.text == "select * from"

    scenario(tmp_path, body, text="select * from")


def test_edicion_externa_se_deshace_con_u(tmp_path):
    """Historial, pegado o menú escriben en el widget: el motor lo adopta con sangrías."""
    cases = [
        ("uno\n    dos tres\nfin", (1, 4), (1, 7), "A\n  B\n\n\tC"),
        ("uno\n    dos\nfin", (0, 0), (2, 3), ""),
        ("    x", (0, 2), (0, 2), "\n  y"),
    ]

    async def body(app, pilot, ed):
        for text, start, end, insert in gate_sample(cases, 2):
            ed.text = text
            await settle(app, pilot)
            ed.replace(insert, start, end)
            await settle(app, pilot)
            changed = ed.text
            assert changed != text and ed.vim.engine.text == changed
            await keys(pilot, "u")
            assert ed.text == text
            await pilot.press("ctrl+r")
            assert ed.text == changed

    scenario(tmp_path, body)


def test_raton_mueve_el_cursor_y_el_arrastre_entra_en_visual(tmp_path):
    async def body(app, pilot, ed):
        left = ed.gutter_width + ed.gutter.left

        async def at(action, col, row):
            await action(ed, offset=(left + col, row + ed.gutter.top))
            await settle(app, pilot)

        await at(pilot.mouse_down, 0, 0)
        await at(pilot.hover, 6, 0)
        await at(pilot.mouse_up, 6, 0)
        assert ed.vim.mode.value == "VISUAL" and ed.selected_text == "select"
        await at(pilot.click, 2, 1)
        assert ed.vim.mode.value == "NORMAL" and ed.vim.engine.cursor == (1, 2)
        await keys(pilot, "x")
        assert ed.text == "select 1;\nseect 2;"

    scenario(tmp_path, body, text="select 1;\nselect 2;")


def test_w_guarda_la_sesion_y_q_confirma_si_hay_cambios(tmp_path):
    async def body(app, pilot, ed):
        await keys(pilot, "x:q")
        await pilot.press("enter")
        await wait_screen(app, pilot, ChoiceModal, "#no")
        await click_when_idle(app, pilot, "#no")
        await settle(app, pilot)
        assert ed.is_attached and ed.text == "elect 1;"
        await keys(pilot, ":w")
        await pilot.press("enter")
        await settle(app, pilot)
        assert "elect 1;" in app.session_path.read_text() and not ed.modified
        await keys(pilot, ":q")
        await pilot.press("enter")
        await wait_for(lambda: not ed.is_attached, pilot)
        assert app.active_editor().vim is not None

    scenario(tmp_path, body, text="select 1;")


def test_el_modo_vive_en_el_pie_junto_a_palette_con_contraste_y_sin_saltos(tmp_path):
    async def go():
        cfg = vim_config(tmp_path, '[editor]\nmode = "vim"\n')
        app = make_app(tmp_path, config_path=cfg)
        async with app.run_test(size=(60, 30)) as pilot:
            ed = await open_conn(app, pilot, text="select 1;")
            ed.focus()
            await settle(app, pilot)

            def look() -> tuple:
                screen = app.screen_stack[0]
                badge = screen.query_one(ModeBadge)
                palette = screen.query_one("FooterKey.-command-palette")
                colors = badge.styles.color, badge.styles.background
                assert T.contrast(*colors) >= 4.5, (badge.mode, colors)
                assert "NORMAL" not in app.query_one(ContextBar).plain
                return badge.region, palette.region

            badge, palette = look()
            assert (badge.right, badge.y) == (palette.x, 29) and palette.right <= 60
            seen = [mode_of(app)]
            for keys_pressed in (("i",), ("escape", "v"), ("escape", "V"), ("escape", "R")):
                await pilot.press(*keys_pressed)
                await settle(app, pilot)
                assert look() == (badge, palette)
                seen.append(mode_of(app))
            assert seen == ["NORMAL", "INSERT", "VISUAL", "V-LINE", "REPLACE"]
            await pilot.press("escape", "alt+v")
            await settle(app, pilot)
            assert ed.vim is None and mode_of(app) == ""

    run(go())

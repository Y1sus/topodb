# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Menú contextual de clic derecho, clipboard de la app con y sin TMUX y pestañas.
import subprocess

from fake_session import FakeFactory
from tdb_contracts import Column
from tdb_session.api import Scope
from tdb_tui.clipboard import Clipboard
from tdb_tui.menu import ContextMenu
from tdb_tui.widgets import ConnectionTree, SqlEditor
from test_tui_connect import find
from textual.widgets.text_area import Selection
from tui_helpers import SIZE, make_app, menu_choose_click, notices, open_conn, run, settle


async def choose(app, pilot, option_id):
    assert isinstance(app.screen, ContextMenu)
    await menu_choose_click(app, pilot, option_id)


def top_labels(menu):
    return [i.label for i in menu.items if not i.separator]


def test_clic_derecho_en_editor_no_pierde_la_seleccion_y_ejecuta_seleccion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "loc", "select 1;\nselect 2;")
            ed.selection = Selection((1, 0), (1, 9))
            await pilot.click(SqlEditor, offset=(12, 1), button=3)
            await pilot.pause()
            assert isinstance(app.screen, ContextMenu)
            assert top_labels(app.screen)[:6] == [
                "Cortar",
                "Copiar",
                "Pegar",
                "Seleccionar todo",
                "Ejecutar",
                "Ejecutar todo",
            ]
            assert ed.selected_text == "select 2;"
            await choose(app, pilot, "execute")
            s = app.sessions["loc"]
            assert s.plan_calls[-1].scope is Scope.SELECTION
            assert (s.plan_calls[-1].start, s.plan_calls[-1].end) == (10, 19)

    run(go())


def _eq(a, b):
    assert a == b


def _editor_menu_test(tmp_path, setup, option, check):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = app.active_editor()
            setup(app, ed)
            await pilot.click(SqlEditor, offset=(12, 0), button=3)
            await pilot.pause()
            await choose(app, pilot, option)
            check(app, ed)

    run(go())


def test_menu_editor_copiar_usa_portapapeles_de_la_app(tmp_path):
    def setup(app, ed):
        ed.text = "hola mundo"
        ed.selection = Selection((0, 0), (0, 4))

    _editor_menu_test(tmp_path, setup, "copy", lambda app, ed: _eq(app.clipboard, "hola"))


def test_menu_editor_cortar_quita_y_copia(tmp_path):
    def setup(app, ed):
        ed.text = "hola mundo"
        ed.selection = Selection((0, 5), (0, 10))

    def check(app, ed):
        assert ed.text == "hola " and app.clipboard == "mundo"

    _editor_menu_test(tmp_path, setup, "cut", check)


def test_menu_editor_pegar_usa_el_portapapeles_de_la_app(tmp_path):
    def setup(app, ed):
        ed.text = "hola "
        app._clip.text = "mundo"
        ed.selection = Selection((0, 5), (0, 5))

    def check(app, ed):
        assert ed.text == "hola mundo"
        assert any("Pegado" in m for m in notices(app))

    _editor_menu_test(tmp_path, setup, "paste", check)


def test_menu_editor_sin_seleccion_avisa(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.active_editor().text = "abc"
            await pilot.click(SqlEditor, offset=(12, 0), button=3)
            await pilot.pause()
            await choose(app, pilot, "copy")
            assert any("Nada seleccionado" in m for m in notices(app, "warning"))

    run(go())


def test_menu_resultados_copia_celda_fila_y_exporta(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.results.set_result(
                (Column("a", "x"), Column("b", "y")), [(1, "uno"), (2, "dos")], False, None
            )
            await pilot.pause()
            app.results.table.move_cursor(row=1, column=1)
            await pilot.click("#res-table", offset=(5, 2), button=3)
            await pilot.pause()
            assert isinstance(app.screen, ContextMenu)
            await choose(app, pilot, "copy_row")
            assert app.clipboard == "2\tdos"
            await pilot.click("#res-table", offset=(5, 2), button=3)
            await pilot.pause()
            await choose(app, pilot, "export_json")
            assert list((tmp_path / "exports").glob("*.json"))

    run(go())


async def _tree_table(app, pilot):
    app.connect("loc")
    await settle(app, pilot)
    tree = app.query_one(ConnectionTree)
    find(tree, "app").expand()
    await settle(app, pilot)
    table = find(tree, "users")
    await pilot.click(ConnectionTree, offset=(8, table.line), button=3)
    await pilot.pause()
    assert tree.cursor_node is table
    return tree, table


def test_menu_arbol_copiar_nombre(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await _tree_table(app, pilot)
            assert any(lbl.startswith("SELECT *") for lbl in top_labels(app.screen))
            await choose(app, pilot, "copy_name")
            assert app.clipboard == "users"

    run(go())


def test_menu_arbol_select_100_abre_editor_sin_ejecutar(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await _tree_table(app, pilot)
            await choose(app, pilot, "select100")
            assert app.active_editor().text == "SELECT * FROM `app`.`users` LIMIT 100;\n"
            assert app.active_editor().conn_id == "loc"
            assert app.sessions["loc"].run_calls == []
            assert any("Editor creado" in m for m in notices(app))

    run(go())


def test_menu_arbol_abrir_conexion_y_carpeta(tmp_path):
    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            tree = app.query_one(ConnectionTree)
            node = find(tree, "Local MySQL")
            await pilot.click(ConnectionTree, offset=(8, node.line), button=3)
            await pilot.pause()
            await choose(app, pilot, "open")
            assert [c["id"] for c in f.calls] == ["loc"]
            folder = find(tree, "Local")
            await pilot.click(ConnectionTree, offset=(3, folder.line), button=3)
            await pilot.pause()
            await choose(app, pilot, "open")
            assert any("contraído" in m or "expandido" in m for m in notices(app))

    run(go())


def test_clic_derecho_en_arbol_no_abre_conexion(tmp_path):
    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            node = find(app.query_one(ConnectionTree), "Local MySQL")
            await pilot.click(ConnectionTree, offset=(8, node.line), button=3)
            await pilot.pause()
            await pilot.press("escape")
            await settle(app, pilot)
            assert f.calls == []

    run(go())


# ------------------------------------------------------------ portapapeles app


def test_app_copia_via_tmux_en_worker_con_argv_sin_shell(tmp_path):
    async def go():
        calls = []

        def runner(argv, **kw):
            calls.append((argv, kw))
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        app = make_app(
            tmp_path, FakeFactory(), clipboard=Clipboard(env={"TMUX": "x"}, runner=runner)
        )
        async with app.run_test(size=SIZE) as pilot:
            app.copy_to_clipboard("dato")
            await settle(app, pilot)
            assert calls[0][0] == ["tmux", "load-buffer", "-w", "-"]
            assert calls[0][1]["input"] == b"dato" and calls[0][1]["shell"] is False
            assert app.clipboard == "dato"
            assert any("vía tmux" in m for m in notices(app))

    run(go())


def test_app_tmux_falla_avisa_con_advertencia(tmp_path):
    async def go():
        def runner(argv, **kw):
            raise FileNotFoundError

        app = make_app(
            tmp_path, FakeFactory(), clipboard=Clipboard(env={"TMUX": "x"}, runner=runner)
        )
        async with app.run_test(size=SIZE) as pilot:
            app.copy_to_clipboard("dato")
            await settle(app, pilot)
            assert any("tmux no disponible" in m for m in notices(app, "warning"))

    run(go())


def test_app_sin_tmux_usa_osc52_y_notifica(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(), clipboard=Clipboard(env={}))
        async with app.run_test(size=SIZE):
            app.copy_to_clipboard("dato")
            assert any("vía osc52" in m for m in notices(app))
            assert app.clipboard == "dato"

    run(go())


def test_ctrl_c_del_editor_pasa_por_el_portapapeles_de_la_app(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = app.active_editor()
            ed.text = "abc def"
            ed.selection = Selection((0, 0), (0, 3))
            ed.focus()
            await pilot.pause()
            await pilot.press("ctrl+c")
            assert app.clipboard == "abc"

    run(go())


# ------------------------------------------------------------------- pestañas


def test_teclas_c_y_o_de_resultados_no_se_pierden_en_el_editor(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = app.active_editor()
            ed.focus()
            await pilot.pause()
            await pilot.press("c", "o", "C")
            assert ed.text == "coC"

    run(go())


def test_nueva_y_cerrar_pestana(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "loc")
            await pilot.press("ctrl+n")
            await pilot.pause()
            assert app.editors.tab_count == 2
            assert app.active_editor() is not ed and app.active_editor().conn_id == "loc"
            await pilot.press("ctrl+w")
            await pilot.pause()
            assert app.editors.tab_count == 1 and app.active_editor() is ed

    run(go())


def test_cerrar_la_ultima_pestana_deja_un_editor_vacio(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("ctrl+w")
            await pilot.pause()
            assert app.editors.tab_count == 1 and app.active_editor().text == ""

    run(go())


def test_borde_del_editor_y_barra_usan_el_color_del_ambiente(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "prod")
            ed.focus()
            await pilot.pause()
            tone = app.env_tone(*app._env_of(app.connection("prod"))).lower()
            assert ed.styles.border_top[0] == "round"  # borde fino con el color del ambiente
            assert ed.styles.border_top[1].hex.lower() == tone
            app.query_one("#tree").focus()
            await settle(app, pilot)
            assert ed.styles.border_top[1].hex.lower() != tone  # sin foco, borde neutro
            ed.focus()
            await pilot.pause()
            text, bg = app.status_text()
            badge_bg = app.env_badge(*app._env_of(app.connection("prod")))[0].lower()
            assert bg.lower() == badge_bg and "SOLO LECTURA" in text.plain
            tag = next(sp for sp in text.spans if text.plain[sp.start : sp.end] == " [production]")
            assert "bold" in str(tag.style) and tone not in str(tag.style).lower()
            assert app.query_one("#status").styles.background.hex.lower() == badge_bg

    run(go())

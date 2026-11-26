# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Barra de contexto, selector de base, pestañas coloreadas, foco al conectar y popup tras modales.
from fake_session import FakeFactory, Forced
from tdb_contracts import Action
from tdb_session import DatabaseChanged, SessionState, StateChanged
from tdb_tui.context_bar import NO_DB, BarInfo, ContextBar, render_bar
from tdb_tui.menu import ContextMenu
from tdb_tui.screens import BlockedModal, PasswordModal
from tdb_tui.widgets import ConnectionTree, SqlEditor
from test_tui_connect import find
from test_tui_mongo import mongo_app
from textual.widgets import Button
from textual.widgets._tabs import Underline
from tui_helpers import (
    SIZE,
    make_app,
    menu_choose_click,
    menu_choose_keys,
    notices,
    open_conn,
    run,
    settle,
    wait_for,
    wait_screen,
)


def bar(app):
    return app.query_one(ContextBar)


def tab_of(app, n=1):
    return app.editors.get_tab(f"tab-{n}")


async def in_new_tab(app, pilot, conn_id):
    ed = await app.action_new_tab(conn_id=conn_id)
    app.connect(conn_id)
    await settle(app, pilot)
    return ed


def chip(text, needle):
    span = next(sp for sp in text.spans if needle in text.plain[sp.start : sp.end])
    return str(span.style).lower()


def test_barra_sin_conexion_dice_sin_conexion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE):
            assert bar(app).plain == "sin conexión"

    run(go())


def test_barra_muestra_conexion_ambiente_con_color_base_y_tx(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            b = bar(app)
            assert "Local MySQL" in b.plain and " local " in b.plain
            assert f" {NO_DB} ▾ " in b.plain and "Tx: Auto" in b.plain
            assert "read_only" not in b.plain
            assert app.env_badge(*app._env_of(app.connection("loc")))[0].lower() in chip(
                b.rendered, " local "
            )
            await in_new_tab(app, pilot, "prod")
            assert "Prod PG" in b.plain and " ventas ▾ " in b.plain
            assert app.env_badge(*app._env_of(app.connection("prod")))[0].lower() in chip(
                b.rendered, " production "
            )

    run(go())


def test_indicador_read_only_solo_con_politica_de_solo_lectura(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "prod")
            assert "read_only" in bar(app).plain
            assert app.env_badge(*app._env_of(app.connection("prod")))[0].lower() in chip(
                bar(app).rendered, "read_only"
            )
            await in_new_tab(app, pilot, "loc")
            assert "read_only" not in bar(app).plain

    run(go())


def test_conexion_sin_sesion_se_ve_desconectada_y_no_abre_selector():
    text, zones = render_bar(BarInfo("c", "dev", "#00aa00"))
    assert "desconectada" in text.plain and "▾" not in text.plain
    assert [z[2] for z in zones] == ["run", "db"]  # Ejecutar está; el clic en la base no abre nada


def test_pestanas_muestran_conexion_y_color_del_ambiente(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            assert "Consulta 1" in tab_of(app).label.plain
            await open_conn(app, pilot, "loc")
            tab = tab_of(app)
            assert "Consulta 1 [Local MySQL]" in tab.label.plain
            assert (
                "LOCAL" not in tab.label.plain
            )  # el ambiente sale arriba; la pestaña solo se colorea
            tone = {
                c: app.env_tone(*app._env_of(app.connection(c))).lower() for c in ("loc", "prod")
            }
            bg, _ = app.env_badge(*app._env_of(app.connection("loc")))
            assert any(
                getattr(sp.style, "background", None)
                and sp.style.background.hex.lower() == bg.lower()
                for sp in tab.label.spans
            )

            def underline() -> str:
                bar = app.editors.query_one(Underline)
                return bar._component_styles["underline--bar"].inline.color.hex.lower()

            assert underline() == tone["loc"]
            ed2 = await app.action_new_tab(conn_id="prod")
            await settle(app, pilot)
            assert ed2.conn_id == "prod"
            tab2 = tab_of(app, 2)
            assert "Consulta 2 [Prod PG]" in tab2.label.plain and "PROD" not in tab2.label.plain
            assert underline() == tone["prod"]
            app.editors.active = "tab-1"
            await settle(app, pilot)
            assert underline() == tone["loc"]

    run(go())


def test_clic_en_la_base_abre_selector_y_cambia_con_feedback(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            b = bar(app)
            start = next(z[0] for z in b.zones if z[2] == "db")
            await pilot.click(ContextBar, offset=(1 + start + 2, 0))
            await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
            menu = app.screen
            assert [i.key for i in menu.items] == ["app", "other"]
            assert menu.dropdown and "●" not in menu.items[1].label
            await menu_choose_click(app, pilot, "other")
            s = app.sessions["loc"]
            assert s.current_db == "other" and s.calls.count("use_database") == 1
            assert "Base activa: other" in notices(app)
            assert " other ▾ " in b.plain
            assert "| other" in app.status_text()[0].plain
            assert "Consulta 1 [Local MySQL] " in tab_of(app).label.plain
            await pilot.press("f4")
            await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
            assert app.screen.items[1].label.startswith("●")
            assert app.screen.root.highlighted == 1

    run(go())


def test_f4_elige_con_teclado_y_misma_base_no_llama_a_la_sesion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "prod")
            await pilot.press("f4")
            await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
            await menu_choose_keys(app, pilot, "otra")
            s = app.sessions["prod"]
            assert s.current_db == "otra" and "use_database" in s.calls
            await pilot.press("f4")
            await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
            n = s.calls.count("use_database")
            await pilot.press("enter")
            await settle(app, pilot)
            assert s.calls.count("use_database") == n
            assert any("ya es la base activa" in m for m in notices(app))

    run(go())


def test_selector_sin_sesion_avisa_y_errores_se_notifican(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("f4")
            await pilot.pause()
            assert "No hay sesión activa en este editor" in notices(app, "warning")
            await open_conn(app, pilot, "loc")
            s = app.sessions["loc"]
            s.fail_calls["list_databases"] = RuntimeError("sin permiso")
            await pilot.press("f4")
            await settle(app, pilot)
            assert any("No se pudieron listar" in m for m in notices(app, "error"))
            del s.fail_calls["list_databases"]
            s.fail_calls["use_database"] = RuntimeError("no existe")
            await pilot.press("f4")
            await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
            await menu_choose_keys(app, pilot, "other")
            assert any("No se pudo cambiar de base" in m for m in notices(app, "error"))
            assert " other " not in bar(app).plain

    run(go())


def test_database_changed_externo_actualiza_barra_estado_y_cache(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            s = app.sessions["loc"]
            s.current_db = "other"
            s.emit(DatabaseChanged("other"))
            await settle(app, pilot)
            assert " other ▾ " in bar(app).plain
            assert "| other" in app.status_text()[0].plain
            assert app.current_db["loc"] == "other"

    run(go())


def test_barra_sigue_al_cambiar_de_pestana_y_al_reconectar(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            await in_new_tab(app, pilot, "prod")
            assert "Prod PG" in bar(app).plain
            app.editors.active = "tab-1"
            await settle(app, pilot)
            assert "Local MySQL" in bar(app).plain
            app.sessions["loc"].current_db = "other"
            app.reconnect("loc")
            await settle(app, pilot)
            assert " other ▾ " in bar(app).plain

    run(go())


def test_mongo_muestra_la_base_en_la_barra(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mg")
            assert "Mongo Local" in bar(app).plain and f" {NO_DB} ▾ " in bar(app).plain
            app.sessions["mg"].current_db = "app"
            app.sessions["mg"].emit(DatabaseChanged("app"))
            await settle(app, pilot)
            assert " app ▾ " in bar(app).plain

    run(go())


def test_desconectar_cierra_la_sesion_y_la_barra_lo_refleja(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            s = app.sessions["loc"]
            app.disconnect("loc")
            await settle(app, pilot)
            assert s.closed and "loc" not in app.sessions
            assert "desconectada" in bar(app).plain
            assert "Desconectado de Local MySQL" in notices(app)
            s.emit(StateChanged(SessionState.CLOSED, "cerrada"))
            await settle(app, pilot)
            assert not any("Sesión de" in m and "cerrada" in m for m in notices(app))
            assert "loc" not in app.completion.catalogs

    run(go())


def test_desconectar_con_transaccion_pide_confirmacion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            s = app.sessions["loc"]
            s.in_transaction_ = True
            app.disconnect("loc")
            await pilot.pause()
            assert not s.closed
            await pilot.press("escape")
            await settle(app, pilot)
            assert "Desconexión cancelada" in notices(app, "warning") and not s.closed
            app.disconnect("loc")
            await pilot.pause()
            app.screen.query_one("#yes", Button).press()
            await settle(app, pilot)
            assert s.closed

    run(go())


# ---------------------------------------------------------------------- foco


def test_f4_con_el_desplegable_abierto_no_apila_otro(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            await pilot.press("f4")
            await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
            depth = len(app.screen_stack)
            await pilot.press("f4")
            await settle(app, pilot)
            assert len(app.screen_stack) == depth

    run(go())


def test_foco_en_el_editor_al_conectar_por_api_arbol_y_menu(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            tree = app.query_one(ConnectionTree)
            assert app.focused is tree
            await open_conn(app, pilot, "loc")
            await pilot.pause()
            assert app.focused is app.active_editor()
            tree.focus()
            node = find(tree, "Prod PG")
            tree.move_cursor(node)
            await pilot.press("enter")
            await settle(app, pilot)
            await pilot.pause()
            assert "prod" in app.sessions
            assert app.focused is app.active_editor()
            assert app.focused.conn_id == "loc"

    run(go())


def test_foco_en_el_editor_tras_conectar_con_el_menu_del_arbol(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            tree = app.query_one(ConnectionTree)
            node = find(tree, "Local MySQL")
            await pilot.click(ConnectionTree, offset=(8, node.line), button=3)
            await pilot.pause()
            await menu_choose_click(app, pilot, "open")
            await settle(app, pilot)
            await pilot.pause()
            assert "loc" in app.sessions
            assert isinstance(app.focused, SqlEditor)

    run(go())


def test_foco_en_el_editor_tras_la_contrasena(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(password=True, answer="pw"))
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await wait_screen(app, pilot, PasswordModal, "#pw")
            await pilot.press(*"secreto", "enter")
            await settle(app, pilot)
            await pilot.pause()
            assert "loc" in app.sessions
            assert isinstance(app.focused, SqlEditor)

    run(go())


def test_foco_en_el_editor_con_nueva_consola_y_select_100(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            tree = app.query_one(ConnectionTree)
            tree.focus()
            node = find(tree, "Local MySQL")
            await pilot.click(ConnectionTree, offset=(8, node.line), button=3)
            await pilot.pause()
            await menu_choose_click(app, pilot, "new_console")
            await settle(app, pilot)
            await pilot.pause()
            assert app.editors.tab_count == 2
            assert app.focused is app.active_editor() and app.active_editor().conn_id == "loc"
            assert any("Consola nueva en Local MySQL" in m for m in notices(app))

    run(go())


# ------------------------------------------------------------ popup y modales


async def open_popup(app, pilot):
    ed = await open_conn(app, pilot, "loc", "select * from us")
    ed.move_cursor((0, 16))
    ed.focus()
    await pilot.pause()
    await pilot.press("ctrl+space")
    await settle(app, pilot)
    await wait_for(lambda: app.completion.is_open, pilot)
    return ed


def test_popup_se_cierra_al_abrir_un_modal_de_bloqueo_real(tmp_path):
    async def go():
        app = make_app(
            tmp_path, FakeFactory(session_opts={"forced": Forced(Action.BLOCK, reason="no")})
        )
        async with app.run_test(size=SIZE) as pilot:
            await open_popup(app, pilot)
            assert app.completion.is_open
            app.action_execute()
            await wait_screen(app, pilot, BlockedModal)
            assert not app.completion.is_open and not app.completion.popup.display

    run(go())


def test_popup_se_cierra_con_cualquier_modal(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_popup(app, pilot)
            app.push_screen(BlockedModal(["x"]))
            await pilot.pause()
            assert not app.completion.is_open

    run(go())


def test_popup_no_reaparece_mientras_hay_un_modal(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_popup(app, pilot)
            items = list(app.completion.popup.items)
            app.push_screen(BlockedModal(["x"]))
            await pilot.pause()
            app.completion.show(ed, items)
            await pilot.pause()
            assert not app.completion.is_open

    run(go())


def test_popup_se_cierra_al_abrir_el_menu_contextual(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_popup(app, pilot)
            await pilot.click(SqlEditor, offset=(50, 8), button=3)
            await pilot.pause()
            assert isinstance(app.screen, ContextMenu) and not app.completion.is_open
            assert ed.text

    run(go())


def test_help_menciona_el_selector_de_base(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("f1")
            await pilot.pause()
            assert "f4" in str(app.screen.query_one("#keys").render())

    run(go())

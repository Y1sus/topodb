# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Paleta de comandos, ayuda de atajos, barra lateral, cursores y cierre de sesiones.
from fake_session import FakeFactory
from tdb_session.api import OnFailure
from tdb_tui.keymap import KEYMAP
from tdb_tui.screens import HelpModal
from textual.command import CommandPalette
from textual.widgets import Input
from tui_helpers import SIZE, make_app, notices, open_conn, run, settle, wait_for

REQUIRED = {
    "Ejecutar",
    "Ejecutar todo",
    "Cancelar ejecución",
    "Al fallar: parar",
    "Al fallar: continuar",
    "Al fallar: rollback",
    "Nueva pestaña",
    "Cerrar pestaña",
    "Centro de notificaciones",
    "Recargar configuración",
    "Cambiar tema",
    "Olvidar estado guardado",
    "Reconectar",
    "Exportar CSV",
    "Exportar JSON",
    "Mostrar u ocultar árbol",
    "Mostrar u ocultar panel de datos",
    "Resaltar la sentencia a ejecutar",
    "Restablecer diseño",
    "Cambiar de base de datos",
    "Begin",
    "Commit",
    "Rollback",
    "Ayuda de atajos",
    "Exportar todo el resultado…",
    "Historial",
    "EXPLAIN",
    "EXPLAIN ANALYZE",
    "Comparar esquemas…",
    "Autocompletar",
    "Olvidar contraseña guardada",
    "Gestor de conexiones",
    "Nueva conexión",
    "Editar conexión",
    "Ambientes y políticas",
    "Importar de DataGrip",
    "Alternar editor vim/normal",
    "Mover pestaña a la izquierda",
    "Mover pestaña a la derecha",
}


def test_la_paleta_expone_todos_los_comandos(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE):
            titles = {c.title for c in app.get_system_commands(app.screen)}
            assert REQUIRED <= titles
            assert {t for t, _, _ in app.palette_commands()} == REQUIRED

    run(go())


def test_ctrl_p_abre_la_paleta_y_ejecuta_un_comando(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("ctrl+p")
            await pilot.pause()
            assert isinstance(app.screen, CommandPalette)
            app.screen.query_one(Input).value = "Al fallar: rollback"
            await pilot.pause()
            await pilot.press("enter")
            await settle(app, pilot)
            assert app.on_failure is OnFailure.ROLLBACK
            assert "al fallar: rollback" in app.status_text()[0].plain
            assert "Al fallar: rollback" in notices(app)

    run(go())


def test_ayuda_f1_lista_atajos_y_advierte_de_la_terminal(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("f1")
            await pilot.pause()
            assert isinstance(app.screen, HelpModal)
            text = str(app.screen.query_one("#keys").render())
            for keys in KEYMAP.values():
                assert keys[0] in text
            assert "dependen de la terminal" in str(app.screen.query_one("#note").render())
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, HelpModal)

    run(go())


def test_ocultar_barra_lateral_notifica(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("ctrl+b")
            await pilot.pause()
            assert not app.query_one("#sidebar").display
            assert app.focused is app.active_editor()
            assert "Barra lateral oculta" in notices(app)

    run(go())


def test_resultado_nuevo_cierra_el_cursor_anterior(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc", "select 1;")
            s = app.sessions["loc"]
            await pilot.press("f5")
            await settle(app, pilot)
            await pilot.press("f5")
            await settle(app, pilot)
            await wait_for(lambda: s.cursors[0].closed, pilot)
            assert not s.cursors[1].closed

    run(go())


def test_desmontar_la_app_cierra_las_sesiones(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
        assert s.closed

    run(go())


def test_solo_lectura_visible_solo_en_ambientes_de_produccion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            text, bg = app.status_text()
            assert "SOLO LECTURA" not in text.plain and bg is None
            ed = await app.action_new_tab(conn_id="prod")
            app.connect("prod")
            await settle(app, pilot)
            text, bg = app.status_text()
            assert "SOLO LECTURA" in text.plain and "[production]" in text.plain and bg
            assert ed.conn_id == "prod"

    run(go())

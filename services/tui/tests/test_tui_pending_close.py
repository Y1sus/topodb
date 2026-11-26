# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Regresión: ninguna acción cierra pestañas con cambios sin enviar sin preguntar antes.
from __future__ import annotations

from tdb_tui.schema_tree import NodeData
from tdb_tui.screens import ChoiceModal
from test_tui_grid_edit import edit_cell, mk, open_users
from tui_helpers import SIZE, notices, open_conn, run, settle, settle_data, wait_screen

WARNING = "Se perderán los cambios pendientes de"


def question(app) -> str:
    return str(app.screen.query_one("#msg").render())


async def answer(app, pilot, button: str) -> None:
    await pilot.click(button)
    await settle(app, pilot)
    await pilot.pause()


def test_desconectar_con_pendientes_pregunta_y_declinar_no_pierde_nada(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, session = await open_users(app, pilot)
            await edit_cell(app, pilot, panel, 0, 1, "nuevo")
            app.disconnect("loc")
            await wait_screen(app, pilot, ChoiceModal)
            assert WARNING in question(app) and panel.current.title in question(app)
            await answer(app, pilot, "#no")
            assert not session.closed and panel.current.edits.count == 1
            assert "Desconexión cancelada" in notices(app)
            app.disconnect("loc")
            await wait_screen(app, pilot, ChoiceModal)
            await answer(app, pilot, "#yes")
            assert "loc" not in app.sessions and not panel.tabs

    run(go())


def test_eliminar_la_tabla_avisa_de_sus_pendientes(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, _ = await open_users(app, pilot)
            await edit_cell(app, pilot, panel, 0, 1, "nuevo")
            app.danger(NodeData("table", "users", "loc", "app"), "drop")
            await wait_screen(app, pilot, ChoiceModal)
            assert WARNING in question(app)
            await answer(app, pilot, "#no")
            assert panel.current.edits.count == 1

    run(go())


def test_cambiar_de_base_en_postgresql_con_pendientes_pregunta(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "prod")
            await settle(app, pilot)
            app.open_table("prod", "public", "users", False)
            await settle_data(app, pilot)
            session, panel = app.sessions["prod"], app.data_panel
            panel.current.restored_pending = "pendiente"
            other = NodeData("db", "otra", "prod", "otra")
            app.use_database_of(other)
            await wait_screen(app, pilot, ChoiceModal)
            assert WARNING in question(app)
            await answer(app, pilot, "#no")
            assert session.current_db != "otra" and len(panel.tabs) == 1
            assert "Cambio de base cancelado" in notices(app)
            app.use_database_of(other)
            await wait_screen(app, pilot, ChoiceModal)
            await answer(app, pilot, "#yes")
            await settle_data(app, pilot)
            assert session.current_db == "otra" and not panel.tabs

    run(go())

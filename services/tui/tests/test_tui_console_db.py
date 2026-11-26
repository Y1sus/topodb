# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Base por consola: se recuerda, se aplica antes de ejecutar y nunca ejecuta en otra.
from __future__ import annotations

from fake_session import FakeFactory
from tdb_session.api import DatabaseChanged, DatabaseError
from tdb_tui.context_bar import ContextBar
from tdb_tui.menu import ContextMenu
from tui_helpers import (
    SIZE,
    make_app,
    menu_choose_click,
    notices,
    open_conn,
    run,
    settle,
    wait_for,
)


async def pick(app, pilot, name: str):
    await pilot.press("f4")
    await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
    await menu_choose_click(app, pilot, name)
    await settle(app, pilot)


async def execute(app, pilot):
    await pilot.press("f5")
    await settle(app, pilot)
    await wait_for(lambda: app.run_state is None, pilot)


async def show(app, pilot, tab: str):
    app.editors.active = tab
    await settle(app, pilot)
    app.active_editor().focus()


async def two_consoles(app, pilot):
    await open_conn(app, pilot, "loc", "select 1;")
    await pick(app, pilot, "app")
    await app.action_new_tab("select 2;", "loc")
    await pick(app, pilot, "other")
    return app.sessions["loc"]


def bar(app) -> str:
    return app.query_one(ContextBar).plain


def test_cada_consola_recuerda_su_base_y_la_aplica_antes_de_ejecutar(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            session = await two_consoles(app, pilot)
            await show(app, pilot, "tab-1")
            assert "app ▾" in bar(app) and session.current_db == "other"  # aún no ejecutó
            planned: list[int] = []
            use = session.use_database

            def tracked(name: str) -> None:
                planned.append(len(session.plan_calls))
                use(name)

            session.use_database = tracked
            before = len(session.plan_calls)
            await execute(app, pilot)
            assert session.current_db == "app" and planned == [before]  # antes de planear
            assert len(session.plan_calls) == before + 1
            session.calls.clear()
            await execute(app, pilot)  # ya está en su base: no la vuelve a pedir
            assert "use_database" not in session.calls
            await show(app, pilot, "tab-2")
            assert "other ▾" in bar(app)
            await execute(app, pilot)
            assert session.current_db == "other" and len(session.run_calls) == 3

    run(go())


def test_si_no_puede_usar_la_base_no_ejecuta_nada(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            session = await two_consoles(app, pilot)
            await show(app, pilot, "tab-1")
            session.fail_calls["use_database"] = DatabaseError("sin permiso")
            before = len(session.plan_calls)
            await execute(app, pilot)
            assert session.run_calls == [] and len(session.plan_calls) == before
            assert any("sin permiso" in m for m in notices(app, "error"))

    run(go())


def test_un_use_durante_la_ejecucion_cambia_la_base_de_esa_consola(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"latency": 0.4}))
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc", "select 1;")
            await pick(app, pilot, "app")
            app.action_execute()
            await wait_for(lambda: app.run_state and app.run_state.handle, pilot)
            session = app.sessions["loc"]
            session.current_db = "other"
            session.emit(DatabaseChanged("other"))  # lo que hace la sesión tras un `USE`
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            assert app.active_editor().database == "other" and "other ▾" in bar(app)

    run(go())


def test_si_la_sesion_no_sabe_la_base_no_se_inventa_ni_se_impone_otra(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"latency": 0.4}))
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc", "select 1;")
            await pick(app, pilot, "app")
            app.action_execute()
            await wait_for(lambda: app.run_state and app.run_state.handle, pilot)
            session = app.sessions["loc"]
            session.current_db = None
            session.emit(DatabaseChanged(None))
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            assert app.active_editor().database is None and "app ▾" not in bar(app)
            session.calls.clear()
            await execute(app, pilot)
            assert "use_database" not in session.calls and len(session.run_calls) == 2

    run(go())


def test_postgresql_en_otra_base_avisa_y_no_ejecuta(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "prod", "select 1;")
            await app.action_new_tab("select 2;", "prod")
            await pick(app, pilot, "otra")
            session = app.sessions["prod"]
            await show(app, pilot, "tab-1")
            assert "ventas ▾" in bar(app)
            session.calls.clear()
            await pilot.press("f5")
            await settle(app, pilot)
            assert session.run_calls == [] and "use_database" not in session.calls
            assert any("f4" in m and "ventas" in m for m in notices(app, "warning"))

    run(go())


def test_la_base_de_cada_consola_vuelve_al_reabrir(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        app.state_delay, app.state_poll = 0.05, 0.02
        async with app.run_test(size=SIZE) as pilot:
            await wait_for(lambda: app.state_saved is not None, pilot)
            await two_consoles(app, pilot)
            await pilot.press("ctrl+q")
        again = make_app(tmp_path, FakeFactory())
        async with again.run_test(size=SIZE) as pilot:
            await settle(again, pilot)
            assert [ed.database for ed in again._editors()] == ["app", "other"]
            await show(again, pilot, "tab-1")
            assert "loc" not in again.sessions
            await pilot.press("f5")
            await wait_for(lambda: "loc" in again.sessions, pilot)
            session = again.sessions["loc"]
            await wait_for(lambda: session.run_calls, pilot)
            await settle(again, pilot)
            assert session.current_db == "app"

    run(go())

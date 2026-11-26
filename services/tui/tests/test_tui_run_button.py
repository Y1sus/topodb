# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# «Ejecutar»/«Detener» en la barra de contexto y destello de pestañas que terminan en segundo plano.
from __future__ import annotations

from fake_session import FakeFactory
from tdb_tui import exec_feedback
from tdb_tui.context_bar import RUN_ZONE, ContextBar
from tui_helpers import SIZE, make_app, notices, open_conn, run, settle, wait_for


def zone(app) -> tuple[int, int]:
    zones = app.query_one(ContextBar).zones
    return next((start, end) for start, end, name in zones if name == RUN_ZONE)


async def click_run(app, pilot):
    start, _ = zone(app)
    await pilot.click(ContextBar, offset=(start + 2, 0))
    await pilot.pause()


def test_ejecutar_pasa_a_detener_sin_mover_nada_y_cancela(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"latency": 5.0}))
        async with app.run_test(size=SIZE) as pilot:
            await settle(app, pilot)
            assert all(z[2] != RUN_ZONE for z in app.query_one(ContextBar).zones)  # sin conexión
            await open_conn(app, pilot, "loc", "select 1;")
            bar = app.query_one(ContextBar)
            assert "Ejecutar" in bar.plain
            before, zones = zone(app), list(bar.zones)
            await click_run(app, pilot)
            await wait_for(lambda: app.run_state and app.run_state.handle, pilot)
            assert "Detener" in bar.plain and zone(app) == before and bar.zones == zones
            await click_run(app, pilot)
            await wait_for(lambda: app.run_state is None, pilot)
            await wait_for(lambda: "Ejecutar" in bar.plain, pilot)
            assert any("cancelada" in m for m in notices(app, "warning"))

    run(go())


def test_destella_solo_la_pestana_que_termina_sin_estar_a_la_vista(tmp_path, monkeypatch):
    monkeypatch.setattr(exec_feedback, "FLASH_SECONDS", 0.2)

    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"latency": 0.3}))
        seen: list[str] = []
        flash = app.flash_tab
        app.flash_tab = lambda key: (seen.append(key), flash(key))
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc", "select 1;")
            await pilot.press("f5")
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            assert seen == []  # se estaba viendo
            app.action_execute()  # sin `pilot.press`, que espera a que el proceso quede ocioso
            assert app.run_state is not None
            await app.action_new_tab("select 2;", "loc")
            plain = app.editors.get_tab("tab-1").label.plain
            await wait_for(lambda: seen == ["tab-1"], pilot)
            assert app.editors.get_tab("tab-1").label.plain.strip().startswith(plain.split()[0])
            await wait_for(lambda: not app.flashing, pilot)
            assert app.editors.active == "tab-2"

    run(go())

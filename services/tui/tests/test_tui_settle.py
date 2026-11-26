# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# `settle` espera la ejecución en curso aunque su hilo tarde, salvo que se retenga a propósito.
from __future__ import annotations

import fake_session
from fake_session import FakeFactory
from tui_helpers import SIZE, make_app, open_conn, run, settle, wait_for


def test_settle_espera_el_final_de_una_ejecucion_lenta(tmp_path, monkeypatch):
    monkeypatch.setattr(fake_session, "FAKE_LAG", 0.2)

    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc", "select 1;")
            session = app.sessions["loc"]
            for runs in (1, 2):  # sin la espera, el segundo f5 se ignoraba (CI en Linux)
                await pilot.press("f5")
                await settle(app, pilot)
                assert app.run_state is None and len(session.cursors) == runs
            await wait_for(lambda: session.cursors[0].closed, pilot)

    run(go())


def test_settle_no_espera_una_ejecucion_retenida_y_si_su_cancelacion(tmp_path, monkeypatch):
    monkeypatch.setattr(fake_session, "FAKE_LAG", 0.2)

    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"latency": 5.0}))
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc", "select 1;")
            await pilot.app.run_action("execute")
            await settle(app, pilot)
            assert app.run_state is not None
            await pilot.press("escape")
            await settle(app, pilot)
            assert app.run_state is None

    run(go())

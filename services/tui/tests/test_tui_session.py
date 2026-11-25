# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eventos de sesión: túnel, pérdida y reconexión, transacciones, cambio de base y salida segura.
from fake_session import FakeFactory
from tdb_session.api import SessionState, StateChanged, TunnelEvent
from tdb_tui.app import SessionEventMsg
from tdb_tui.menu import ContextMenu
from tdb_tui.screens import ChoiceModal
from tui_helpers import SIZE, make_app, notices, open_conn, run, settle, wait_for


def test_eventos_de_tunel_y_estado_actualizan_ui_y_notifican(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            s.emit(TunnelEvent("up", "túnel listo"))
            s.emit(TunnelEvent("reconnecting", "reintento 2"))
            s.emit(TunnelEvent("error", "ssh cayó"))
            await settle(app, pilot)
            assert any("Túnel up: túnel listo" in m for m in notices(app, "information"))
            assert any("ssh cayó" in m for m in notices(app, "warning"))
            assert "ready" in app.status_text()[0].plain

    run(go())


def test_lost_ofrece_reconectar_y_reconecta_en_worker(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            s.lose("socket cerrado")
            await wait_for(lambda: isinstance(app.screen, ChoiceModal), pilot)
            assert "lost" in app.status_text()[0].plain
            assert any("Conexión perdida" in m for m in notices(app, "warning"))
            s.lose("otra vez")  # no apila un segundo modal
            await pilot.pause()
            assert len(app.screen_stack) == 2
            await pilot.click("#yes")
            await settle(app, pilot)
            assert s.calls.count("reconnect") == 1
            assert "Reconectado" in notices(app)
            assert "ready" in app.status_text()[0].plain

    run(go())


def test_lost_rechazar_deja_aviso_y_ctrl_r_reconecta(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            s.lose()
            await wait_for(lambda: isinstance(app.screen, ChoiceModal), pilot)
            await pilot.click("#no")
            await settle(app, pilot)
            assert s.calls.count("reconnect") == 0
            assert any("ctrl+r" in m for m in notices(app, "warning"))
            await pilot.press("ctrl+r")
            await settle(app, pilot)
            assert s.calls.count("reconnect") == 1

    run(go())


def test_reconexion_fallida_notifica_error(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            app.sessions["loc"].fail_calls["reconnect"] = RuntimeError("túnel sigue caído")
            await pilot.press("ctrl+r")
            await settle(app, pilot)
            assert any("túnel sigue caído" in m for m in notices(app, "error"))

    run(go())


def test_begin_commit_rollback_actualizan_barra_y_notifican(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            app.action_begin()
            await settle(app, pilot)
            assert "TRANSACCIÓN ABIERTA" in app.status_text()[0].plain
            app.action_commit()
            await settle(app, pilot)
            assert "TRANSACCIÓN" not in app.status_text()[0].plain
            app.sessions["loc"].fail_calls["rollback"] = RuntimeError("sin tx")
            app.action_rollback()
            await settle(app, pilot)
            assert "Transacción iniciada" in notices(app) and "Commit realizado" in notices(app)
            assert any("sin tx" in m for m in notices(app, "error"))

    run(go())


def test_cambiar_de_base_lista_y_usa(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            app.action_switch_db()
            await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
            await pilot.press("down", "enter")
            await settle(app, pilot)
            assert app.sessions["loc"].current_db == "other"
            assert "other" in app.status_text()[0].plain
            assert "Base activa: other" in notices(app)

    run(go())


def test_salir_sin_riesgo_cierra_sesiones_y_termina(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            await pilot.press("ctrl+q")
            await wait_for(lambda: app._exit, pilot)
            assert s.closed

    run(go())


def test_salir_con_transaccion_pide_confirmacion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            s.in_transaction_ = True
            await pilot.press("ctrl+q")
            await pilot.pause()
            assert isinstance(app.screen, ChoiceModal)
            assert "transacción abierta" in str(app.screen.query_one("#msg").render())
            await pilot.click("#no")
            await settle(app, pilot)
            assert not s.closed and not app._exit
            assert "Salida cancelada" in notices(app)
            await pilot.press("ctrl+q")
            await pilot.pause()
            await pilot.click("#yes")
            await wait_for(lambda: app._exit, pilot)
            assert s.closed

    run(go())


def test_salir_con_ejecucion_en_curso_pide_confirmacion_y_cancela(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"latency": 5.0}))
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc", "select 1;select 2;")
            await pilot.press("f6")
            await wait_for(lambda: app.run_state and app.run_state.handle, pilot)
            await pilot.press("ctrl+q")
            await pilot.pause()
            assert "ejecución en curso" in str(app.screen.query_one("#msg").render())
            await pilot.click("#yes")
            await wait_for(lambda: app._exit, pilot)
            s = app.sessions.get("loc")
            assert s is None or s.closed

    run(go())


def test_evento_de_sesion_sin_ejecucion_se_ignora(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            s.emit(StateChanged(SessionState.READY, "ok"))
            app.post_message(SessionEventMsg("loc", TunnelEvent("up", "x")))
            await pilot.pause()
            assert app.run_state is None

    run(go())

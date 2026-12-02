# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ejecución: alcance (selección, cursor, todo), guardia, confirmaciones, cancelación y mensajes.
import asyncio

import pytest
from fake_session import FakeFactory, Forced
from tdb_contracts import Action
from tdb_session.api import (
    OnFailure,
    PlanRejected,
    Scope,
    SessionBusy,
)
from tdb_tui.screens import BlockedModal, ConfirmRunModal
from textual.widgets import Button, Input
from tui_helpers import SIZE, make_app, notices, open_conn, run, settle, wait_for

SCRIPT = "select 1;\nselect 2;\nselect 3;"


async def prep(app, pilot, script=SCRIPT, conn="loc"):
    ed = await open_conn(app, pilot, conn, script)
    return ed, app.sessions[conn]


@pytest.mark.parametrize("key", ["f5", "ctrl+e", "ctrl+enter", "super+enter"])
def test_atajos_ejecutan_sentencia_bajo_el_cursor(tmp_path, key):
    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot)
            ed.move_cursor((1, 3))
            await pilot.press(key)
            await settle(app, pilot)
            call = s.plan_calls[-1]
            assert call.scope is Scope.CURSOR
            assert call.script == SCRIPT
            assert call.cursor == len("select 1;\n") + 3
            assert (call.start, call.end) == (0, None)
            assert len(s.run_calls) == 1
            assert [st.text for st in s.run_calls[0].plan.statements] == ["select 2;"]
            assert s.run_calls[0].confirmation is None

    run(go())


def test_seleccion_envia_start_end_exactos_aun_invertida(tmp_path):
    async def go():
        from textual.widgets.text_area import Selection

        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot)
            a = len("select 1;\n")
            ed.selection = Selection((2, 8), (1, 0))  # hacia atrás
            await pilot.press("f5")
            await settle(app, pilot)
            call = s.plan_calls[-1]
            assert call.scope is Scope.SELECTION
            assert (call.start, call.end) == (a, a + len("select 2;\n") + 8)
            assert call.cursor == a  # el cursor es el extremo activo de la selección

    run(go())


def test_f6_ejecuta_todo(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot)
            await pilot.press("f6")
            await settle(app, pilot)
            assert s.plan_calls[-1].scope is Scope.ALL
            assert len(s.run_calls[0].plan.statements) == 3
            assert any("3/3" in line for line in app.results.message_lines)

    run(go())


def test_sin_sesion_notifica_y_no_planifica(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("f5")
            await settle(app, pilot)
            assert any("No hay sesión" in m for m in notices(app, "warning"))

    run(go())


def test_plan_vacio_notifica_nada_que_ejecutar(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "   ")
            await pilot.press("f5")
            await settle(app, pilot)
            assert "Nada que ejecutar" in notices(app)
            assert s.run_calls == []

    run(go())


def test_plan_bloqueado_no_llama_run_y_muestra_razones(tmp_path):
    async def go():
        f = FakeFactory(
            session_opts={"forced": Forced(Action.BLOCK, None, "ambiente de solo lectura")}
        )
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot)
            await pilot.press("f5")
            await settle(app, pilot)
            assert s.run_calls == []
            assert isinstance(app.screen, BlockedModal)
            assert "ambiente de solo lectura" in str(app.screen.query_one("#reasons").render())
            assert any("bloqueada" in m for m in notices(app, "error"))

    run(go())


def test_confirmacion_simple_acepta_y_pasa_confirmation(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"forced": Forced(Action.CONFIRM, None, "ojo")})
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "delete from t;")
            await pilot.press("f5")
            await settle(app, pilot)
            assert isinstance(app.screen, ConfirmRunModal)
            assert s.run_calls == []
            assert not app.screen.query_one("#confirm", Button).disabled
            await pilot.click("#confirm")
            await settle(app, pilot)
            call = s.run_calls[0]
            assert call.confirmation.plan_id == call.plan.plan_id
            assert call.confirmation.typed is None

    run(go())


def test_el_tiempo_mostrado_no_incluye_la_espera_de_la_confirmacion(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"forced": Forced(Action.CONFIRM, None, "ojo")})
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            await prep(app, pilot, "delete from t;")
            await pilot.press("f5")
            await settle(app, pilot)
            await asyncio.sleep(0.6)
            await pilot.click("#confirm")
            await settle(app, pilot)
            assert app.last_elapsed is not None and app.last_elapsed < 0.3

    run(go())


def test_confirmacion_simple_cancelada_no_ejecuta(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"forced": Forced(Action.CONFIRM)})
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "delete from t;")
            await pilot.press("f5")
            await settle(app, pilot)
            await pilot.press("escape")
            await settle(app, pilot)
            assert s.run_calls == []
            assert any("cancelada" in m for m in notices(app, "warning"))
            assert app.run_state is None

    run(go())


def test_texto_exacto_habilita_confirm_y_espacio_extra_no_vale(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"forced": Forced(Action.CONFIRM_TYPING_NAME, "prod-db")})
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "drop table t;")
            await pilot.press("f5")
            await settle(app, pilot)
            modal = app.screen
            assert isinstance(modal, ConfirmRunModal)
            box, btn = modal.query_one("#typed", Input), modal.query_one("#confirm", Button)
            assert btn.disabled
            for bad in ("prod-db ", " prod-db", "PROD-DB", "prod-d", ""):
                box.value = bad
                await pilot.pause()
                assert btn.disabled, bad
            box.value = "prod-db"
            await pilot.pause()
            assert not btn.disabled
            await pilot.click("#confirm")
            await settle(app, pilot)
            assert s.run_calls[0].confirmation.typed == "prod-db"

    run(go())


def test_enter_con_texto_incorrecto_no_ejecuta(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"forced": Forced(Action.CONFIRM_TYPING_NAME, "prod-db")})
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "drop table t;")
            await pilot.press("f5")
            await settle(app, pilot)
            app.screen.query_one("#typed", Input).value = "prod-db "
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, ConfirmRunModal)
            assert s.run_calls == []

    run(go())


def test_esc_cancela_el_modal_de_confirmacion(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"forced": Forced(Action.CONFIRM_TYPING_NAME, "x")})
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "drop table t;")
            await pilot.press("f5")
            await settle(app, pilot)
            await pilot.press("escape")
            await settle(app, pilot)
            assert not isinstance(app.screen, ConfirmRunModal)
            assert s.run_calls == []

    run(go())


def test_politica_al_fallar_se_envia_y_se_ve_en_la_barra(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"fail_on": "select 2"}))
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot)
            assert "al fallar: parar" in app.status_text()[0].plain
            seen = {}
            for policy, label in (
                (OnFailure.CONTINUE, "continuar"),
                (OnFailure.ROLLBACK, "rollback"),
                (OnFailure.STOP, "parar"),
            ):
                app.set_on_failure(policy)
                assert f"al fallar: {label}" in app.status_text()[0].plain
                await pilot.press("f6")
                await settle(app, pilot)
                assert s.run_calls[-1].on_failure is policy
                seen[policy] = [ln[:5] for ln in app.results.message_lines if ln.startswith("[")]
            assert seen[OnFailure.CONTINUE] == ["[1/3]", "[2/3]", "[3/3]"]
            assert seen[OnFailure.STOP] == ["[1/3]", "[2/3]"]
            assert s.rolled_back

    run(go())


def test_cancelar_con_esc_durante_ejecucion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"latency": 5.0}))
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot)
            await pilot.press("f6")
            await wait_for(lambda: app.run_state and app.run_state.handle is not None, pilot)
            await wait_for(lambda: app.run_state.index >= 1, pilot)
            await pilot.press("escape")
            await settle(app, pilot)
            assert any("Cancelación enviada" in m for m in notices(app))
            assert any("cancelada" in m.lower() for m in notices(app, "warning"))
            assert app.run_state is None
            assert any(ln.startswith("cancelada:") for ln in app.results.message_lines)

    run(go())


def test_progreso_y_mensajes_por_sentencia_con_error(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"fail_on": "select 2"}))
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot)
            await pilot.press("f6")
            await settle(app, pilot)
            lines = app.results.message_lines
            assert lines[0].startswith("[1/3] OK")
            assert lines[1].startswith("[2/3] ERROR: boom")
            assert any(ln.startswith("con errores:") for ln in lines)
            assert app.last_elapsed is not None
            assert any("errores" in m for m in notices(app, "error"))

    run(go())


@pytest.mark.parametrize(
    ("exc", "needle"),
    [(PlanRejected("plan viejo"), "rechazó"), (SessionBusy("ocupada"), "ocupada")],
)
def test_plan_rejected_y_busy_son_notificaciones_no_traceback(tmp_path, exc, needle):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot)
            s.reject = exc
            await pilot.press("f5")
            await settle(app, pilot)
            assert any(needle in m for m in notices(app, "error"))
            assert app.run_state is None

    run(go())


def test_error_en_plan_se_notifica(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot)
            s.plan_exc = RuntimeError("parser roto")
            await pilot.press("f5")
            await settle(app, pilot)
            assert any("parser roto" in m for m in notices(app, "error"))
            assert s.run_calls == []

    run(go())


def test_no_se_ejecuta_dos_veces_a_la_vez(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"latency": 5.0}))
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot)
            await pilot.press("f6")
            await wait_for(lambda: app.run_state and app.run_state.handle is not None, pilot)
            await pilot.press("f6")
            await pilot.pause()
            assert len(s.run_calls) == 1
            assert any("en curso" in m for m in notices(app, "warning"))
            await pilot.press("escape")
            await settle(app, pilot)
            assert app.run_state is None

    run(go())

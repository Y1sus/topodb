# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Regresiones de la Fase 3: índice base 1, cursor cerrado y cancelación de contraseña.
from fake_session import FakeFactory
from tdb_session.api import ConnectCancelled, PasswordCancelled
from tdb_tui.screens import PasswordModal
from tui_helpers import SIZE, make_app, notices, open_conn, run, settle, wait_for

MIXED = "create table a (x int);\nselect 1;\ncreate table b (x int);"


async def prep(app, pilot, script):
    await open_conn(app, pilot, "loc", script)
    return app.sessions["loc"]


def test_indice_mostrado_es_base_1_en_mensajes_y_barra(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            s = await prep(app, pilot, MIXED)
            s.pause_at = 3
            s.release.clear()
            await pilot.press("f6")
            await wait_for(lambda: app.run_state and app.run_state.index >= 2, pilot)
            bar = app.status_text()[0].plain
            assert "ejecutando 2/3" in bar and "ejecutando 0/" not in bar
            s.release.set()
            await settle(app, pilot)
            tags = [ln[:5] for ln in app.results.message_lines if ln.startswith("[")]
            assert tags == ["[1/3]", "[2/3]", "[3/3]"]
            assert any("completada: 3/3" in ln for ln in app.results.message_lines)

    run(go())


def test_cursor_cerrado_por_sentencias_posteriores_no_se_lee_ni_es_error(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            s = await prep(app, pilot, MIXED)
            await pilot.press("f6")
            await settle(app, pilot)
            cursor = s.cursors[0]
            assert cursor.closed
            assert cursor.fetch_calls == []
            assert not notices(app, "error")
            info = [m for m in notices(app, "information") if "ya no está disponible" in m]
            assert info and "sentencia 2" in info[0]

    run(go())


def test_cursor_cerrado_por_rollback_final_no_es_error(tmp_path):
    async def go():
        from tdb_session.api import OnFailure

        app = make_app(tmp_path, FakeFactory(session_opts={"fail_on": "table b"}))
        async with app.run_test(size=SIZE) as pilot:
            s = await prep(app, pilot, MIXED)
            app.set_on_failure(OnFailure.ROLLBACK)
            await pilot.press("f6")
            await settle(app, pilot)
            assert s.cursors[0].closed and s.cursors[0].fetch_calls == []
            assert not [m for m in notices(app, "error") if "leer el resultado" in m]

    run(go())


def test_cursor_vigente_de_la_ultima_sentencia_se_sigue_mostrando(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await prep(app, pilot, "create table a (x int);\nselect 1;")
            await pilot.press("f6")
            await settle(app, pilot)
            assert len(app.results.rows) == 5
            assert not notices(app, "error")

    run(go())


def test_cursor_cerrado_genuino_al_paginar_si_se_informa(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            s = await prep(app, pilot, "select 1;")
            app.page_size = 2
            await pilot.press("f6")
            await settle(app, pilot)
            assert app.results.has_more
            s.cursors[0].close()
            app.notifications_log.clear()
            app.action_next_page()
            await settle(app, pilot)
            assert any("No se pudo cargar la página" in m for m in notices(app, "error"))

    run(go())


def test_cancelar_contrasena_es_cancelacion_con_connect_cancelled(tmp_path):
    async def go():
        f = FakeFactory(password=True)
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await wait_for(lambda: isinstance(app.screen, PasswordModal), pilot)
            await pilot.press("escape")
            await settle(app, pilot)
            assert f.prompt_error == "PasswordCancelled"
            warn = notices(app, "warning")
            assert any("Conexión '" in m and "cancelada" in m for m in warn)
            assert not notices(app, "error")
            assert not any("No se pudo conectar" in m for m in notices(app))
            assert app.sessions == {} and not app.connecting

    run(go())


def test_connect_cancelled_sin_causa_tambien_es_cancelacion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(fail=ConnectCancelled("cancelada")))
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await settle(app, pilot)
            assert any("cancelada" in m for m in notices(app, "warning"))
            assert not notices(app, "error")
            assert not app.connecting

    run(go())


def test_password_cancelled_en_la_cadena_es_cancelacion(tmp_path):
    async def go():
        try:
            try:
                raise PasswordCancelled("x")
            except PasswordCancelled as inner:
                raise RuntimeError("envuelto") from inner
        except RuntimeError as exc:
            err = exc
        app = make_app(tmp_path, FakeFactory(fail=err))
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await settle(app, pilot)
            assert any("cancelada" in m for m in notices(app, "warning"))
            assert not notices(app, "error")

    run(go())

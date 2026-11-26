# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# EXPLAIN y EXPLAIN ANALYZE: texto por motor y paso obligado por plan, confirmación y guardia.
import pytest
from fake_session import FakeFactory, Forced
from tdb_contracts import Action, Engine
from tdb_session.api import Scope
from tdb_tui.explain import explain_text, first_word, pick_statement, split_spans
from tdb_tui.screens import BlockedModal, ChoiceModal, ConfirmRunModal
from tui_helpers import SIZE, make_app, notices, open_conn, run, settle, wait_for

# ------------------------------------------------------------------ unidades


@pytest.mark.parametrize(
    ("engine", "analyze", "esperado"),
    [
        (Engine.MYSQL, False, "EXPLAIN select 1"),
        (Engine.MARIADB, False, "EXPLAIN select 1"),
        (Engine.POSTGRESQL, False, "EXPLAIN select 1"),
        (Engine.MYSQL, True, "EXPLAIN ANALYZE select 1"),
        (Engine.MARIADB, True, "ANALYZE select 1"),
        (Engine.POSTGRESQL, True, "EXPLAIN (ANALYZE, BUFFERS) select 1"),
    ],
)
def test_texto_explain_por_motor(engine, analyze, esperado):
    assert explain_text(engine, "select 1", analyze=analyze) == esperado


def test_split_respeta_cadenas_comentarios_y_dollar_quoting():
    script = "select 'a;b'; -- x; y\nselect \"c;d\"; /* ; */ select 1"
    parts = [script[a:b].strip() for a, b in split_spans(script)]
    assert parts == ["select 'a;b';", '-- x; y\nselect "c;d";', "/* ; */ select 1"]
    pg = "do $f$ select 1; $f$; select 2;"
    assert [pg[a:b].strip() for a, b in split_spans(pg, Engine.POSTGRESQL)] == [
        "do $f$ select 1; $f$;",
        "select 2;",
    ]


def test_pick_usa_cursor_seleccion_y_rechaza_varias():
    script = "select 1;\ndelete from t where id = 1;\n"
    assert pick_statement(script, 0, 0, 3).text == "select 1"
    assert pick_statement(script, 0, 0, 20).text == "delete from t where id = 1"
    assert pick_statement(script, 0, 0, len(script)).text == "delete from t where id = 1"
    assert pick_statement(script, 10, 23, 0).text == "delete from t"
    assert "una sola" in pick_statement(script, 0, len(script), 0).error
    assert pick_statement("  ;; ", 0, 0, 1).error
    assert pick_statement("-- nada", 0, 0, 2).error


def test_first_word_ignora_comentarios():
    assert first_word("/* c */ -- d\n  SeLeCt 1") == "select"
    assert first_word("") == ""


# ------------------------------------------------------------------------ UI


def test_explain_envia_el_texto_exacto_por_el_mismo_flujo(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, text="select 1;\nselect * from users;")
            ed.move_cursor((1, 3))
            await pilot.press("f7")
            await settle(app, pilot)
            s = app.sessions["loc"]
            assert [c.script for c in s.plan_calls] == ["EXPLAIN select * from users"]
            assert s.plan_calls[0].scope is Scope.ALL
            assert len(s.run_calls) == 1
            assert app.results.source == ("loc", "EXPLAIN select * from users", None)
            assert app.results.rows

    run(go())


def test_explain_analyze_pide_aviso_y_envia_el_texto_de_mysql(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, text="select 1;")
            await pilot.press("shift+f7")
            await pilot.pause()
            assert isinstance(app.screen, ChoiceModal)
            assert "ejecuta" in app.screen._title.lower()
            assert app.sessions["loc"].plan_calls == []
            await pilot.click("#yes")
            await settle(app, pilot)
            assert app.sessions["loc"].plan_calls[0].script == "EXPLAIN ANALYZE select 1"

    run(go())


def test_explain_analyze_cancelar_el_aviso_no_planifica(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, text="select 1;")
            await pilot.press("shift+f7")
            await pilot.pause()
            await pilot.press("escape")
            await settle(app, pilot)
            s = app.sessions["loc"]
            assert s.plan_calls == [] and s.run_calls == []
            assert any("EXPLAIN ANALYZE cancelado" in m for m in notices(app, "warning"))

    run(go())


def test_explain_analyze_en_postgresql_usa_buffers(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "prod", text="select 1;")
            assert ed.conn_id == "prod"
            await pilot.press("shift+f7")
            await pilot.pause()
            await pilot.click("#yes")
            await settle(app, pilot)
            assert app.sessions["prod"].plan_calls[0].script == (
                "EXPLAIN (ANALYZE, BUFFERS) select 1"
            )

    run(go())


@pytest.mark.parametrize("text", ["drop table t;", "create table t (a int);", "show tables;"])
def test_explain_no_aplica_a_otras_sentencias(tmp_path, text):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, text=text)
            await pilot.press("f7")
            await settle(app, pilot)
            assert app.sessions["loc"].plan_calls == []
            assert any("EXPLAIN no aplica" in m for m in notices(app, "warning"))

    run(go())


def test_explain_sin_sesion_o_vacio_notifica(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("f7")
            await settle(app, pilot)
            assert any("No hay sesión" in m for m in notices(app, "warning"))
            await open_conn(app, pilot, text="  ")
            await pilot.press("f7")
            await settle(app, pilot)
            assert any("EXPLAIN no aplica" in m for m in notices(app, "warning"))

    run(go())


def test_analyze_de_un_delete_sin_where_pide_confirmacion_y_cancelar_no_ejecuta(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, text="delete from users;")
            await pilot.press("shift+f7")
            await pilot.pause()
            await pilot.click("#yes")
            await wait_for(lambda: isinstance(app.screen, ConfirmRunModal), pilot)
            await pilot.press("escape")
            await settle(app, pilot)
            s = app.sessions["loc"]
            assert s.plan_calls[0].script == "EXPLAIN ANALYZE delete from users"
            assert s.run_calls == [] and s.executed == []
            assert len(s.declined) == 1

    run(go())


def test_analyze_de_un_delete_confirmado_si_ejecuta_con_la_confirmacion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, text="delete from users;")
            await pilot.press("shift+f7")
            await pilot.pause()
            await pilot.click("#yes")
            await wait_for(lambda: isinstance(app.screen, ConfirmRunModal), pilot)
            await pilot.click("#confirm")
            await settle(app, pilot)
            s = app.sessions["loc"]
            assert len(s.run_calls) == 1
            assert s.run_calls[0].confirmation.plan_id == s.run_calls[0].plan.plan_id

    run(go())


def test_analyze_de_un_delete_bloqueado_nunca_llama_run(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"forced": Forced(Action.BLOCK, None, "producción")})
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, text="delete from users where id = 1;")
            await pilot.press("shift+f7")
            await pilot.pause()
            await pilot.click("#yes")
            await wait_for(lambda: isinstance(app.screen, BlockedModal), pilot)
            s = app.sessions["loc"]
            assert s.run_calls == [] and s.executed == []
            assert any("bloqueada" in m for m in notices(app, "error"))

    run(go())


def test_explain_simple_de_un_delete_no_pide_confirmacion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, text="delete from users;")
            await pilot.press("f7")
            await settle(app, pilot)
            s = app.sessions["loc"]
            assert s.plan_calls[0].script == "EXPLAIN delete from users"
            assert len(s.run_calls) == 1

    run(go())

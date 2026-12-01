# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Al reabrir vuelven las marcas (sin tiempos) y los avisos; nada de producción llega al disco.
from __future__ import annotations

from fake_session import FakeFactory
from tdb_tui import session_state as S
from tdb_tui.marks import MarkState
from tui_helpers import (
    SIZE,
    make_app,
    notices,
    open_conn,
    run,
    settle,
    wait_for,
    write_config,
)


def state_text(tmp_path) -> str:
    return (tmp_path / "state" / "session.toml").read_text(encoding="utf-8")


def test_marcas_y_avisos_ida_y_vuelta_y_lo_danado_no_cuesta_las_consolas():
    mark = S.SavedMark(0, 8, "ab", "error", "d", 'm "x"\n', ("w1", "w2"), 3, "loc / app")
    state = S.SessionState(
        has_tree=True,
        consoles=(S.ConsoleState("loc", "select 1", 0, 0, "app", (mark,)),),
        notices=(S.SavedNotice('hola "tú"', "error", "t", 5.5, "Local"),),
    )
    text = S.dump_state(state)
    assert S.parse_state(text) == state
    broken = text.replace("start = 0", 'start = "x"').replace("at = 5.5", 'at = "ayer"')
    loaded = S.parse_state(broken)
    assert loaded.consoles[0].text == "select 1" and loaded.consoles[0].marks == ()
    assert loaded.notices[0].at == 0.0


async def session_of(tmp_path, pilot_body):
    app = make_app(tmp_path, FakeFactory())
    app.state_delay, app.state_poll = 0.05, 0.02
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(lambda: app.state_saved is not None, pilot)
        await pilot_body(app, pilot)
        await pilot.press("ctrl+q")


def test_al_reabrir_vuelven_las_marcas_sin_tiempos_y_los_avisos_como_leidos(tmp_path):
    async def first(app, pilot):
        ed = await open_conn(app, pilot, "loc", "select 1;")
        ed.focus()
        await pilot.press("f5")
        await wait_for(lambda: app.run_state is None and ed.marks.marks, pilot)
        await settle(app, pilot)
        app.notify("aviso de la vez anterior", severity="warning")

    async def go():
        await session_of(tmp_path, first)
        again = make_app(tmp_path, FakeFactory())
        async with again.run_test(size=SIZE) as pilot:
            await settle(again, pilot)
            ed = again.active_editor()
            (mark,) = ed.marks.marks
            assert mark.state is MarkState.OK and mark.elapsed is None and mark.time_text(0) == ""
            old = [n for n in again.notifications_log if n.message == "aviso de la vez anterior"]
            assert old and old[0].read and old[0].severity == "warning"
            await pilot.press("f5")  # conectar no borra lo restaurado de otra sentencia
            await wait_for(lambda: "loc" in again.sessions, pilot)
            await settle(again, pilot)
            assert ed.marks.marks

    run(go())


def test_nada_de_produccion_llega_al_archivo(tmp_path):
    async def first(app, pilot):
        ed = await open_conn(app, pilot, "prod", "select 42;")
        ed.focus()
        await pilot.press("f5")  # un SELECT en producción no pide confirmación
        await wait_for(lambda: app.run_state is None and ed.marks.marks, pilot)
        await settle(app, pilot)
        app.notify("secreto de producción 42")
        assert ed.marks.marks and any("producción 42" in m for m in notices(app))

    async def go():
        await session_of(tmp_path, first)
        text = state_text(tmp_path)
        assert "[[consoles.marks]]" not in text and "producción 42" not in text
        assert "select 42" not in text

    run(go())


def test_con_la_opcion_las_marcas_de_produccion_vuelven_con_sus_mensajes(tmp_path):
    """Con `restore_production_text` se guardan las marcas; al quitarla no se reponen y salen
    del archivo en el siguiente guardado. Los avisos de producción no se guardan nunca."""
    cfg = write_config(tmp_path / "cfg")
    theme = cfg / "theme.toml"
    theme.write_text("restore_production_text = true\n", encoding="utf-8")

    def app_for():
        app = make_app(tmp_path, FakeFactory(session_opts={"fail_on": "42"}), config_path=cfg)
        app.state_delay, app.state_poll = 0.05, 0.02
        return app

    async def go():
        app = app_for()
        async with app.run_test(size=SIZE) as pilot:
            await wait_for(lambda: app.state_saved is not None, pilot)
            ed = await open_conn(app, pilot, "prod", "select 42;")
            ed.focus()
            await pilot.press("f5")
            await wait_for(lambda: app.run_state is None and ed.marks.marks, pilot)
            await settle(app, pilot)
            app.notify("secreto de producción 42")
            await pilot.press("ctrl+q")
        text = state_text(tmp_path)
        assert "[[consoles.marks]]" in text and 'message = "boom: error simulado"' in text
        assert "producción 42" not in text

        again = app_for()
        async with again.run_test(size=SIZE) as pilot:
            await settle(again, pilot)
            (mark,) = again.active_editor().marks.marks
            assert mark.state is MarkState.ERROR and mark.message.startswith("boom")
            await pilot.press("ctrl+q")

        theme.write_text("restore_production_text = false\n", encoding="utf-8")
        off = app_for()
        async with off.run_test(size=SIZE) as pilot:
            await wait_for(lambda: off.state_saved is not None, pilot)
            await settle(off, pilot)
            assert off.active_editor().marks.marks == []
            await off.action_new_tab()  # un cambio guardable provoca la escritura
            await pilot.press("ctrl+q")
        assert "[[consoles.marks]]" not in state_text(tmp_path)

    run(go())

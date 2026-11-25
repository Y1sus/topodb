# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Exportar todo el resultado: modal, formato, ruta, sobrescritura, guardia, progreso y cancelación.
import csv
import io
import json

from fake_session import FakeFactory, Forced
from tdb_contracts import Action, Column
from tdb_session.api import ExportFormat, PlanRejected
from tdb_tui.app import size_text
from tdb_tui.export_screen import ExportAllModal, with_extension
from tdb_tui.screens import BlockedModal, ChoiceModal, ConfirmRunModal
from textual.widgets import Input, RadioButton
from tui_helpers import SIZE, make_app, notices, open_conn, run, settle, wait_for, wait_screen


async def with_result(app, pilot, text="select * from users;"):
    ed = await open_conn(app, pilot, text=text)
    await pilot.press("f5")
    await settle(app, pilot)
    await wait_for(lambda: app.results.source is not None, pilot)
    return ed


async def open_modal(app, pilot):
    app.action_export_all()
    return await wait_screen(app, pilot, ExportAllModal, "#ea-path")


async def finish(app, pilot):
    await wait_for(lambda: app.export_state is None, pilot)
    await settle(app, pilot)


def test_extension_sigue_al_formato():
    assert with_extension("/x/a.csv", "json") == "/x/a.json"
    assert with_extension("/x/a.tar", "json") == "/x/a.tar"
    assert with_extension("/x.d/a", "json") == "/x.d/a"


def test_size_text():
    assert size_text(12) == "12 B" and size_text(2048) == "2.0 KB"


def test_sin_resultado_avisa(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("ctrl+shift+e")
            await pilot.pause()
            assert any("No hay un resultado" in m for m in notices(app, "warning"))

    run(go())


def test_exporta_todo_con_la_sentencia_del_resultado_y_notifica(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"export_rows": 25}))
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            modal = await open_modal(app, pilot)
            dest = tmp_path / "salida" / "todo.csv"
            modal.query_one("#ea-path", Input).value = str(dest)
            await pilot.click("#ea-ok")
            await finish(app, pilot)
            s = app.sessions["loc"]
            assert s.plan_calls[-1].script == "select * from users;"
            call = s.export_calls[0]
            assert (call.path, call.fmt, call.overwrite) == (dest, ExportFormat.CSV, False)
            rows = list(csv.reader(io.StringIO(dest.read_text(), newline="")))
            assert len(rows) == 26 and rows[0] == ["id", "name"]
            assert any(f"Exportado 25 filas a {dest}" in m for m in notices(app, "information"))

    run(go())


def test_ruta_por_defecto_usa_conexion_y_fecha_y_formatos(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            modal = await open_modal(app, pilot)
            box = modal.query_one("#ea-path", Input)
            assert box.value.startswith(str(tmp_path / "exports" / "loc-"))
            assert box.value.endswith(".csv")
            modal.query_one("#ea-ndjson", RadioButton).value = True
            await pilot.pause()
            assert box.value.endswith(".ndjson") and modal.fmt == "ndjson"
            await pilot.click("#ea-ok")
            await finish(app, pilot)
            call = app.sessions["loc"].export_calls[0]
            assert call.fmt is ExportFormat.NDJSON
            lines = call.path.read_text().splitlines()
            assert json.loads(lines[0]) == {"id": 0, "name": "row0"}

    run(go())


def test_json_valido(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            modal = await open_modal(app, pilot)
            modal.query_one("#ea-json", RadioButton).value = True
            await pilot.pause()
            await pilot.click("#ea-ok")
            await finish(app, pilot)
            path = app.sessions["loc"].export_calls[0].path
            assert len(json.loads(path.read_text())) == 5

    run(go())


def test_si_existe_pide_confirmar_y_cancelar_no_exporta(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            dest = tmp_path / "ya.csv"
            dest.write_text("original")
            modal = await open_modal(app, pilot)
            modal.query_one("#ea-path", Input).value = str(dest)
            await pilot.click("#ea-ok")
            await pilot.pause()
            assert isinstance(app.screen, ChoiceModal)
            await pilot.click("#no")
            await pilot.pause()
            assert isinstance(app.screen, ExportAllModal)
            await pilot.press("escape")
            await settle(app, pilot)
            assert app.sessions["loc"].export_calls == []
            assert dest.read_text() == "original"
            assert any("Exportación cancelada" in m for m in notices(app, "warning"))

    run(go())


def test_sobrescribir_confirmado_pasa_overwrite(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            dest = tmp_path / "ya.csv"
            dest.write_text("original")
            modal = await open_modal(app, pilot)
            modal.query_one("#ea-path", Input).value = str(dest)
            await pilot.click("#ea-ok")
            await pilot.pause()
            await pilot.click("#yes")
            await finish(app, pilot)
            assert app.sessions["loc"].export_calls[0].overwrite is True
            assert "id,name" in dest.read_text()

    run(go())


def test_ruta_vacia_o_directorio_se_rechaza_en_el_modal(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            modal = await open_modal(app, pilot)
            box = modal.query_one("#ea-path", Input)
            box.value = ""
            await pilot.click("#ea-ok")
            await pilot.pause()
            assert "ruta" in str(modal.query_one("#ea-error").render())
            box.value = str(tmp_path)
            modal.submit()
            await pilot.pause()
            assert isinstance(app.screen, ExportAllModal)
            assert "directorio" in str(modal.query_one("#ea-error").render())
            assert app.sessions["loc"].export_calls == []

    run(go())


def test_esc_en_el_modal_cancela_y_notifica(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            await open_modal(app, pilot)
            await pilot.press("escape")
            await settle(app, pilot)
            assert app.sessions["loc"].export_calls == []
            assert any("Exportación cancelada" in m for m in notices(app, "warning"))

    run(go())


def test_progreso_en_la_barra_y_esc_cancela_sin_dejar_archivo(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"export_rows": 5000, "export_latency": 0.02})
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            modal = await open_modal(app, pilot)
            dest = tmp_path / "grande.csv"
            modal.query_one("#ea-path", Input).value = str(dest)
            await pilot.click("#ea-ok")
            await wait_for(lambda: app.export_state and app.export_state.rows >= 30, pilot)
            assert "exportando" in app.status_text()[0].plain
            await pilot.press("escape")
            await finish(app, pilot)
            assert not dest.exists()
            assert any("Exportación cancelada" in m for m in notices(app, "warning"))
            assert "exportando" not in app.status_text()[0].plain

    run(go())


def test_no_se_puede_ejecutar_ni_exportar_dos_veces_a_la_vez(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"export_rows": 5000, "export_latency": 0.02})
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            ed = await with_result(app, pilot)
            modal = await open_modal(app, pilot)
            modal.query_one("#ea-path", Input).value = str(tmp_path / "a.csv")
            await pilot.click("#ea-ok")
            await wait_for(lambda: app.export_state and app.export_state.handle, pilot)
            ed.focus()
            await pilot.press("f5")
            await pilot.pause()
            app.action_export_all()
            await pilot.pause()
            assert any("exportación en curso" in m for m in notices(app, "warning"))
            await pilot.press("escape")
            await finish(app, pilot)

    run(go())


def test_plan_bloqueado_no_exporta(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            s = app.sessions["loc"]
            s.forced = Forced(Action.BLOCK, None, "solo lectura")
            modal = await open_modal(app, pilot)
            modal.query_one("#ea-path", Input).value = str(tmp_path / "b.csv")
            await pilot.click("#ea-ok")
            await wait_for(lambda: isinstance(app.screen, BlockedModal), pilot)
            assert s.export_calls == [] and app.export_state is None
            assert not (tmp_path / "b.csv").exists()
            assert any("Exportación bloqueada" in m for m in notices(app, "error"))

    run(go())


def test_plan_con_confirmacion_cancelado_no_exporta_y_se_registra(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            s = app.sessions["loc"]
            s.forced = Forced(Action.CONFIRM, None, "grande")
            modal = await open_modal(app, pilot)
            modal.query_one("#ea-path", Input).value = str(tmp_path / "c.csv")
            await pilot.click("#ea-ok")
            await wait_for(lambda: isinstance(app.screen, ConfirmRunModal), pilot)
            await pilot.press("escape")
            await finish(app, pilot)
            assert s.export_calls == [] and len(s.declined) == 1
            assert any("Exportación cancelada" in m for m in notices(app, "warning"))

    run(go())


def test_plan_con_confirmacion_aceptada_exporta_con_la_confirmacion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            s = app.sessions["loc"]
            s.forced = Forced(Action.CONFIRM, None, "grande")
            modal = await open_modal(app, pilot)
            modal.query_one("#ea-path", Input).value = str(tmp_path / "d.csv")
            await pilot.click("#ea-ok")
            await wait_for(lambda: isinstance(app.screen, ConfirmRunModal), pilot)
            await pilot.click("#confirm")
            await finish(app, pilot)
            call = s.export_calls[0]
            assert call.confirmation.plan_id == call.plan.plan_id
            assert (tmp_path / "d.csv").exists()

    run(go())


def test_errores_de_la_sesion_y_del_archivo_notifican(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            s = app.sessions["loc"]
            s.reject = PlanRejected("plan viejo")
            modal = await open_modal(app, pilot)
            modal.query_one("#ea-path", Input).value = str(tmp_path / "e.csv")
            await pilot.click("#ea-ok")
            await finish(app, pilot)
            assert any("rechazó el plan" in m for m in notices(app, "error"))
            assert app.export_state is None
            s.reject = None
            blocker = tmp_path / "archivo"
            blocker.write_text("x")
            modal = await open_modal(app, pilot)
            modal.query_one("#ea-path", Input).value = str(blocker / "sub" / "f.csv")
            await pilot.click("#ea-ok")
            await finish(app, pilot)
            assert any("No se pudo exportar" in m for m in notices(app, "error"))

    run(go())


def test_la_sesion_cerrada_avisa(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_result(app, pilot)
            app.sessions.pop("loc")
            app.action_export_all()
            await pilot.pause()
            assert any("ya no está abierta" in m for m in notices(app, "warning"))

    run(go())


def test_menu_de_resultados_ofrece_exportar_todo(tmp_path):
    from tdb_tui.app import TdbApp

    assert ("export_all", "Exportar todo el resultado…") in TdbApp.menu_items("results")


def test_exportar_lo_cargado_usa_el_formato_unificado(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.results.set_result(
                (Column("a", "int"), Column("b", "bool")),
                [(1, True), (2, False), (3, None)],
                False,
                None,
            )
            app.export("json")
            app.export("csv")
            await settle(app, pilot)
            out = sorted((tmp_path / "exports").iterdir())
            assert [p.suffix for p in out] == [".csv", ".json"]
            assert "1,true" in out[0].read_text() and "2,false" in out[0].read_text()
            assert json.loads(out[1].read_text())[0] == {"a": 1, "b": True}

    run(go())

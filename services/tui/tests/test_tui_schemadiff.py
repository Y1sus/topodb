# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Comparar esquemas: dos conexiones abiertas, snapshots en workers, informe, copiar y guardar.
import time

from fake_session import FakeFactory
from tdb_contracts import ColumnSchema, Engine, SchemaSnapshot, TableSchema
from tdb_tui.diff_screen import SchemaDiffScreen, SchemaPickModal
from textual.widgets import Input, Select
from tui_helpers import (
    SCALE,
    SIZE,
    make_app,
    notices,
    open_conn,
    run,
    settle,
    wait_for,
    wait_screen,
    write_config,
)

TWO_MYSQL = """
schema_version = 4

[[environments]]
name = "local"
color = "#00aa00"
policy = "open"

[[connections]]
id = "dev"
name = "Develop"
folder = "Develop"
engine = "mysql"
host = "h1"
port = 3306
user = "u"
environment = "local"
secret_ref = "tdb/dev"

[[connections]]
id = "pro"
name = "Production"
folder = "Production"
engine = "mysql"
host = "h2"
port = 3306
user = "u"
environment = "local"
secret_ref = "tdb/pro"
"""
POLICIES = """
schema_version = 4

[policies.open]
delete_without_where = "confirm"
"""


def snap(*cols, db="app", engine=Engine.MYSQL):
    cs = tuple(ColumnSchema(n, t) for n, t in (cols or (("id", "int"), ("email", "text"))))
    return SchemaSnapshot(engine, db, (TableSchema("users", cs),))


def two_app(tmp_path):
    cfg = write_config(tmp_path / "cfg2", TWO_MYSQL, POLICIES)
    return make_app(tmp_path, FakeFactory(), config_path=cfg)


async def open_both(app, pilot):
    await open_conn(app, pilot, "dev")
    await open_conn(app, pilot, "pro")


async def pick(app, pilot):
    app.action_schema_diff()
    return await wait_screen(app, pilot, SchemaPickModal, "#sd-ok")


def test_diferencias_se_muestran_con_resumen_copiar_y_guardar(tmp_path):
    async def go():
        app = two_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_both(app, pilot)
            app.sessions["pro"].snapshots[None] = snap(
                ("id", "int"), ("email", "text"), ("x", "int")
            )
            modal = await pick(app, pilot)
            assert modal.query_one("#sd-left", Select).value == "dev"
            assert modal.query_one("#sd-right", Select).value == "pro"
            modal.query_one("#sd-left", Select).value = "dev"
            modal.query_one("#sd-right", Select).value = "pro"
            await pilot.click("#sd-ok")
            screen = await wait_screen(app, pilot, SchemaDiffScreen, "#sd-report")
            assert "Develop (app)" in screen.summary and "Production (app)" in screen.summary
            assert "3 cambios" in screen.summary and "columna" in screen.summary
            assert "users" in screen.report and "x" in screen.report
            await pilot.click("#sd-copy")
            await settle(app, pilot)
            assert app.clipboard == screen.report
            screen._do_save()
            await settle(app, pilot)
            [out] = list((tmp_path / "exports").glob("esquema-*.txt"))
            assert out.read_text() == screen.report
            assert any(str(out) in m for m in notices(app))
            assert any("3 diferencias" in m for m in notices(app))
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, SchemaDiffScreen)

    run(go())


def test_sin_diferencias_solo_notifica(tmp_path):
    async def go():
        app = two_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_both(app, pilot)
            await pick(app, pilot)
            await pilot.click("#sd-ok")
            await wait_for(lambda: any("Sin diferencias" in m for m in notices(app)), pilot)
            assert not isinstance(app.screen, SchemaDiffScreen)

    run(go())


def test_motores_distintos_avisan_sin_pedir_snapshots(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            await open_conn(app, pilot, "prod")
            await pick(app, pilot)
            await pilot.click("#sd-ok")
            await settle(app, pilot)
            assert any("motores distintos" in m for m in notices(app, "error"))
            assert app.sessions["loc"].snapshot_calls == []
            assert app.sessions["prod"].snapshot_calls == []

    run(go())


def test_misma_conexion_con_dos_bases_pide_los_snapshots_en_serie(tmp_path):
    async def go():
        app = two_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "dev")
            s = app.sessions["dev"]
            s.snapshots["a"] = snap(db="a")
            s.snapshots["b"] = snap(("id", "int"), db="b")
            modal = await pick(app, pilot)
            await pilot.click("#sd-ok")
            await pilot.pause()
            assert isinstance(app.screen, SchemaPickModal)
            assert "distintas" in str(modal.query_one("#sd-error").render())
            modal.query_one("#sd-left-db", Input).value = "a"
            modal.query_one("#sd-right-db", Input).value = "b"
            modal.submit()
            await wait_screen(app, pilot, SchemaDiffScreen, "#sd-report")
            assert s.snapshot_calls == ["a", "b"]
            assert "email" in app.screen.report

    run(go())


def test_error_al_leer_un_esquema_notifica(tmp_path):
    async def go():
        app = two_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_both(app, pilot)
            app.sessions["pro"].fail_calls["schema_snapshot"] = RuntimeError("sin permiso")
            await pick(app, pilot)
            await pilot.click("#sd-ok")
            await wait_for(
                lambda: any("No se pudo leer el esquema" in m for m in notices(app)), pilot
            )
            assert any("sin permiso" in m for m in notices(app, "error"))
            assert not isinstance(app.screen, SchemaDiffScreen)

    run(go())


def test_los_snapshots_no_bloquean_la_ui(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"meta_delay": 0.8 * SCALE})
        cfg = write_config(tmp_path / "cfg2", TWO_MYSQL, POLICIES)
        app = make_app(tmp_path, f, config_path=cfg)
        async with app.run_test(size=SIZE) as pilot:
            await open_both(app, pilot)
            await pick(app, pilot)
            t0 = time.perf_counter()
            await pilot.click("#sd-ok")
            await pilot.pause()
            assert time.perf_counter() - t0 < 0.6 * SCALE  # menos de lo que tarda un esquema
            assert any("Leyendo los esquemas" in m for m in notices(app))
            await wait_for(lambda: any("Sin diferencias" in m for m in notices(app)), pilot, 3)

    run(go())


def test_cancelar_y_sin_sesiones(tmp_path):
    async def go():
        app = two_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("ctrl+shift+d")
            await pilot.pause()
            assert any("Abre al menos una conexión" in m for m in notices(app, "warning"))
            await open_both(app, pilot)
            await pick(app, pilot)
            await pilot.press("escape")
            await pilot.pause()
            assert any("Comparación cancelada" in m for m in notices(app, "warning"))

    run(go())

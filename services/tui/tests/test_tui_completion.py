# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Autocompletado: catálogo con caché que carga en workers, ventana flotante y teclas.
import threading
import time

from fake_session import FakeFactory
from tdb_contracts import Engine
from tdb_session import SessionBusy
from tdb_tui.autocomplete import SessionCatalog
from tui_helpers import SCALE, SIZE, make_app, notices, open_conn, run, settle, wait_for


class Manual:
    """spawn que difiere la carga hasta `flush()`, para ver el estado intermedio."""

    def __init__(self):
        self.jobs = []

    def __call__(self, fn, ok, err):
        self.jobs.append((fn, ok, err))

    def flush(self):
        while self.jobs:
            self.step()

    def step(self):
        fn, ok, err = self.jobs.pop(0)
        try:
            value = fn()
        except BaseException as exc:  # noqa: BLE001
            err(exc)
        else:
            ok(value)


class Meta:
    def __init__(self):
        self.calls = []
        self.fail = None

    def list_databases(self):
        self.calls.append("dbs")
        return ["app", "other"]

    def list_tables(self, database=None):
        self.calls.append(("tables", database))
        if self.fail:
            raise self.fail
        return ["users", "orders"]

    def describe(self, table, database=None):
        from tdb_contracts import Column

        self.calls.append(("describe", table, database))
        return [Column("id", "int"), Column("email", "text")]


def make_catalog():
    spawn, loaded, errors = Manual(), [], []
    meta = Meta()
    cat = SessionCatalog(meta, spawn, lambda: loaded.append(1), errors.append)
    return cat, meta, spawn, loaded, errors


# ------------------------------------------------------------------ catálogo


def test_el_catalogo_responde_al_instante_y_carga_en_segundo_plano():
    cat, meta, spawn, loaded, _ = make_catalog()
    assert cat.tables() == [] and cat.databases() == [] and cat.columns("users") == []
    assert meta.calls == [] and cat.loading and len(spawn.jobs) == 1
    spawn.flush()
    assert loaded == [1, 1, 1] and not cat.loading
    assert cat.tables() == ["users", "orders"] and cat.databases() == ["app", "other"]
    assert cat.columns("users") == ["id", "email"]
    n = len(meta.calls)
    cat.tables(), cat.columns("users")
    assert len(meta.calls) == n and spawn.jobs == []


def test_las_cargas_se_serializan_y_sessionbusy_no_marca_fallo():
    cat, _, spawn, loaded, errors = make_catalog()
    cat.tables(), cat.databases(), cat.columns("users")
    assert len(spawn.jobs) == 1
    spawn.step()
    assert len(spawn.jobs) == 1
    spawn.jobs[0] = (lambda: (_ for _ in ()).throw(SessionBusy("ocupada")), *spawn.jobs[0][1:])
    spawn.step()
    assert errors == [] and cat.busy_skips == 1 and len(spawn.jobs) == 1
    spawn.flush()
    assert cat.columns("users") == ["id", "email"] and cat.databases() == []
    cat.databases()
    spawn.flush()
    assert cat.databases() == ["app", "other"] and errors == []


def test_no_duplica_cargas_pendientes_y_cuenta_fallos():
    cat, _, spawn, _, _ = make_catalog()
    cat.tables(), cat.tables(), cat.tables()
    assert len(spawn.jobs) == 1 and cat.misses == 3


def test_invalidar_descarta_cache_y_cargas_en_vuelo():
    cat, meta, spawn, loaded, _ = make_catalog()
    cat.tables()
    cat.invalidate()
    spawn.flush()
    assert loaded == [] and cat._tables == {}
    cat.tables()
    spawn.flush()
    assert cat.tables() == ["users", "orders"]
    cat.invalidate()
    assert cat._tables == {} and cat.generation == 2


def test_un_fallo_se_reporta_una_vez_y_no_se_reintenta_hasta_invalidar():
    cat, meta, spawn, _, errors = make_catalog()
    meta.fail = RuntimeError("sin permiso")
    cat.tables()
    spawn.flush()
    assert len(errors) == 1 and "sin permiso" in errors[0]
    cat.tables(), cat.tables()
    assert spawn.jobs == []
    cat.invalidate()
    cat.tables()
    assert len(spawn.jobs) == 1


# ------------------------------------------------------------------------ UI


async def setup(app, pilot, text, col=None, conn="loc"):
    ed = await open_conn(app, pilot, conn, text=text)
    ed.move_cursor((0, len(text) if col is None else col))
    ed.focus()
    await pilot.pause()
    return ed


async def ask(app, pilot):
    await pilot.press("ctrl+space")
    await settle(app, pilot)
    await pilot.pause()


def labels(app):
    return [c.label for c in app.completion.popup.items]


def test_ctrl_space_sugiere_tablas_y_tab_reemplaza_desde_replace_start(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await setup(app, pilot, "select * from us")
            await ask(app, pilot)
            await wait_for(lambda: app.completion.is_open, pilot)
            assert labels(app)[0] == "users"
            await pilot.press("tab")
            assert ed.text == "select * from users" and not app.completion.is_open
            assert app.sessions["loc"].plan_calls == []

    run(go())


def test_enter_acepta_con_la_ventana_abierta_y_sin_ella_inserta_salto(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await setup(app, pilot, "select * from or")
            await ask(app, pilot)
            await wait_for(lambda: app.completion.is_open, pilot)
            await pilot.press("enter")
            assert ed.text == "select * from orders"
            await pilot.press("enter")
            assert ed.text == "select * from orders\n"
            assert app.sessions["loc"].run_calls == []

    run(go())


def test_esc_cierra_sin_tocar_el_texto_y_flechas_navegan(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await setup(app, pilot, "select * from ")
            await ask(app, pilot)
            await wait_for(lambda: app.completion.is_open, pilot)
            assert {"users", "orders"} <= set(labels(app))
            first = app.completion.popup.highlighted
            await pilot.press("down")
            assert app.completion.popup.highlighted != first
            await pilot.press("up")
            assert app.completion.popup.highlighted == first
            await pilot.press("escape")
            assert not app.completion.is_open and ed.text == "select * from "
            assert ed.cursor_location == (0, 14)

    run(go())


def test_escribir_sigue_filtrando_y_flechas_laterales_cierran(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await setup(app, pilot, "select * from ")
            await ask(app, pilot)
            await wait_for(lambda: app.completion.is_open, pilot)
            await pilot.press("o")
            assert app.completion.is_open and labels(app)[0] == "orders"
            await pilot.press("r")
            assert labels(app)[0] == "orders"
            await pilot.press("backspace")
            assert app.completion.is_open
            await pilot.press("left")
            assert not app.completion.is_open
            assert ed.text == "select * from o"

    run(go())


def test_sugiere_automatico_tras_dos_caracteres_con_pausa(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.completion.delay = 0.01
            await setup(app, pilot, "select * from u")
            await pilot.press("s")
            await wait_for(lambda: app.completion.is_open, pilot)
            assert labels(app) == ["users"]

    run(go())


def test_un_solo_caracter_no_dispara_el_automatico(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.completion.delay = 0.01
            await setup(app, pilot, "select * from ")
            await pilot.press("u")
            await pilot.pause(0.08)
            assert not app.completion.is_open

    run(go())


def test_sugiere_columnas_tras_el_punto(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.completion.delay = 0.01
            ed = await setup(app, pilot, "select users from users where users")
            await ask(app, pilot)  # calienta tablas y columnas
            await pilot.press("escape")
            await pilot.press(".")
            await wait_for(lambda: app.completion.is_open, pilot)
            assert {"id", "email"} <= set(labels(app))
            await pilot.press("e")
            assert labels(app)[0] == "email"
            await pilot.press("tab")
            assert ed.text.endswith("where users.email")

    run(go())


def test_sin_sugerencias_en_cadenas_y_comentarios(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await setup(app, pilot, "select 'ab")
            await ask(app, pilot)
            assert not app.completion.is_open
            assert any("Sin sugerencias" in m for m in notices(app))
            await setup(app, pilot, "-- sel")
            app.completion.request(app.active_editor())
            assert not app.completion.is_open

    run(go())


def test_sin_sesion_solo_palabras_clave(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = app.active_editor()
            ed.text = "sel"
            ed.move_cursor((0, 3))
            ed.focus()
            await pilot.pause()
            await pilot.press("ctrl+space")
            await pilot.pause()
            assert app.completion.is_open and labels(app)[0] == "SELECT"
            assert {c.kind.value for c in app.completion.popup.items} == {"keyword"}
            await pilot.press("tab")
            assert ed.text == "SELECT"

    run(go())


def test_la_ui_no_espera_la_carga_del_catalogo(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"meta_delay": 0.6 * SCALE})
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            await setup(app, pilot, "select * from us")
            t0 = time.perf_counter()
            await pilot.press("ctrl+space")
            await pilot.pause()
            assert time.perf_counter() - t0 < 0.3 * SCALE  # la mitad de lo que tarda la carga
            assert not app.completion.is_open
            assert any("Cargando metadatos" in m for m in notices(app))
            await wait_for(lambda: app.completion.is_open, pilot, 3)
            assert labels(app)[0] == "users"

    run(go())


def test_no_refresca_si_el_usuario_ya_cambio_el_texto(tmp_path):
    async def go():
        f = FakeFactory(session_opts={"meta_delay": 0.3})
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            ed = await setup(app, pilot, "select * from us")
            await pilot.press("ctrl+space")
            await pilot.pause()
            ed.text = "select 1"
            await settle(app, pilot, 3)
            await pilot.pause()
            assert not app.completion.is_open

    run(go())


def test_error_de_carga_avisa_una_vez(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            app.sessions["loc"].fail_calls["list_tables"] = RuntimeError("sin permiso")
            await setup(app, pilot, "select * from us")
            await ask(app, pilot)
            await ask(app, pilot)
            warns = [m for m in notices(app, "warning") if "sugerencias" in m]
            assert len(warns) == 1 and "sin permiso" in warns[0]

    run(go())


def test_cambiar_de_base_o_recargar_invalida_la_cache(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await setup(app, pilot, "select * from us")
            await ask(app, pilot)
            await wait_for(lambda: app.completion.is_open, pilot)
            cat = app.completion.catalog_for("loc")
            assert cat._tables
            app.sessions["loc"].tables["other"] = ["logs"]
            app.action_switch_db()
            await settle(app, pilot)
            from tdb_tui.menu import ContextMenu

            await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
            await pilot.press("down", "enter")
            await settle(app, pilot)
            assert cat._tables == {}
            await ask(app, pilot)
            app.action_reload_config()
            assert cat._tables == {}

    run(go())


def test_popup_queda_dentro_de_la_pantalla(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await setup(app, pilot, "select * from ")
            await ask(app, pilot)
            await wait_for(lambda: app.completion.is_open, pilot)
            r = app.completion.popup.region
            assert r.x >= 0 and r.y >= 0 and r.right <= SIZE[0] and r.bottom <= SIZE[1]

    run(go())


def test_el_motor_sale_de_la_conexion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await setup(app, pilot, "sel", conn="prod")
            assert app.completion.engine_of(ed) is Engine.POSTGRESQL

    run(go())


def test_f5_con_una_carga_del_catalogo_en_vuelo_ejecuta_sin_aviso(tmp_path):
    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, text="select 1;")
            cat = app.completion.catalog_for(ed.conn_id)
            started, release = threading.Event(), threading.Event()

            def slow():
                started.set()
                release.wait(5)
                return ["t"]

            sess = f.sessions["loc"]
            real_run = sess.run

            def guarded_run(*a, **k):
                if started.is_set() and not release.is_set():
                    raise SessionBusy("hay una operación en curso en esta sesión")
                return real_run(*a, **k)

            sess.run = guarded_run
            threading.Timer(0.3, release.set).start()
            cat._session = type("S", (), {"list_tables": lambda self, d=None: slow()})()
            cat.tables()
            await wait_for(started.is_set, pilot)
            ed.focus()
            await pilot.press("f5")
            await pilot.pause()
            await settle(app, pilot)
            await wait_for(lambda: len(f.sessions["loc"].run_calls) == 1, pilot)
            assert not notices(app, "warning") and not notices(app, "error")

    run(go())


def test_pausado_no_encola_cargas():
    cat, _, spawn, _, _ = make_catalog()
    cat._paused = lambda: True
    cat.tables()
    assert spawn.jobs == [] and not cat.loading

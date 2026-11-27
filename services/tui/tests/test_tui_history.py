# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Historial: registro vía recorder, pantalla con búsqueda y filtros, insertar sin ejecutar.
import threading

from fake_session import FakeFactory, Forced
from tdb_contracts import Action, HistoryEntry, HistoryOutcome, StatementKind
from tdb_history import HistoryError
from tdb_session.api import HistoryFailed
from tdb_tui import app as app_module
from tdb_tui.history_screen import HistoryScreen, detail_text, one_line, outcome_text
from tdb_tui.screens import ChoiceModal, ConfirmRunModal
from textual.widgets import DataTable, Input, Select
from tui_helpers import (
    SIZE,
    make_app,
    make_store,
    notices,
    open_conn,
    run,
    settle,
    wait_for,
    wait_screen,
)

H = HistoryOutcome


def entry(i, text, outcome=H.COMPLETED, conn="loc", env="local", action=Action.ALLOW, **kw):
    return HistoryEntry(
        ts=f"2026-03-0{1 + i % 9}T10:{i % 60:02d}:00.000000Z",
        connection_id=conn,
        environment=env,
        text=text,
        kind=kw.pop("kind", StatementKind.SELECT),
        outcome=outcome,
        action=action,
        **kw,
    )


def seed(store, n=0):
    store.record(entry(1, "select * from orders where id = 7", rows_affected=1, elapsed=0.01))
    store.record(entry(2, "delete from users", H.BLOCKED, "prod", "production", Action.BLOCK))
    store.record(entry(3, "update users set a = 1", H.DECLINED, action=Action.CONFIRM))
    store.record(entry(4, "select boom", H.FAILED, error="Table 'x' doesn't exist"))
    store.record(entry(5, "select slow", H.CANCELLED))
    for k in range(n):
        store.record(entry(10 + k, f"select {k} from relleno"))  # noqa: S608


async def open_history(app, pilot):
    await pilot.press("f9")
    screen = await wait_screen(app, pilot, HistoryScreen, "#h-table")
    await wait_for(
        lambda: screen.idle and screen.entries is not None and screen.done_seq > 0, pilot
    )
    return screen


async def wait_idle(screen, pilot):
    await pilot.pause()
    await wait_for(lambda: screen.idle, pilot)
    await pilot.pause()


# ------------------------------------------------------------------ registro


def test_la_fabrica_recibe_el_recorder_del_store(tmp_path):
    async def go():
        store = make_store(tmp_path)
        f = FakeFactory()
        app = make_app(tmp_path, f, history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            assert f.recorder_seen[0] == store.record

    run(go())


def test_sin_store_no_pasa_recorder_y_avisa_al_abrir_la_pantalla(tmp_path):
    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f, history_store=None)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            assert f.recorder_seen == [None]
            await pilot.press("f9")
            await pilot.pause()
            assert any("historial no está disponible" in m for m in notices(app, "warning"))
            assert not isinstance(app.screen, HistoryScreen)

    run(go())


def test_fallo_al_abrir_el_store_avisa_y_la_app_sigue(tmp_path, monkeypatch):
    monkeypatch.setenv("TDB_DATA_DIR", str(tmp_path / "datos"))

    class Roto:
        def __init__(self, *a, **k):
            raise HistoryError("archivo ilegible")

    monkeypatch.setattr(app_module, "HistoryStore", Roto)

    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f, history_store=app_module._DEFAULT)
        async with app.run_test(size=SIZE) as pilot:
            assert app.history_store is None
            assert any("Historial desactivado" in m for m in notices(app, "warning"))
            await open_conn(app, pilot)
            assert f.recorder_seen == [None]

    run(go())


def test_se_registra_lo_que_corresponde(tmp_path):
    async def go():
        store = make_store(tmp_path)
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, text="select 1;")
            await pilot.press("f5")
            await settle(app, pilot)
            s = app.sessions["loc"]
            s.fail_on = "boom"
            app.active_editor().text = "select boom;"
            await pilot.press("f5")
            await settle(app, pilot)
            s.forced = Forced(Action.BLOCK, None, "no")
            app.active_editor().text = "delete from t;"
            await pilot.press("f5")
            await settle(app, pilot)
            got = {(e.text, e.outcome) for e in store.search()}
            assert got == {
                ("select 1;", H.COMPLETED),
                ("select boom;", H.FAILED),
                ("delete from t;", H.BLOCKED),
            }

    run(go())


def test_cancelar_la_confirmacion_registra_declinado(tmp_path):
    async def go():
        store = make_store(tmp_path)
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, text="delete from users;")
            await pilot.press("f5")
            await wait_for(lambda: isinstance(app.screen, ConfirmRunModal), pilot)
            await pilot.press("escape")
            await settle(app, pilot)
            s = app.sessions["loc"]
            assert s.run_calls == [] and len(s.declined) == 1
            [e] = store.search()
            assert e.outcome is H.DECLINED and e.text == "delete from users;"

    run(go())


def test_history_failed_avisa_una_vez_por_motivo(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            s.emit(HistoryFailed("disco lleno"))
            s.emit(HistoryFailed("disco lleno"))
            await pilot.pause()
            await pilot.pause()
            hits = [m for m in notices(app, "warning") if "historial" in m]
            assert len(hits) == 1 and "disco lleno" in hits[0]
            s.emit(HistoryFailed("otro"))
            await pilot.pause()
            await pilot.pause()
            assert len([m for m in notices(app, "warning") if "historial" in m]) == 2

    run(go())


# ------------------------------------------------------------------- pantalla


def test_unidades_de_formato():
    assert one_line("a\n  b   c", 4) == "a b…"
    assert outcome_text(H.BLOCKED).plain == "BLOQUEADO"
    assert outcome_text(H.DECLINED).plain == "DECLINADO"
    text = detail_text(entry(1, "select 1", error="boom", redacted=True), "Local")
    assert "Local [local]" in text and "Error: boom" in text and "redactada" in text
    assert text.rstrip().endswith("select 1")


def test_lista_las_entradas_con_etiquetas_y_busca_fuera_del_hilo_de_la_ui(tmp_path):
    async def go():
        store = make_store(tmp_path)
        seed(store)
        threads = []
        real = store.search

        def spy(*a, **k):
            threads.append(threading.current_thread() is threading.main_thread())
            return real(*a, **k)

        store.search = spy
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            screen = await open_history(app, pilot)
            assert threads and not any(threads)
            assert len(screen.entries) == 5
            table = screen.query_one("#h-table", DataTable)
            labels = {table.get_row_at(i)[3].plain for i in range(5)}
            assert {"BLOQUEADO", "DECLINADO", "FALLÓ", "cancelado", "completado"} == labels
            blocked = next(
                table.get_row_at(i) for i in range(5) if table.get_row_at(i)[3].plain == "BLOQUEADO"
            )
            assert blocked[1].plain == "Prod PG" and blocked[4].plain == "block"
            assert "5 entradas" in str(screen.query_one("#h-page").render())

    run(go())


def test_la_busqueda_fts_y_los_filtros_reducen_la_lista(tmp_path):
    async def go():
        store = make_store(tmp_path)
        seed(store)
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            screen = await open_history(app, pilot)
            screen.query_one("#h-q", Input).value = "orders"
            await wait_idle(screen, pilot)
            assert [e.text for e in screen.entries] == ["select * from orders where id = 7"]
            screen.query_one("#h-q", Input).value = ""
            screen.query_one("#h-out", Select).value = "blocked"
            await wait_idle(screen, pilot)
            assert [e.outcome for e in screen.entries] == [H.BLOCKED]
            screen.query_one("#h-out", Select).value = ""
            screen.query_one("#h-env", Select).value = "production"
            await wait_idle(screen, pilot)
            assert [e.environment for e in screen.entries] == ["production"]
            screen.query_one("#h-env", Select).value = ""
            screen.query_one("#h-conn", Select).value = "loc"
            await wait_idle(screen, pilot)
            assert len(screen.entries) == 4
            screen.query_one("#h-q", Input).value = "nada-que-coincida"
            await wait_idle(screen, pilot)
            assert screen.entries == [] and "Sin entradas" in str(
                screen.query_one("#h-page").render()
            )

    run(go())


def test_paginacion(tmp_path):
    async def go():
        store = make_store(tmp_path)
        seed(store, n=7)
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        app.history_page_size = 5
        async with app.run_test(size=SIZE) as pilot:
            screen = await open_history(app, pilot)
            assert len(screen.entries) == 5 and screen.total == 12
            assert "Página 1/3" in str(screen.query_one("#h-page").render())
            first = [e.id for e in screen.entries]
            await pilot.click("#h-next")
            await wait_idle(screen, pilot)
            assert screen.page == 1 and [e.id for e in screen.entries] != first
            screen._next()
            await wait_idle(screen, pilot)
            assert len(screen.entries) == 2 and screen.query_one("#h-next").disabled
            screen._prev()
            await wait_idle(screen, pilot)
            assert screen.page == 1

    run(go())


def test_el_detalle_muestra_la_sentencia_completa_de_la_fila_seleccionada(tmp_path):
    async def go():
        store = make_store(tmp_path)
        largo = "select " + ", ".join(f"col{i}" for i in range(60)) + " from t"  # noqa: S608
        store.record(entry(1, largo))
        store.record(entry(2, "select 2", H.FAILED, error="boom"))
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            screen = await open_history(app, pilot)
            assert screen.selected.text == "select 2" and "Error: boom" in screen.detail
            screen.query_one("#h-table", DataTable).move_cursor(row=1)
            await pilot.pause()
            assert screen.selected.text == largo and largo in screen.detail

    run(go())


def test_insertar_en_el_editor_nunca_ejecuta(tmp_path):
    async def go():
        store = make_store(tmp_path)
        seed(store)
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, text="")
            screen = await open_history(app, pilot)
            screen.query_one("#h-q", Input).value = "orders"
            await wait_idle(screen, pilot)
            await pilot.click("#h-insert")
            await settle(app, pilot)
            s = app.sessions["loc"]
            assert ed.text == "select * from orders where id = 7"
            assert s.plan_calls == [] and s.run_calls == [] and s.executed == []
            assert not isinstance(app.screen, HistoryScreen)
            assert any("no se ejecutó" in m for m in notices(app))

    run(go())


def test_enter_en_la_fila_inserta_y_avisa_si_esta_redactada(tmp_path):
    async def go():
        store = make_store(tmp_path)
        store.record(entry(1, "alter user u identified by 'secreto'"))
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, text="-- ")
            ed.move_cursor((0, 3))
            screen = await open_history(app, pilot)
            screen.query_one("#h-table", DataTable).focus()
            await pilot.press("enter")
            await settle(app, pilot)
            assert ed.text == "-- alter user u identified by '***'"
            assert any("redactados" in m for m in notices(app, "warning"))
            assert app.sessions["loc"].run_calls == []

    run(go())


def test_copiar_sentencia(tmp_path):
    async def go():
        store = make_store(tmp_path)
        seed(store)
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            screen = await open_history(app, pilot)
            sel = screen.selected
            await pilot.click("#h-copy")
            await settle(app, pilot)
            assert app.clipboard == sel.text
            assert any("Copiado" in m for m in notices(app))

    run(go())


def test_limpiar_pide_confirmacion(tmp_path):
    async def go():
        store = make_store(tmp_path)
        seed(store)
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            screen = await open_history(app, pilot)
            await pilot.click("#h-clear")
            await pilot.pause()
            assert isinstance(app.screen, ChoiceModal)
            assert store.count() == 5
            await pilot.click("#no")
            await pilot.pause()
            assert store.count() == 5
            assert any("Historial intacto" in m for m in notices(app, "warning"))
            screen.ask_clear()
            await pilot.pause()
            await pilot.click("#yes")
            await wait_idle(screen, pilot)
            await settle(app, pilot)
            assert store.count() == 0 and screen.entries == []
            assert any("Historial limpiado: 5" in m for m in notices(app))

    run(go())


def test_un_error_del_store_se_notifica(tmp_path):
    async def go():
        store = make_store(tmp_path)
        seed(store)
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            screen = await open_history(app, pilot)

            def boom(*a, **k):
                raise HistoryError("archivo ilegible")

            store.search = boom
            screen.refresh_results()
            await wait_idle(screen, pilot)
            await settle(app, pilot)
            assert any("No se pudo leer el historial" in m for m in notices(app, "error"))
            store.clear = boom
            screen._clear_answer(True)
            await settle(app, pilot)
            assert any("No se pudo limpiar" in m for m in notices(app, "error"))

    run(go())


def test_esc_cierra_sin_insertar(tmp_path):
    async def go():
        store = make_store(tmp_path)
        seed(store)
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, text="x")
            await open_history(app, pilot)
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, HistoryScreen) and ed.text == "x"

    run(go())

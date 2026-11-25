# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Resultados: paginación, ordenar, copiar celda y fila, exportar CSV y JSON.
import csv
import io
import json

from fake_session import FakeFactory
from tdb_contracts import Column
from tui_helpers import SIZE, make_app, notices, open_conn, run, settle


async def with_rows(app, pilot, n=5, page=2):
    app.page_size = page
    await open_conn(app, pilot, "loc", "select * from t;")
    app.sessions["loc"].n_rows = n
    await pilot.press("f5")
    await settle(app, pilot)
    return app.sessions["loc"]


def test_primera_pagina_y_has_more_con_siguiente_pagina(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            s = await with_rows(app, pilot, n=5, page=2)
            panel = app.results
            assert s.cursors[-1].fetch_calls == [2]
            assert len(panel.rows) == 2 and panel.has_more
            assert panel.table.row_count == 2
            assert "hay más" in panel.info_text()
            await pilot.press("f8")
            await settle(app, pilot)
            assert s.cursors[-1].fetch_calls == [2, 2]
            assert len(panel.rows) == 4 and panel.has_more and panel.table.row_count == 4
            await pilot.press("f8")
            await settle(app, pilot)
            assert len(panel.rows) == 5 and not panel.has_more
            assert any("Página cargada" in m for m in notices(app))
            await pilot.press("f8")
            assert any("No hay más páginas" in m for m in notices(app))

    run(go())


def test_error_al_paginar_notifica_y_permite_reintentar(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            s = await with_rows(app, pilot, n=5, page=2)
            s.cursors[-1].fail_fetch = RuntimeError("cursor roto")
            await pilot.press("f8")
            await settle(app, pilot)
            assert any("cursor roto" in m for m in notices(app, "error"))
            s.cursors[-1].fail_fetch = None
            await pilot.press("f8")
            await settle(app, pilot)
            assert len(app.results.rows) == 4

    run(go())


def test_ordenar_por_columna_sobre_lo_cargado_con_nulos_y_tipos_mixtos(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE):
            panel = app.results
            panel.set_result(
                (Column("a", "x"), Column("b", "y")),
                [(3, "z"), (None, "m"), (1, 2), ("k", None)],
                True,
                None,
            )
            panel.sort_by(0)
            assert [panel.rows[i][0] for i in panel.order] == [1, 3, "k", None]
            panel.sort_by(0)
            assert [panel.rows[i][0] for i in panel.order] == ["k", 3, 1, None]
            panel.sort_by(1)
            assert panel.rows[panel.order[-1]][1] is None
            assert panel.table.row_count == 4
            app.sort_results(0)
            assert any("solo las filas cargadas" in m for m in notices(app))

    run(go())


def test_copiar_celda_y_fila_con_teclas(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_rows(app, pilot, n=3, page=10)
            app.results.table.focus()
            await pilot.pause()
            app.results.table.move_cursor(row=1, column=1)
            await pilot.press("c")
            assert app.clipboard == "row1"
            await pilot.press("C")
            assert app.clipboard == "1\trow1"
            assert any("Copiado" in m for m in notices(app))

    run(go())


def test_copiar_sin_resultados_avisa(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE):
            app.copy_cell()
            app.copy_row()
            app.export("csv")
            app.sort_results(0)
            app.action_next_page()
            assert len(notices(app, "warning")) == 4

    run(go())


def test_exportar_csv_y_json_con_escapes(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            panel = app.results
            rows = [(1, 'di"jo, "hola"\nlínea'), (2, None), (3, b"\x00\xff")]
            panel.set_result((Column("id", "int"), Column("txt", "text")), rows, False, None)
            app.action_export_csv()
            app.action_export_json()
            await settle(app, pilot)
            files = sorted((tmp_path / "exports").iterdir())
            assert [f.suffix for f in files] == [".csv", ".json"]
            data = list(csv.reader(io.StringIO(files[0].read_text(), newline="")))
            assert data[0] == ["id", "txt"]
            assert data[1] == ["1", 'di"jo, "hola"\nlínea']
            assert data[2] == ["2", ""]
            assert data[3] == ["3", "0x00ff"]
            obj = json.loads(files[1].read_text())
            assert obj[0] == {"id": 1, "txt": 'di"jo, "hola"\nlínea'}
            assert obj[1]["txt"] is None
            assert any(str(files[0]) in m for m in notices(app))
            assert oct(files[0].stat().st_mode & 0o777) == "0o600"

    run(go())


def test_exportar_lo_cargado_avisa_si_hay_mas(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await with_rows(app, pilot, n=5, page=2)
            app.action_export_csv()
            await settle(app, pilot)
            assert any("solo lo cargado" in m for m in notices(app))

    run(go())


def test_exportar_con_error_de_disco_notifica(tmp_path):
    async def go():
        blocker = tmp_path / "ocupado"
        blocker.write_text("no soy un directorio")
        app = make_app(tmp_path, FakeFactory(), export_dir=blocker / "sub")
        async with app.run_test(size=SIZE) as pilot:
            app.results.set_result((Column("a", "x"),), [(1,)], False, None)
            app.action_export_csv()
            await settle(app, pilot)
            assert any("No se pudo exportar" in m for m in notices(app, "error"))

    run(go())

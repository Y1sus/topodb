# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Segundo paso de P7: bloques no contiguos, agregados, NULL y borrado sobre la selección y filtro.
from __future__ import annotations

from decimal import Decimal

from fake_session import FakeFactory
from tdb_contracts import Column
from tdb_tui.grid_select import table_region
from tdb_tui.grid_stats import number_text, plain_number, stats_of, stats_text
from tdb_tui.menu import ContextMenu
from test_tui_grid_copy import at, copied, info, results
from test_tui_grid_edit import mk, open_users
from textual.widgets import Input, Static
from tui_helpers import SIZE, make_app, menu_choose_click, notices, run, settle, settle_data

NUMS = (Column("id", "int"), Column("importe", "decimal"), Column("nota", "text"))
ROWS = [
    (1, Decimal("0.10"), "7"),
    (2, Decimal("0.20"), None),
    (3, None, "x"),
    (4, Decimal("100000000000000000000.30"), "y"),
]


def test_los_bloques_forman_tabla_solo_si_comparten_filas_o_columnas():
    assert table_region([(0, 0, 0, 1), (2, 3, 0, 1)]) == ([0, 2, 3], [0, 1])
    assert table_region([(0, 1, 0, 0), (0, 1, 2, 2)]) == ([0, 1], [0, 2])
    assert table_region([(0, 0, 0, 0), (2, 2, 1, 1)]) is None
    assert table_region([]) is None


def test_agregados_exactos_sin_booleanos_nulos_ni_texto():
    got = stats_of([Decimal("0.10"), Decimal("0.20"), None, True, "7", 3])
    assert (got.count, got.total, got.low, got.high) == (3, Decimal("3.30"), Decimal("0.10"), 3)
    assert stats_text(got) == "suma 3.3 · prom 1.1 · mín 0.1 · máx 3"
    big = stats_of([Decimal("100000000000000000000.30"), Decimal("0.20")])
    assert plain_number(big.total) == "100000000000000000000.50"
    floats = stats_of([0.1, 0.2, float("nan"), float("inf")])
    assert floats.count == 2 and number_text(floats.total) == "0.3"
    assert stats_of([None, "1", False]) is None


def test_ctrl_clic_suma_y_quita_bloques_agrega_y_copia_apilando_filas(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            table = await results(app, pilot)
            app.results.set_result(NUMS, list(ROWS), False, None)
            await pilot.pause()
            table.focus()
            table.move_cursor(row=0, column=1)
            await pilot.click(table, offset=at(table, 1, 1), control=True)
            await pilot.click(table, offset=at(table, 3, 1), control=True)
            await pilot.pause()
            assert table.selection_rects() == [(0, 0, 1, 1), (1, 1, 1, 1), (3, 3, 1, 1)]
            assert "3 bloques · 3 celdas · suma 100000000000000000000.6" in info(app)
            assert await copied(app, pilot) == ("importe\n0.10\n0.20\n100000000000000000000.30")
            app.copy_sum(table)
            await settle(app, pilot)
            assert app.clipboard == "100000000000000000000.60"
            await pilot.click(table, offset=at(table, 1, 1), control=True)  # quita ese bloque
            await pilot.pause()
            assert table.selection_rects() == [(0, 0, 1, 1), (3, 3, 1, 1)]
            await pilot.click(table, offset=at(table, 2, 2), control=True)  # no comparte nada
            await pilot.pause()
            before = app.clipboard
            assert await copied(app, pilot) == before
            assert any("no se pueden copiar" in m for m in notices(app, "warning"))
            table.move_cursor(row=0, column=0)
            await pilot.pause()
            assert table.selection_rects() == [] and "selección" not in info(app)

    run(go())


async def select(pilot, grid, panel, row, col, *keys):
    grid.focus()
    panel.move_cursor_to(row, col)
    await pilot.pause()
    await pilot.press(*keys)
    await pilot.pause()


def test_null_y_borrado_sobre_la_seleccion_solo_cambian_lo_pendiente(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, session = await open_users(app, pilot)
            grid, tab = panel.grid, panel.current
            await select(pilot, grid, panel, 0, 0, "shift+down", "shift+right")
            await pilot.click(grid, offset=at(grid, 0, 0), button=3)
            await pilot.pause()
            assert isinstance(app.screen, ContextMenu)
            await menu_choose_click(app, pilot, "set_null")
            await pilot.pause()
            assert {r: dict(v) for r, v in tab.edits.updates.items()} == {
                0: {"name": None},
                1: {"name": None},
            }
            assert any("NULL en 2 celda(s); 2 sin cambios" in m for m in notices(app, "warning"))
            assert grid.selection_rects() == [(0, 1, 0, 1)]  # la selección sigue a la vista
            assert "apply_edits" not in session.calls
            app.edit_request("add_row")
            await pilot.pause()
            await select(pilot, grid, panel, 3, 0, "shift+down", "shift+down")
            app.edit_request("delete_row")
            app.edit_request("delete_row")  # repetir no desmarca
            await pilot.pause()
            assert tab.edits.deletes == {3, 4} and tab.edits.inserts == []
            assert "apply_edits" not in session.calls

    run(go())


def test_filtrar_por_seleccion_usa_la_condicion_de_la_sesion_con_los_valores_del_servidor(
    tmp_path,
):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, session = await open_users(app, pilot)
            grid, tab = panel.grid, panel.current
            tab.where = "id >= 0"
            await select(pilot, grid, panel, 0, 0, "shift+right")
            app.filter_by_selection()
            assert any("una sola columna" in m for m in notices(app, "warning"))
            assert session.filter_calls == []
            grid.clear_selection()
            await select(pilot, grid, panel, 1, 0, "shift+down")
            app.filter_by_selection()
            await settle_data(app, pilot)
            column, values, base = session.filter_calls[-1]
            assert (column, values, base) == ("id", [1, 2], "id >= 0")
            assert tab.where == "(id >= 0) AND id IN (1, 2)"
            assert panel.query_one("#d-where", Input).value == tab.where
            assert "selección" not in str(panel.query_one("#d-status", Static).render())

    run(go())

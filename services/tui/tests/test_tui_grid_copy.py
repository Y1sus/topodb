# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Selección múltiple en las cuadrículas y copia con el formato por defecto (P7).
from __future__ import annotations

import json

from fake_session import FakeFactory
from tdb_contracts import Column
from tdb_tui import grid_copy
from tdb_tui.grid_edit import CellEditor
from tdb_tui.grid_select import BLOCK, COLUMNS, ROWS, rect_of
from tdb_tui.menu import ContextMenu
from test_tui_grid_edit import mk, open_users
from textual import events
from textual.coordinate import Coordinate
from textual.widgets import Static
from tui_helpers import (
    SIZE,
    make_app,
    menu_choose_click,
    notices,
    run,
    settle,
    settle_data,
    write_config,
)

COLS = (Column("id", "int"), Column("nombre", "text"), Column("nota", "text"))
DATA = [(1, "uno,1", None), (2, 'di "dos"', "a\nb"), (3, "=1+1", "x"), (4, "cuatro", "")]


async def results(app, pilot, rows=DATA, more=False):
    app.results.set_result(COLS, list(rows), more, None)
    await pilot.pause()
    table = app.results.table
    table.focus()
    table.move_cursor(row=0, column=0)
    await pilot.pause()
    return table


def at(table, row: int, column: int) -> tuple[int, int]:
    region = table._get_cell_region(Coordinate(row, column))
    return region.x + 1, region.y


async def drag(pilot, table, start, end):
    await pilot.mouse_down(table, offset=at(table, *start))
    await pilot._post_mouse_events([events.MouseMove], table, offset=at(table, *end), button=1)
    await pilot.mouse_up(table, offset=at(table, *end))
    await pilot._post_mouse_events([events.Click], table, offset=at(table, *end), button=1)
    await pilot.pause()


async def copied(app, pilot, key: str = "ctrl+c") -> str:
    await pilot.press(key)
    await pilot.pause()  # la petición sube de la cuadrícula a la app antes de lanzar el worker
    await settle(app, pilot)
    return app.clipboard


def info(app) -> str:
    return str(app.query_one("#res-info", Static).render())


def test_el_rectangulo_se_recorta_a_la_tabla():
    assert rect_of((3, 2), (1, 0), BLOCK, 4, 3) == (1, 3, 0, 2)
    assert rect_of((1, 1), (2, 1), ROWS, 4, 3) == (1, 2, 0, 2)
    assert rect_of((1, 1), (1, 2), COLUMNS, 4, 3) == (0, 3, 1, 2)
    assert rect_of((9, 9), (0, 0), BLOCK, 2, 2) == (0, 1, 0, 1)
    assert rect_of((0, 0), (0, 0), BLOCK, 0, 3) is None


def test_shift_flechas_copia_exactamente_el_bloque_y_esc_lo_limpia(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            table = await results(app, pilot)
            widths = [c.get_render_width(table) for c in table.ordered_columns]
            await pilot.press("shift+down", "shift+down", "shift+right", "shift+right")
            await pilot.pause()
            assert table.selection_rect() == (0, 2, 0, 2)
            assert "selección: 3 filas × 3 columnas" in info(app)
            assert [c.get_render_width(table) for c in table.ordered_columns] == widths
            text = await copied(app, pilot)
            assert text.split("\n")[0] == "id,nombre,nota"
            assert text == 'id,nombre,nota\n1,"uno,1",\n2,"di ""dos""","a\nb"\n3,\'=1+1,x'
            assert not any("=1+1" in m or "dos" in m for m in notices(app))
            await pilot.press("escape")
            await pilot.pause()
            assert table.selection_rect() is None and "selección" not in info(app)
            table.move_cursor(row=1, column=1)
            assert await copied(app, pilot) == '"di ""dos"""'  # sin selección: la celda

    run(go())


def test_arrastre_fila_por_numero_y_columna_con_alt_clic(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            table = await results(app, pilot)
            await drag(pilot, table, (0, 0), (2, 1))
            assert table.selection_rect() == (0, 2, 0, 1)
            assert (await copied(app, pilot)).count("\n") == 3
            await pilot.click(table, offset=(1, 3))  # número de la fila 3
            await pilot.pause()
            assert table.selection_rect() == (2, 2, 0, 2)
            x = at(table, 0, 1)[0]
            await pilot.click(table, offset=(x, 0), meta=True)
            await pilot.pause()
            assert table.selection_rect() == (0, 3, 1, 1) and app.results.sort_col is None
            await pilot.click(table, offset=(x, 0))  # clic simple: ordena y limpia
            await pilot.pause()
            assert app.results.sort_col == 1 and table.selection_rect() is None

    run(go())


def test_vim_visual_extiende_copia_y_avisa_si_quedan_paginas(tmp_path):
    async def go():
        cfg = write_config(tmp_path / "cfg")
        (cfg / "theme.toml").write_text('[editor]\nmode = "vim"\n', encoding="utf-8")
        app = make_app(tmp_path, FakeFactory(), config_path=cfg)
        async with app.run_test(size=SIZE) as pilot:
            table = await results(app, pilot, more=True)
            await pilot.press("V", "j", "j", "j")
            await pilot.pause()
            assert table.selection_rect() == (0, 3, 0, 2)
            assert "selección: 4 filas × 3 columnas" in info(app)
            text = await copied(app, pilot, "y")
            assert text.startswith("id,nombre,nota\n") and "cuatro" in text
            assert any("solo las filas cargadas" in m for m in notices(app, "warning"))
            await pilot.press("escape", "v", "l")
            await pilot.pause()
            assert table.selection_rect() == (3, 3, 0, 1)
            await pilot.press("escape")
            await pilot.pause()
            assert table.selection_rect() is None and not table.visual

    run(go())


def test_formato_por_defecto_se_guarda_y_copiar_como_no_lo_cambia(tmp_path):
    async def go():
        cfg = write_config(tmp_path / "cfg")
        original = '# mío\ntheme = "nord"\n'
        (cfg / "theme.toml").write_text(original, encoding="utf-8")
        app = make_app(tmp_path, FakeFactory(), config_path=cfg)
        async with app.run_test(size=SIZE) as pilot:
            table = await results(app, pilot)
            await pilot.click("#res-copy-fmt")
            await pilot.pause()
            assert isinstance(app.screen, ContextMenu)
            await menu_choose_click(app, pilot, "fmt:json")
            await pilot.pause()
            assert str(app.query_one("#res-copy-fmt").label) == "JSON ▾"
            table.focus()
            await pilot.press("shift+down")
            data = json.loads(await copied(app, pilot))
            assert data[0] == {"id": 1} and len(data) == 2
            app.copy_as(table, "markdown")
            await settle(app, pilot)
            assert app.clipboard.startswith("| id |")
            assert app.theme_state.copy.format == "json"
        saved = (cfg / "theme.toml").read_text(encoding="utf-8")
        assert saved.startswith(original) and '[copy]\nformat = "json"' in saved
        again = make_app(tmp_path / "otra", FakeFactory(), config_path=cfg)
        async with again.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert again.theme_state.copy.format == "json"

    run(go())


def test_insert_usa_la_vista_previa_de_la_sesion_y_los_topes_no_copian(tmp_path, monkeypatch):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, session = await open_users(app, pilot)
            panel.grid.focus()
            panel.move_cursor_to(0, 0)
            await pilot.press("shift+down", "shift+right")
            await pilot.pause()
            app.copy_as(panel.grid, "insert")
            await settle(app, pilot)
            lines = app.clipboard.split("\n")
            assert len(lines) == 2 and all(line.startswith("INSERT INTO") for line in lines)
            assert all(line.endswith(");") for line in lines) and "preview_edits" in session.calls
            assert "users" in lines[0] and "mi_tabla" not in app.clipboard
            before = app.clipboard
            monkeypatch.setattr(grid_copy, "MAX_CELLS", 3)
            await pilot.press("ctrl+c")
            await settle(app, pilot)
            assert app.clipboard == before
            assert any("demasiado grande" in m for m in notices(app, "error"))
            monkeypatch.setattr(grid_copy, "MAX_CELLS", 100)
            monkeypatch.setattr(grid_copy, "MAX_BYTES", 4)
            await pilot.press("ctrl+c")
            await settle(app, pilot)
            assert app.clipboard == before and any("tope 5 MB" in m for m in notices(app, "error"))
            table = await results(app, pilot)
            app.copy_as(table, "insert")  # sin sesión que produjera el resultado
            await settle(app, pilot)
            assert app.clipboard == before
            assert any("Conecta la conexión" in m for m in notices(app, "warning"))
            monkeypatch.undo()
            ed = app.active_editor()
            ed.focus()
            ed.text, ed.conn_id = "select 1;", "loc"
            await pilot.press("f5")
            await settle_data(app, pilot)
            assert app.results.source and app.results.source[0] == "loc"
            app.results.table.focus()
            await pilot.press("shift+down")
            app.copy_as(app.results.table, "insert")  # resultado de consulta: tabla de marcador
            await settle(app, pilot)
            assert app.clipboard.startswith("INSERT INTO") and "mi_tabla" in app.clipboard
            assert any("reemplaza «mi_tabla»" in m for m in notices(app, "warning"))

    run(go())


def test_en_la_tabla_arrastrar_no_edita_y_el_clic_derecho_conserva_la_seleccion(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, _ = await open_users(app, pilot)
            grid = panel.grid
            grid.focus()
            panel.move_cursor_to(0, 0)
            await pilot.pause()
            await drag(pilot, grid, (0, 0), (2, 1))
            assert grid.selection_rect() == (0, 2, 0, 1)
            assert not panel.query_one(CellEditor).display
            status = str(panel.query_one("#d-status", Static).render())
            assert status.startswith("selección: 3 filas × 2 columnas")
            await pilot.click(grid, offset=at(grid, 1, 1), button=3)
            await pilot.pause()
            assert isinstance(app.screen, ContextMenu) and grid.selection_rect() == (0, 2, 0, 1)
            await menu_choose_click(app, pilot, "copy_selection")
            await pilot.pause()
            await settle(app, pilot)
            assert app.clipboard.count("\n") == 3 and app.clipboard.split("\n")[0].count(",") == 1
            await pilot.click(grid, offset=at(grid, 3, 0))
            await pilot.pause()
            assert grid.selection_rect() is None

    run(go())

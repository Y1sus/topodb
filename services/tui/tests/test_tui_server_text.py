# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# `json` y arreglos como texto del servidor: se ven y copian literales, solo lectura y sumables.
from __future__ import annotations

from decimal import Decimal

from fake_session import FakeFactory
from tdb_contracts import (
    ArrayText,
    Column,
    ColumnSchema,
    EditKind,
    JsonText,
    RowChange,
    TableSchema,
)
from tdb_tui import edit_model as E
from tdb_tui import grid_copy
from tdb_tui.edit_screens import PreviewEditsModal
from tdb_tui.grid_stats import stats_of, stats_text
from tdb_tui.model import json_number, sort_key
from tdb_tui.pending_state import dump_pending, restore_pending
from test_tui_grid_edit import edit_cell, open_users
from tui_helpers import (
    SIZE,
    click_when_idle,
    make_app,
    notices,
    open_conn,
    run,
    settle,
    settle_data,
    wait_for,
    wait_screen,
)

BIG = "12345678901234567890.123"
NAMES = ("id", "doc", "n", "note")
TYPES = ("integer[]", "jsonb", "jsonb", "text")


def server_rows(parsed: list[str]) -> list[tuple]:
    """Filas como las entrega el driver; `parsed` anota cada lectura estructurada."""

    def read(text: str) -> None:
        parsed.append(text)

    def js(text: str) -> JsonText:
        return JsonText(text, read)

    def arr(text: str) -> ArrayText:
        return ArrayText(text, read)

    return [
        (arr("{1,2}"), js('{"a":\n 1}'), js("10"), "x"),
        (arr("{3}"), None, js("9"), "y"),
        (arr('{4,NULL,"a b"}'), js('"5"'), js(BIG), "z"),
    ]


def test_numeros_json_ordenan_y_suman_sin_perder_digitos_y_el_resto_es_texto():
    texts = ("10", '"5"', BIG, "true", " 9\n", "12345678901234567890.122", "1e9999999")
    values = [JsonText(t) for t in texts]
    ordered = sorted([None, *values], key=sort_key)
    assert ordered[:4] == [" 9\n", "10", "12345678901234567890.122", BIG]
    assert ordered[4:] == ['"5"', "1e9999999", "true", None]
    stats = stats_of([JsonText("10"), JsonText(BIG), JsonText("9"), *values[1:2], values[3]])
    assert stats is not None and stats.count == 3
    assert stats.total == Decimal("12345678901234567909.123")
    assert json_number("5") is None and json_number(ArrayText("5")) is None
    assert json_number(JsonText("-7")) == -7 and json_number(values[-1]) is None
    wide = stats_of([JsonText("1" + "0" * 90 + ".1234567")])  # más de 80 cifras: sin excepción
    assert wide is not None and "suma 1000" in stats_text(wide)


def test_texto_del_servidor_es_solo_lectura_y_viaja_como_str_plano():
    for value in (JsonText('"txt"'), JsonText("5"), ArrayText("{a,NULL}")):
        assert not E.editable_value(value)
        plain = grid_copy.insert_value(value)
        assert type(plain) is str and plain == value
        change = RowChange(EditKind.INSERT, {}, {"v": plain})
        assert change.values["v"] == value and type(E.to_value(value)) is str
    assert E.editable_value(None)

    rows = server_rows([])
    buf = E.EditBuffer(updates={0: {"note": "nueva"}}, deletes={2})
    saved = dump_pending(buf, ("id",), NAMES, rows)
    back, dropped = restore_pending(saved, ("id",), NAMES, server_rows([]))
    assert dropped == 0 and back.updates == buf.updates and back.deletes == {2}
    scalar = dump_pending(E.EditBuffer(updates={0: {"n": "11"}}), ("id",), NAMES, rows)
    assert restore_pending(scalar, ("id",), NAMES, rows) == (E.EditBuffer(), 1)


def test_tabla_y_resultados_muestran_copian_y_protegen_el_texto_del_servidor(tmp_path, monkeypatch):
    parsed: list[str] = []
    rows = server_rows(parsed)
    columns = tuple(Column(n, t) for n, t in zip(NAMES, TYPES, strict=True))
    schema = TableSchema(
        "users",
        tuple(ColumnSchema(n, t, n != "id") for n, t in zip(NAMES, TYPES, strict=True)),
        ("id",),
    )
    rendered: list[list[list]] = []
    inserts: list = []
    real_render = grid_copy.render_selection

    def render(names, picked, fmt, **options):
        rendered.append(picked)
        return real_render(names, picked, fmt, **options)

    monkeypatch.setattr(grid_copy, "render_selection", render)

    async def go():
        factory = FakeFactory(session_opts={"columns": columns, "row_data": rows})
        app = make_app(tmp_path, factory)
        async with app.run_test(size=SIZE) as pilot:
            panel, session = await open_users(app, pilot, schema)
            tab, grid = panel.current, panel.grid
            painted = [grid.get_cell_at((0, c)).plain for c in range(4)]
            assert painted == ["{1,2}", '{"a":↵ 1}', "10", "x"]
            assert tab.edit_state() == (("id",), "")

            grid.focus()
            panel.move_cursor_to(0, 1)
            assert panel.cell_text() == '{"a":\n 1}' and type(panel.cell_text()) is str
            assert panel.row_text() == '{1,2}\t{"a":\n 1}\t10\tx'
            assert panel.column_text() == '{"a":\n 1}\n\n"5"'
            await pilot.press("f2")
            await pilot.pause()
            assert not panel.editing
            assert any("solo lectura" in m for m in notices(app, "warning"))
            panel.move_cursor_to(0, 2)
            app.edit_request("set_null")
            assert tab.edits.empty

            original_view = app._copy_view(grid)
            assert original_view.value(0, 1) is rows[0][1]
            assert parsed == []  # pintar y copiar texto no leen la estructura
            app.copy_as(grid, "json")
            await wait_for(lambda: rendered, pilot)
            assert rendered[-1][0][0] is rows[0][0] and rendered[-1][2][1] is rows[2][1]
            await settle(app, pilot)
            parsed.clear()  # copiar como JSON sí la pide (lo resuelve export)

            preview = session.preview_edits
            monkeypatch.setattr(
                session, "preview_edits", lambda cs: (inserts.append(cs), preview(cs))[1]
            )
            app.copy_as(grid, "insert")
            await wait_for(lambda: inserts, pilot)
            copied_values = inserts[0].changes[0].values
            assert copied_values["doc"] == '{"a":\n 1}' and type(copied_values["id"]) is str
            await settle(app, pilot)

            panel.move_cursor_to(0, 1)
            app.filter_by_selection()
            await settle_data(app, pilot)
            assert session.filter_calls[-1][1][0] is rows[0][1]
            panel.query_one("#d-where").value = ""
            app.on_data_panel_request(panel.Request("apply_filters"))
            await settle_data(app, pilot)

            await edit_cell(app, pilot, panel, 1, 1, '{"b": 2}')  # NULL: se edita como antes
            assert tab.edits.updates == {1: {"doc": '{"b": 2}'}}
            panel.move_cursor_to(0, 0)
            app.edit_request("dup_row")
            assert tab.edits.inserts == [{"note": "x"}]
            panel.move_cursor_to(2, 3)
            app.edit_request("delete_row")
            grid.focus()
            await pilot.press("ctrl+s")
            await wait_screen(app, pilot, PreviewEditsModal, "#send")
            await click_when_idle(app, pilot, "#send")
            await settle_data(app, pilot)
            changes = session.edits_applied[0].changes
            keys = [c.key["id"] for c in changes if c.key]
            assert keys == ["{3}", '{4,NULL,"a b"}'] and all(type(k) is str for k in keys)

            await open_conn(app, pilot, "loc", "select * from users")
            await pilot.press("f5")
            await settle(app, pilot)
            table = app.results.table
            await wait_for(lambda: table.row_count == 3, pilot)
            assert table.get_cell_at((0, 1)).plain == '{"a":↵ 1}'
            app.sort_results(2, descending=False)
            assert [table.get_cell_at((i, 2)).plain for i in range(3)] == ["9", "10", BIG]
            table.focus()
            table.move_cursor(row=0, column=2)
            await pilot.press("shift+down", "shift+down")
            await pilot.pause()
            info = str(app.query_one("#res-info").render())
            assert "suma 12345678901234567909.123" in info
            table.move_cursor(row=2, column=0)
            assert app.results.cell_text() == '{4,NULL,"a b"}'
        assert parsed == []  # tampoco al editar, copiar INSERT, filtrar, ordenar ni sumar

    run(go())

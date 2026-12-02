# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas indispensables de la cuadrícula editable (P5): editar, Submit, solo lectura y errores.
from __future__ import annotations

from decimal import Decimal

import pytest
from fake_session import FakeFactory, Forced
from tdb_contracts import Action, Column, ColumnSchema, EditKind, IndexSchema, TableSchema
from tdb_session.api import EditFailed
from tdb_tui import edit_model as E
from tdb_tui.edit_screens import PreviewEditsModal
from tdb_tui.grid_edit import CellEditor
from tdb_tui.menu import ContextMenu
from tdb_tui.schema_tree import ConnectionTree
from tdb_tui.screens import ChoiceModal, ConfirmRunModal
from textual.widgets import Input
from tui_helpers import (
    SIZE,
    click_when_idle,
    make_app,
    notices,
    open_conn,
    run,
    settle,
    settle_data,
    tree_find,
    wait_for,
    wait_screen,
)

COLS = (ColumnSchema("id", "int", False), ColumnSchema("name", "text"))


def mk(tmp_path, **opts):
    return make_app(tmp_path, FakeFactory(session_opts={"rows": 5, **opts}))


async def open_users(app, pilot, info: TableSchema | None = None, name="users"):
    await open_conn(app, pilot, "loc")
    if info is not None:
        app.sessions["loc"].infos[name] = info
    tree = app.query_one(ConnectionTree)
    tree_find(tree, "app").expand()
    await settle(app, pilot)
    node = tree_find(tree, name)
    await pilot.click(ConnectionTree, offset=(10, node.line), times=2)
    await settle_data(app, pilot)
    await pilot.pause()
    return app.data_panel, app.sessions["loc"]


async def edit_cell(app, pilot, panel, row, col, text):
    """Coloca el cursor, abre el campo con F2, escribe y confirma con Enter."""
    panel.grid.focus()
    panel.move_cursor_to(row, col)
    await pilot.press("f2")
    await pilot.pause()
    editor = panel.query_one(CellEditor)
    assert editor.display and editor.has_focus
    assert editor.region.y == panel.grid.region.y + 1 + row  # sobre la celda, bajo el encabezado
    editor.value = text
    await pilot.press("enter")
    await pilot.pause()
    if not panel.editing:  # confirmado: el foco vuelve a la cuadrícula (ctrl+s y flechas)
        assert panel.grid.has_focus


def bar_text(panel) -> str:
    return str(panel.query_one("#d-mode").render())


# ------------------------------------------------------------------- puro


@pytest.mark.parametrize(
    "type_name",
    ["integer[]", "bigint[]", "numeric(10,2)[]", "boolean[]", "double precision[]", "app.mood[]"],
)
def test_un_arreglo_se_escribe_como_texto_del_servidor(type_name):
    assert E.coerce("{1,2}", E.kind_of(type_name)) == "{1,2}"


def test_un_tipo_propio_que_empieza_como_numerico_sigue_siendo_texto():
    assert {E.kind_of(n) for n in ("realm", "float_mode", "number_kind", "money_box")} == {"text"}
    assert [E.kind_of(n) for n in ("real", "float8", "numeric(4,1)")] == [
        "float",
        "float",
        "decimal",
    ]


def test_conversion_por_tipo_y_valores_invalidos():
    assert E.coerce("42", E.kind_of("bigint unsigned")) == 42
    assert E.coerce(" 3.5 ", E.kind_of("double")) == 3.5
    assert E.coerce("sí", E.kind_of("boolean")) is True
    assert E.coerce("10.50", E.kind_of("numeric(10,2)")) == "10.50"
    assert E.coerce("a b", E.kind_of("varchar(9)")) == "a b"
    assert E.kind_of("interval") == "text" and E.kind_of("mixed", 7) == "int"
    for bad, kind in (("abc", "int"), ("1e999", "float"), ("quizá", "bool"), ("x", "decimal")):
        try:
            E.coerce(bad, kind)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} debió rechazarse como {kind}")
    assert not E.editable_value({"a": 1}) and not E.editable_value([1]) and E.editable_value("x")
    assert E.to_value(bytearray(b"\x01")) == b"\x01" and E.to_value(Decimal("1.5")) == "1.5"
    assert E.mongo_block("_id", "string") and E.mongo_block("_id", "string", new=True) == ""
    assert E.mongo_block("a.b", "int") and E.mongo_block("m", "object|string")
    assert E.mongo_block("n", "int|long") == "" and E.mongo_kind("int|null") == "int"
    assert E.mongo_kind("string", 5) == "int" and E.mongo_kind("mixed|int") == "text"


def test_solo_hay_edicion_con_clave_completa_en_columnas_mostradas():
    pk = TableSchema("t", COLS, ("id",))
    shown = ("id", "name")
    assert E.edit_block(pk, shown, is_view=False, read_only=False) == (("id",), "")
    assert E.edit_block(pk, shown, is_view=True, read_only=False)[1] == E.MSG_VIEW
    assert E.edit_block(pk, shown, is_view=False, read_only=True)[1] == E.MSG_READ_ONLY
    assert E.edit_block(pk, ("name",), is_view=False, read_only=False)[1] == E.MSG_KEY_HIDDEN
    assert E.edit_block(TableSchema("t", COLS), shown, is_view=False, read_only=False)[1] == (
        E.MSG_NO_PK
    )
    uniq = TableSchema("t", COLS, (), (IndexSchema("u", ("id",), True),))
    assert E.edit_block(uniq, shown, is_view=False, read_only=False)[0] == ("id",)
    loose = TableSchema("t", COLS, (), (IndexSchema("u", ("name",), True),))
    assert E.edit_block(loose, shown, is_view=False, read_only=False)[1] == E.MSG_NO_PK


def test_el_changeset_usa_la_clave_original_aunque_se_edite_la_clave():
    rows = [(1, "a"), (2, "b"), (3, "c")]
    buf = E.EditBuffer()
    buf.set_cell(0, 3, "id", 10, 1)
    buf.set_cell(0, 3, "name", "z", "a")
    buf.mark_delete(1, 3)
    buf.add_insert()
    buf.inserts[0]["name"] = "n"
    cs = E.build_change_set("t", None, ("id",), ("id", "name"), rows, buf)
    kinds = [(c.kind, dict(c.key), dict(c.values)) for c in cs.changes]
    assert kinds == [
        (EditKind.UPDATE, {"id": 1}, {"id": 10, "name": "z"}),
        (EditKind.DELETE, {"id": 2}, {}),
        (EditKind.INSERT, {}, {"name": "n"}),
    ]
    buf.set_cell(0, 3, "id", 1, 1)  # volver al original quita el cambio
    assert "id" not in buf.updates[0]


# ------------------------------------------------------------- con la tui


def test_editar_una_celda_y_enviar_con_clic_pasa_por_la_vista_previa(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, s = await open_users(app, pilot)
            await edit_cell(app, pilot, panel, 1, 1, "nuevo")
            tab = panel.current
            assert tab.edits.updates == {1: {"name": "nuevo"}}
            assert "1 cambio pendiente" in bar_text(panel)
            cell = panel.grid.get_cell_at(panel.grid.cursor_coordinate)
            assert str(cell) == "nuevo" and cell.style  # resaltada como pendiente
            n = len(s.select_calls)
            await click_when_idle(app, pilot, "#d-submit")
            modal = await wait_screen(app, pilot, PreviewEditsModal)
            assert modal.focused.id == "cancel" and s.edit_calls == []
            assert "UPDATE" in str(modal.query_one("#sql-text").render())
            await click_when_idle(app, pilot, "#send")
            await wait_for(lambda: s.edits_applied, pilot)
            await settle_data(app, pilot)
            change = s.edits_applied[0].changes[0]
            assert (change.kind, dict(change.key), dict(change.values)) == (
                EditKind.UPDATE,
                {"id": 1},
                {"name": "nuevo"},
            )
            assert tab.edits.empty and len(s.select_calls) == n + 1
            assert any("1 cambio aplicado" in m for m in notices(app))

    run(go())


def test_esc_cancela_la_edicion_y_ctrl_0_pone_null(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, _ = await open_users(app, pilot)
            panel.grid.focus()
            panel.move_cursor_to(0, 1)
            await pilot.press("enter")
            await pilot.pause()
            panel.query_one(CellEditor).value = "x"
            await pilot.press("escape")
            await pilot.pause()
            assert not panel.editing and panel.current.edits.empty and panel.grid.has_focus
            await pilot.press("enter")
            await pilot.pause()
            await pilot.press("ctrl+0")
            await pilot.pause()
            assert panel.current.edits.updates == {0: {"name": None}}

    run(go())


def test_sin_clave_vista_o_ambiente_read_only_la_cuadricula_es_de_solo_lectura(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            nokey = TableSchema("users", COLS)
            panel, s = await open_users(app, pilot, nokey)
            assert "Sin clave primaria: solo lectura" in bar_text(panel)
            panel.grid.focus()
            await pilot.press("f2")
            await pilot.pause()
            assert not panel.editing
            assert "Sin clave primaria: solo lectura" in notices(app, "warning")
            assert panel.query_one("#d-add").disabled and panel.query_one("#d-submit").disabled
            panel.current.is_view = True
            panel.render_rows()
            assert E.MSG_VIEW in bar_text(panel)
            panel.current.is_view, panel.current.read_only = False, True
            panel.render_rows()
            assert E.MSG_READ_ONLY in bar_text(panel)
            assert s.edit_calls == []

    run(go())


def test_ambiente_de_politica_read_only_abre_la_pestana_sin_edicion(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "prod")
            app.open_table("prod", "public", "users", False)
            await settle_data(app, pilot)
            panel = app.data_panel
            assert panel.current.read_only and E.MSG_READ_ONLY in bar_text(panel)

    run(go())


def test_valor_invalido_avisa_deja_el_campo_abierto_y_no_cambia_nada(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, _ = await open_users(app, pilot)
            await edit_cell(app, pilot, panel, 1, 0, "abc")
            assert panel.editing and panel.current.edits.empty
            assert any("Valor inválido para id" in m for m in notices(app, "warning"))
            await pilot.press("escape")
            await pilot.pause()
            assert not panel.editing

    run(go())


def test_confirmacion_requerida_escribe_el_nombre_y_reintenta_con_el_mismo_cambio(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, s = await open_users(app, pilot)
            s.edit_forced = Forced(Action.CONFIRM_TYPING_NAME, "local")
            await edit_cell(app, pilot, panel, 0, 1, "q")
            panel.grid.focus()
            await pilot.press("ctrl+s")
            await wait_screen(app, pilot, PreviewEditsModal)
            await click_when_idle(app, pilot, "#send")
            modal = await wait_screen(app, pilot, ConfirmRunModal, "#typed")
            assert s.edits_applied == []
            modal.query_one("#typed", Input).value = "local"
            await pilot.pause()
            await click_when_idle(app, pilot, "#confirm")
            await wait_for(lambda: s.edits_applied, pilot)
            first, retry = s.edit_calls
            assert first.confirmation is None and retry.confirmation.typed == "local"
            assert retry.confirmation.plan_id == s._edit_issued
            assert first.change_set == retry.change_set

    run(go())


def test_error_con_rollback_conserva_los_pendientes_y_avisa(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, s = await open_users(app, pilot)
            s.edit_error = EditFailed("id=1: afectó 0 filas", 0)
            await edit_cell(app, pilot, panel, 1, 1, "x")
            await pilot.press("ctrl+s")
            await wait_screen(app, pilot, PreviewEditsModal)
            await click_when_idle(app, pilot, "#send")
            await wait_for(lambda: s.edit_calls, pilot)
            await settle_data(app, pilot)
            assert panel.current.edits.count == 1 and s.edits_applied == []
            assert any("rollback" in m and "id=1" in m for m in notices(app, "error"))
            assert not panel.current.loading

    run(go())


def test_recargar_con_pendientes_pide_descartar_y_revert_los_limpia(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, s = await open_users(app, pilot)
            await edit_cell(app, pilot, panel, 0, 1, "x")
            n = len(s.select_calls)
            await click_when_idle(app, pilot, "#d-reload")
            await wait_screen(app, pilot, ChoiceModal)
            await pilot.press("escape")
            await pilot.pause()
            assert panel.current.edits.count == 1 and len(s.select_calls) == n
            await click_when_idle(app, pilot, "#d-reload")
            await wait_screen(app, pilot, ChoiceModal)
            await click_when_idle(app, pilot, "#yes")
            await settle_data(app, pilot)
            assert panel.current.edits.empty and len(s.select_calls) == n + 1
            await edit_cell(app, pilot, panel, 0, 1, "y")
            await click_when_idle(app, pilot, "#d-revert")
            await pilot.pause()
            assert panel.current.edits.empty and "Sin cambios pendientes" in bar_text(panel)

    run(go())


def test_insertar_y_borrar_filas_arma_insert_y_delete_con_la_clave_original(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, s = await open_users(app, pilot)
            await click_when_idle(app, pilot, "#d-add")
            tab = panel.current
            assert tab.view_rows == 6 and panel.grid.cursor_row == 5
            await edit_cell(app, pilot, panel, 5, 1, "nueva")
            panel.move_cursor_to(2, 1)
            await click_when_idle(app, pilot, "#d-del")
            assert tab.edits.deletes == {2} and tab.edits.inserts == [{"name": "nueva"}]
            assert "2 cambios pendientes" in bar_text(panel)
            panel.grid.focus()
            await pilot.press("ctrl+s")
            await wait_screen(app, pilot, PreviewEditsModal)
            await click_when_idle(app, pilot, "#send")
            await wait_for(lambda: s.edits_applied, pilot)
            got = [(c.kind, dict(c.key), dict(c.values)) for c in s.edits_applied[0].changes]
            assert got == [
                (EditKind.DELETE, {"id": 2}, {}),
                (EditKind.INSERT, {}, {"name": "nueva"}),
            ]

    run(go())


def test_clic_derecho_en_la_celda_actual_abre_el_menu_y_no_el_editor(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            panel, _ = await open_users(app, pilot)
            panel.grid.focus()
            panel.move_cursor_to(1, 0)
            await pilot.click("#d-table", offset=(4, 2), button=3)
            await pilot.pause()
            assert isinstance(app.screen, ContextMenu) and not panel.editing
            keys = [i.key for i in app.screen.items if not i.separator]
            assert keys[:5] == ["edit_cell", "set_null", "revert_cell", "delete_row", "dup_row"]
            await pilot.press("escape")

    run(go())


def test_mongo_edita_escalares_por_id_y_deja_id_y_anidados_de_solo_lectura(tmp_path):
    from test_tui_mongo import MONGO, POLICIES
    from tui_helpers import write_config

    cols = (Column("_id", "string"), Column("name", "string"), Column("meta", "object"))
    info = TableSchema(
        "users",
        (
            ColumnSchema("_id", "string", False),
            ColumnSchema("name", "string"),
            ColumnSchema("meta", "object"),
        ),
        ("_id",),
    )

    async def go():
        cfg = write_config(tmp_path / "cfgm", MONGO, POLICIES)
        opts = {"columns": cols, "row_data": [("a1", "Ana", '{"x": 1}')]}
        app = make_app(tmp_path, FakeFactory(session_opts=opts), config_path=cfg)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mg")
            app.sessions["mg"].infos["users"] = info
            app.open_table("mg", "app", "users", False)
            await settle_data(app, pilot)
            panel = app.data_panel
            panel.grid.focus()
            for col, why in ((0, "_id es inmutable"), (2, "Campo object: solo lectura")):
                panel.move_cursor_to(0, col)
                await pilot.press("f2")
                await pilot.pause()
                assert not panel.editing and any(why in m for m in notices(app, "warning"))
            await edit_cell(app, pilot, panel, 0, 1, "Eva")
            s = app.sessions["mg"]
            s.edit_error = None
            await pilot.press("ctrl+s")
            await wait_screen(app, pilot, PreviewEditsModal)
            await click_when_idle(app, pilot, "#send")
            await wait_for(lambda: s.edits_applied, pilot)
            change = s.edits_applied[0].changes[0]
            assert dict(change.key) == {"_id": "a1"} and dict(change.values) == {"name": "Eva"}

    run(go())

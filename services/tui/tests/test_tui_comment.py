# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# ctrl+/: reglas por motor, secuencias reales de terminal, selección, menú y modo vim.
from __future__ import annotations

import pytest
from tdb_contracts import Engine
from tdb_tui import terminal_keys
from tdb_tui.comment import apply_edits, toggle_edits
from tdb_tui.keymap import KEYMAP, resolve_keymap
from tdb_tui.menu import ContextMenu
from tdb_tui.screens import HelpModal
from textual._xterm_parser import XTermParser
from textual.widgets.text_area import Selection
from tui_helpers import (
    CONNECTIONS,
    SIZE,
    gate_sample,
    make_app,
    menu_choose_keys,
    open_conn,
    run,
    settle,
    wait_screen,
    write_config,
)

MONGO = (
    CONNECTIONS
    + """
[[connections]]
id = "mg"
name = "Mongo Local"
folder = "Local"
engine = "mongodb"
host = "127.0.0.1"
port = 27017
user = "root"
environment = "local"
secret_ref = "tdb/mg"
"""
)
SQL = "select a\n    from t\n\n    where x = 1;"


def toggled(text: str, engine: Engine | None, first: int = 0, last: int | None = None) -> str:
    lines = text.split("\n")
    last = len(lines) - 1 if last is None else last
    return "\n".join(apply_edits(lines, toggle_edits(lines, first, last, engine)))


def test_comenta_a_la_sangria_minima_sin_tocar_vacias_y_descomenta():
    commented = "    -- a\n\n    --   b"
    assert toggled("    a\n\n      b", Engine.MYSQL) == commented
    assert toggled(commented, Engine.MYSQL) == "    a\n\n      b"
    assert toggled("-- a\nb", Engine.MYSQL) == "-- -- a\n-- b"  # mezcla: se comentan todas
    assert toggled("// a\n//b", Engine.MONGODB) == "a\nb"
    assert toggled("db.t.find()", Engine.MONGODB) == "// db.t.find()"
    assert toggled("\n   ", None) == "\n   "


@pytest.mark.parametrize(
    ("engine", "expected"),
    [
        (Engine.MYSQL, "-- --x"),  # en MySQL `--x` no es comentario: se comenta
        (Engine.MARIADB, "-- --x"),
        (None, "-- --x"),
        (Engine.POSTGRESQL, "x"),
    ],
)
def test_guiones_sin_espacio_solo_se_descomentan_donde_son_comentario(engine, expected):
    assert toggled("--x", engine) == expected
    assert toggled("--", engine) == ""  # `--` al final de la línea es comentario en todos
    assert toggled("--\tx", engine) == "\tx"


def test_keymap_toml_admite_los_nombres_de_las_teclas_nuevas():
    keys = ["ctrl+slash", "ctrl+underscore"]
    merged = resolve_keymap({"toggle_comment": keys})
    assert merged["toggle_comment"] == tuple(keys)
    assert KEYMAP["toggle_comment"] == (*keys, "ctrl+shift+7")


async def send_bytes(app, pilot, data: str) -> None:
    """Los bytes tal como los lee el driver: analizador de Textual y cola de la app."""
    terminal_keys.install()
    events = list(XTermParser().feed(data))
    assert events, repr(data)
    for event in events:
        app.post_message(event)
    await settle(app, pilot)


async def editor(app, pilot, text: str, conn: str = "loc"):
    ed = await open_conn(app, pilot, conn, text)
    ed.focus()
    await settle(app, pilot)
    return ed


@pytest.mark.parametrize(
    "data",
    gate_sample(
        ["\x1f", "\x1b[47;5u", "\x1b[27;5;47~", "\x1b[55;6u", "\x1b[27;6;55~"],
        3,
    ),
)
def test_secuencia_real_de_terminal_comenta_y_baja_una_linea(tmp_path, data):
    async def go():
        app = make_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await editor(app, pilot, "select 1;\nselect 2;")
            await send_bytes(app, pilot, data)
            assert ed.text == "-- select 1;\nselect 2;"
            assert ed.cursor_location == (1, 0)
            await pilot.press("ctrl+z")
            assert ed.text == "select 1;\nselect 2;"

    run(go())


def test_seleccion_se_conserva_excluye_la_columna_cero_y_deshace_de_una(tmp_path):
    async def go():
        app = make_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await editor(app, pilot, SQL + "\nfin")
            ed.move_cursor((3, 14))
            await pilot.press("z")  # escritura previa: su deshacer no se mezcla
            typed = ed.text
            ed.selection = Selection((0, 0), (4, 0))
            await pilot.press("ctrl+underscore")
            assert ed.text == "-- select a\n--     from t\n\n--     where x = z1;\nfin"
            assert ed.selection == Selection((0, 0), (4, 0))
            await pilot.press("ctrl+z")
            assert ed.text == typed
            ed.selection = Selection((3, 8), (1, 4))  # hacia atrás
            await pilot.press("ctrl+slash")
            assert ed.text.split("\n")[1] == "    -- from t"
            assert ed.selected_text.startswith("-- from t")  # el marcador queda dentro
            await pilot.press("ctrl+slash")
            assert ed.text == typed and ed.selection == Selection((3, 8), (1, 4))

    run(go())


def test_mongo_usa_barras_menu_contextual_ayuda_y_nada_detras_de_un_modal(tmp_path):
    async def go():
        app = make_app(tmp_path, config_path=write_config(tmp_path / "cfg", MONGO))
        async with app.run_test(size=SIZE) as pilot:
            ed = await editor(app, pilot, "db.t.find()", "mg")
            await pilot.click(ed, button=3)
            await wait_screen(app, pilot, ContextMenu)
            await menu_choose_keys(app, pilot, "toggle_comment")
            assert ed.text == "// db.t.find()"
            await pilot.press("f1")
            await wait_screen(app, pilot, HelpModal)
            body = "\n".join(str(w.render()) for w in app.screen.query("Static"))
            assert "ctrl+slash, ctrl+underscore, ctrl+shift+7" in body
            await pilot.press("ctrl+slash")
            assert ed.text == "// db.t.find()"

    run(go())


async def vim_editor(app, pilot, text: str):
    ed = await editor(app, pilot, text)
    await pilot.press("alt+v")
    await settle(app, pilot)
    ed.move_cursor((0, 0))
    await settle(app, pilot)
    assert ed.vim is not None and ed.vim.label == "NORMAL"
    return ed


def synced(ed) -> bool:
    return ed.vim.engine.text == ed.text and ed.vim.engine.internal_errors == []


def test_vim_normal_baja_una_linea_u_lo_deshace_y_el_punto_no_ensucia(tmp_path):
    async def go():
        app = make_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await vim_editor(app, pilot, SQL)
            await send_bytes(app, pilot, "\x1f")
            assert ed.text == "-- " + SQL and ed.cursor_location == (1, 0) and synced(ed)
            assert ed.vim.label == "NORMAL"
            await pilot.press("G", "full_stop")
            assert ed.text == "-- " + SQL and synced(ed)
            await pilot.press("u")
            assert ed.text == SQL and synced(ed)
            await pilot.press("ctrl+r")
            assert ed.text == "-- " + SQL and synced(ed)

    run(go())


def test_vim_insert_sigue_en_insert_y_u_deshace_solo_el_comentario(tmp_path):
    async def go():
        app = make_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await vim_editor(app, pilot, "uno\ndos")
            await pilot.press("A", "x")
            await send_bytes(app, pilot, "\x1b[47;5u")
            assert ed.text == "-- unox\ndos" and ed.vim.label == "INSERT" and synced(ed)
            assert ed.cursor_location == (1, 3)
            await pilot.press("y", "escape")
            assert ed.text == "-- unox\ndosy"
            await pilot.press("u")
            assert ed.text == "-- unox\ndos"
            await pilot.press("u")
            assert ed.text == "unox\ndos"
            await pilot.press("u")
            assert ed.text == "uno\ndos" and synced(ed)

    run(go())


@pytest.mark.parametrize("keys", [("v", "j"), ("V", "j")])
def test_vim_visual_comenta_el_tramo_vuelve_a_normal_y_u_lo_deshace(tmp_path, keys):
    async def go():
        app = make_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await vim_editor(app, pilot, "  uno\n  dos\ntres")
            await pilot.press(*keys)
            await pilot.press("ctrl+underscore")
            assert ed.text == "  -- uno\n  -- dos\ntres" and synced(ed)
            assert ed.vim.label == "NORMAL" and ed.cursor_location == (0, 2)
            await pilot.press("u")
            assert ed.text == "  uno\n  dos\ntres" and synced(ed)

    run(go())

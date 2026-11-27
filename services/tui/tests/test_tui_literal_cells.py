# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Texto hostil (marcado, secuencias de terminal, controles) literal e inofensivo en toda la tui.
from __future__ import annotations

from typing import Any

from fake_session import FakeFactory
from rich.cells import cell_len
from rich.text import Text
from tdb_contracts import Column, ColumnSchema, TableSchema
from tdb_session.api import OnFailure
from tdb_tui.diff_screen import SchemaPickModal
from tdb_tui.history_screen import HistoryScreen
from tdb_tui.mark_detail import MarkDetailModal
from tdb_tui.model import MAX_CELL, cell_text
from tdb_tui.schema_tree import ConnectionTree, TreeSearchBar
from textual.widgets import Input, Select, Static, Tree
from textual.widgets._tooltip import Tooltip
from tui_helpers import (
    CONNECTIONS,
    SIZE,
    make_app,
    open_conn,
    run,
    settle,
    settle_data,
    tree_find,
    wait_for,
    wait_screen,
    write_config,
)

OSC = "\x1b]0;t\x07rojo\x1b[31mX"
CLICK = "[@click=app.quit]x[/]"
BIDI = "a\u202eb\u2066c\u200fd"
# (valor guardado, cómo debe verse en la cuadrícula)
HOSTILE = (
    ("a[/]b", "a[/]b"),
    (CLICK, CLICK),
    ("[bold]y[/bold] :smile:", "[bold]y[/bold] :smile:"),
    (OSC, "␛]0;t␇rojo␛[31mX"),
    ("uno\ndos\ttres\r", "uno↵dos⇥tres␍"),
    ("uno\\ndos", "uno\\ndos"),
    ("日　本\xa0é 👩‍💻", "日　本\xa0é 👩‍💻"),
    (BIDI, "a<U+202E>b<U+2066>c<U+200F>d"),
    ("c\x00\x7f\x9b\u2028", "c␀␡<U+009B><U+2028>"),
)
ALIAS = "[@click=app.quit]al[/] \x1b[2J"
ALIAS_SEEN = "[@click=app.quit]al[/] ␛[2J"
COLUMNS = (Column("id", "int"), Column(ALIAS, "text"))
ROWS = [(n, value) for n, (value, _) in enumerate(HOSTILE)]
NAME = "Zq[/]\x1b]9;n\x07"
UNSAFE = "\x00\x07\x08\x1b\x7f\x85\x9b\u061c\u200e\u200f\u2028\u2029\u202a\u202e\u2066\u2069"


def painted(app) -> str:
    """Pantalla completa tal como sale a la terminal; falla ante un control o una acción."""
    lines = []
    for strip in app.screen._compositor.render_strips():
        for seg in strip:
            if seg.control:
                continue
            assert not set(seg.text) & set(UNSAFE + "\r\t\n"), repr(seg.text)
            meta = (seg.style.meta if seg.style else None) or {}
            assert "app.quit" not in str(meta), meta
        lines.append("".join(s.text for s in strip if not s.control))
    return "\n".join(lines)


def spans_of(cell: Text) -> list[tuple[str, str]]:
    return [(cell.plain[s.start : s.end], str(s.style)) for s in cell.spans]


async def show_tooltip(app, pilot, content: Any) -> str:
    """Pinta `content` en el `Tooltip` de la pantalla, como hace Textual al pasar el ratón."""
    tip = app.screen.query_one(Tooltip)
    tip.update(content)
    tip.display = True
    await pilot.pause()
    seen = painted(app)
    tip.display = False
    return seen


def hostile_app(tmp_path, **kwargs):
    factory = FakeFactory(session_opts={"columns": COLUMNS, "row_data": ROWS})
    return make_app(tmp_path, factory, **kwargs)


def test_resultados_muestran_el_dato_literal_y_copian_el_valor_real(tmp_path):
    async def go():
        app = hostile_app(tmp_path)
        async with app.run_test(size=SIZE, tooltips=True) as pilot:
            await open_conn(app, pilot, text="SELECT 1")
            await pilot.press("f5")
            await settle(app, pilot)
            table = app.results.table
            seen = painted(app)
            assert ALIAS_SEEN in seen
            muted = app.tdb_var("tdb-muted").lower()
            for row, (value, shown) in enumerate(HOSTILE):
                cell = table.get_cell_at((row, 1))
                assert isinstance(cell, Text) and cell.plain == shown, (value, cell)
                assert shown in seen, (shown, seen)
                app.results.move_cursor_to(row, 1)
                assert app.results.cell_text() == value
            newline = spans_of(table.get_cell_at((4, 1)))
            assert [t for t, _ in newline] == ["↵", "⇥", "␍"]
            assert all(muted in style.lower() for _, style in newline)
            assert spans_of(table.get_cell_at((5, 1))) == []  # el `\n` escrito es texto normal
            assert spans_of(table.get_cell_at((6, 1))) == []
            await pilot.press("f6")
            table.focus()
            table.move_cursor(row=0, column=1)
            await pilot.press("shift+down")
            assert table.selection_rects() == [(0, 1, 1, 1)]
            assert app.results.sort_by(1).startswith(ALIAS)
            await pilot.pause()
            assert ALIAS_SEEN + " ▲" in painted(app)
            long = "x" * (MAX_CELL + 50)
            app.results.set_result(COLUMNS, [(1, long), (2, "\x1b" * 999)], False, None)
            await pilot.pause()
            assert table.get_cell_at((0, 1)).plain == "x" * (MAX_CELL - 1) + "…"
            assert table.get_cell_at((1, 1)).plain == "␛" * (MAX_CELL - 1) + "…"
            assert app.results.rows[0][1] == long

    run(go())


def test_modo_ascii_usa_escapes_atenuados_distintos_del_texto_escrito(tmp_path):
    cfg = write_config(tmp_path / "cfg")
    (cfg / "theme.toml").write_text('icons = "ascii"\n', encoding="utf-8")

    async def go():
        app = hostile_app(tmp_path, config_path=cfg)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, text="SELECT 1")
            await pilot.press("f5")
            await settle(app, pilot)
            table = app.results.table
            real, typed = table.get_cell_at((4, 1)), table.get_cell_at((5, 1))
            assert real.plain == "uno\\ndos\\ttres\\r" and typed.plain == "uno\\ndos"
            assert [t for t, _ in spans_of(real)] == ["\\n", "\\t", "\\r"]
            assert spans_of(typed) == []
            assert table.get_cell_at((3, 1)).plain == "\\x1b]0;t\\x07rojo\\x1b[31mX"
            assert table.get_cell_at((7, 1)).plain == "a\\u202eb\\u2066c\\u200fd"
            app.results.set_result(COLUMNS, [(1, "x" * (MAX_CELL - 3) + "\x1btail")], False, None)
            assert table.get_cell_at((0, 1)).plain == "x" * (MAX_CELL - 3) + "…"
            painted(app)

    run(go())


def test_panel_de_datos_literal_con_pendientes_borradas_y_editor_con_valor_real(tmp_path):
    async def go():
        app = hostile_app(tmp_path)
        async with app.run_test(size=(160, 45)) as pilot:
            await open_conn(app, pilot)
            session = app.sessions["loc"]
            session.infos["users"] = TableSchema(
                "users", (ColumnSchema("id", "int", False), ColumnSchema(ALIAS, "text")), ("id",)
            )
            app.open_table("loc", "app", "users", False)
            await settle_data(app, pilot)
            panel = app.data_panel
            grid, tab = panel.grid, panel.current
            assert ALIAS_SEEN in painted(app)
            for row, (_, shown) in enumerate(HOSTILE):
                cell = grid.get_cell_at((row, 1))
                assert isinstance(cell, Text) and cell.plain == shown
            grid.focus()
            grid.move_cursor(row=4, column=1)
            assert panel.cell_text() == HOSTILE[4][0] == cell_text(tab.rows[4][1])
            await pilot.press("enter")
            await wait_for(lambda: panel.editing, pilot)
            assert panel.query_one("#d-cell", Input).value == HOSTILE[4][0]
            painted(app)
            await pilot.press("enter")
            await pilot.pause()
            assert tab.edits.empty  # el valor real sin tocar no cuenta como cambio
            tab.edits.updates[0] = {ALIAS: "nuevo\n[/]"}
            tab.edits.deletes.add(1)
            panel.render_rows()
            await pilot.pause()
            pending, deleted = grid.get_cell_at((0, 1)), grid.get_cell_at((1, 1))
            assert pending.plain == "nuevo↵[/]" and "bold" in str(pending.style)
            assert [t for t, _ in spans_of(pending)] == ["↵"]
            assert deleted.plain == CLICK and "strike" in str(deleted.style)
            painted(app)

    run(go())


def test_historial_y_selector_de_diff_con_texto_hostil(tmp_path):
    cfg = write_config(
        tmp_path / "cfg",
        CONNECTIONS.replace('"Local MySQL"', '"Zq[/]\\u001b]9;n\\u0007"'),
    )
    sql = "SELECT '[@click=app.quit]x[/] a[/]b \x1b]9 t\x07'"

    async def go():
        app = make_app(tmp_path, FakeFactory(), config_path=cfg)
        async with app.run_test(size=(200, 45)) as pilot:
            await open_conn(app, pilot, text=sql)
            await pilot.press("f5")
            await settle(app, pilot)
            await app.run_action("history")
            screen = await wait_screen(app, pilot, HistoryScreen, "#h-table")
            await wait_for(lambda: screen.idle and screen.entries, pilot)
            await pilot.pause()
            seen = painted(app)
            assert "Zq[/]␛]9;n␇" in seen and "[@click=app.quit]x[/] a[/]b ␛]9 t␇" in seen
            assert screen.entries[0].text == sql
            screen.query_one("#h-conn", Select).value = "loc"
            await wait_for(lambda: screen.idle, pilot)
            screen.query_one("#h-conn", Select).focus()
            await pilot.press("enter")
            await pilot.pause()
            assert "Zq[/]" in painted(app)
            await pilot.press("escape", "escape")
            await settle(app, pilot)
            await app.run_action("schema_diff")
            modal = await wait_screen(app, pilot, SchemaPickModal, "#sd-left")
            modal.query_one("#sd-left", Select).focus()
            await pilot.press("enter")
            await pilot.pause()
            assert "Zq[/]" in painted(app)

    run(go())


def test_arbol_gestor_y_tooltips_con_nombres_hostiles(tmp_path):
    cfg = write_config(
        tmp_path / "cfg",
        CONNECTIONS.replace('folder = "Local"', 'folder = "[bold]Fo\\u001b"'),
    )
    db, table = "Db[/]\x1b", "Tb[@click=app.quit]x[/]_" + "l" * 40

    async def go():
        app = make_app(tmp_path, FakeFactory(), config_path=cfg)
        async with app.run_test(size=(160, 45), tooltips=True) as pilot:
            await open_conn(app, pilot)
            assert "[bold]Fo" in painted(app)
            session = app.sessions["loc"]
            session.tables = {db: [table]}
            tree = app.query_one(ConnectionTree)
            tree.add_databases("loc", [db, "[bold]o[/bold]"])
            await pilot.pause()
            assert "Db[/]" in painted(app) and "[bold]o[/bold]" in painted(app)
            tree_find(tree, db).expand()
            await settle(app, pilot)
            tree.focus()
            tree.move_cursor(tree_find(tree, table))
            await pilot.pause()
            assert "Tb[@click" in await show_tooltip(app, pilot, tree.tooltip)
            tree.set_filter("zz[/]")
            await pilot.pause()
            info = app.query_one(TreeSearchBar).query_one("#tree-search-info", Static)
            assert "«zz[/]»" in await show_tooltip(app, pilot, info.tooltip)
            await open_conn(app, pilot, "prod")
            app.sessions["prod"].schemas = {"ventas": ["Sc[/]b"]}
            tree.set_filter("")
            tree_find(tree, "ventas").expand()
            await settle(app, pilot)
            assert tree_find(tree, "Sc[/]b") is not None
            painted(app)
            await app.run_action("connections")
            await pilot.pause()
            assert app.screen.query_one("#cm-tree", Tree)
            assert "[bold]Fo" in painted(app)

    run(go())


def test_mensaje_del_servidor_en_marca_tooltip_avisos_y_mensajes(tmp_path):
    error = "[@click=app.quit]x[/] a[/]b \x1b]0;t\x07"

    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"fail_on": "bad"}))
        async with app.run_test(size=(160, 45), tooltips=True, notifications=True) as pilot:
            ed = await open_conn(app, pilot, text="select bad;")
            app.set_on_failure(OnFailure.STOP)
            await pilot.press("f5")
            await settle(app, pilot)
            await wait_for(lambda: app.run_state is None and ed.marks.marks, pilot)
            mark = ed.marks.marks[0]
            mark.detail = mark.message = error
            ed.refresh()
            app.results.add_messages([error])
            app.results.flush_messages(500)
            app.notify(error, severity="error")
            await pilot.pause()
            assert "a[/]b" in painted(app)
            await pilot.hover(ed, offset=(2, 1))
            await pilot.pause()
            assert "a[/]b" in await show_tooltip(app, pilot, ed.tooltip)
            app.results.query_one("#res-tabs").active = "msg-pane"
            await pilot.pause()
            assert "a[/]b" in painted(app)
            await app.run_action("mark_detail")
            await wait_screen(app, pilot, MarkDetailModal)
            assert "a[/]b" in painted(app)
            await pilot.press("escape")
            await app.run_action("notifications")
            await pilot.pause()
            assert "a[/]b" in painted(app)
            ed.text = "-- " + error
            await pilot.press("escape")
            await pilot.pause()
            assert "a[/]b" in painted(app) and ed.text.endswith(error)

    run(go())


def test_los_caracteres_que_el_filtro_quita_no_ocupan_celda():
    from tdb_tui.output_filter import UNSAFE_RE

    unsafe = [chr(n) for n in range(0x2100) if UNSAFE_RE.fullmatch(chr(n))]
    assert set(UNSAFE) <= set(unsafe)
    assert all(cell_len(f"a{c}b") == 2 for c in unsafe)
    assert not any(UNSAFE_RE.search(c) for c in "‍　\xa0é日 ")

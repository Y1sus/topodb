# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval corto: datos hostiles guardados en el servidor se ven literales en la tui real.
# ruff: noqa: E501, S608
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("tdb_tui")
from table_eval_helpers import SQL_ENGINES, q  # noqa: E402
from tdb_contracts import ChangeSet, EditKind, RowChange  # noqa: E402
from test_tui_flows_eval import (  # noqa: E402, F401
    _keyring_tripwire,
    off,
    open_tui,
    record_card,
    run,
)
from tui_exit_helpers import Card, Verifier, conn_id, write_config  # noqa: E402

pytestmark = pytest.mark.eval

TABLE = "uif_lit"
ALIAS = "[@click=app.quit]al[/]"
# (valor guardado en el servidor, cómo debe verse)
HOSTILE = (
    ("a[/]b", "a[/]b"),
    ("[@click=app.quit]x[/]", "[@click=app.quit]x[/]"),
    ("[bold]y[/bold] :smile:", "[bold]y[/bold] :smile:"),
    ("\x1b]0;t\x07rojo\x1b[31mX", "␛]0;t␇rojo␛[31mX"),
    ("uno\ndos\ttres\r", "uno↵dos⇥tres␍"),
    ("uno\\ndos", "uno\\ndos"),
    ("日　本\xa0é", "日　本\xa0é"),
    ("a\u202eb", "a<U+202E>b"),
)
VALUES = [value for value, _ in HOSTILE]
SHOWN = [shown for _, shown in HOSTILE]
FORBIDDEN = set("\x00\x07\x08\t\n\r\x1b\x7f\x9b\u200e\u200f\u202e\u2066")


@pytest.fixture
def ctx(request, tmp_path, eval_env, sql, driver_factory, caplog):
    engine = request.node.callspec.params["engine"]
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    write_config(cfg, eval_env, sql.database)
    v = Verifier(driver_factory, engine)
    v.drop(TABLE)
    charset = "" if engine == "postgresql" else " CHARACTER SET utf8mb4"
    v.exec(f"CREATE TABLE {TABLE} (id INT NOT NULL PRIMARY KEY, v VARCHAR(100) NOT NULL){charset}")
    rows = [RowChange(EditKind.INSERT, {}, {"id": i, "v": val}) for i, val in enumerate(VALUES)]
    v.driver.apply_changes(ChangeSet(TABLE, None, rows))  # parametrizado: sin literales escapados
    yield SimpleNamespace(
        engine=engine,
        cfg=cfg,
        eval_env=eval_env,
        sql=sql,
        tmp=tmp_path,
        caplog=caplog,
        v=v,
        state=tmp_path / "state",
    )
    v.reopen()
    v.drop(TABLE)


def screen_of(t) -> tuple[str, bool, bool]:
    """(texto pintado, sale algún control, hay una acción clicable creada por un dato)."""
    lines, control, action = [], False, False
    for strip in t.app.screen._compositor.render_strips():
        segments = [s for s in strip if not s.control]
        control = control or any(FORBIDDEN & set(s.text) for s in segments)
        action = action or any(
            "app.quit" in str((s.style.meta if s.style else None) or {}) for s in segments
        )
        lines.append("".join(s.text for s in segments))
    return "\n".join(lines), control, action


def column_of(grid) -> list[str]:
    return [grid.get_cell_at((i, 1)).plain for i in range(grid.row_count)]


async def check_screen(t, card: Card, where: str, grid, header: str) -> None:
    await t.pilot.pause()
    text, control, action = screen_of(t)
    labels = [column.label.plain for column in grid.columns.values()]
    card.ok(f"{where}_header_literal", labels == ["id", header] and header in text)
    card.ok(f"{where}_values_literal_on_screen", all(shown in text for shown in SHOWN))
    card.ok(f"{where}_no_terminal_controls", not control)
    card.ok(f"{where}_no_actions_from_data", not action)


async def scenario_literal_cells(ctx) -> Card:
    card = Card()
    cid = conn_id(ctx.engine, "local")
    async with open_tui(ctx) as t:
        await t.open_connection(cid)
        alias = q(ctx.engine, ALIAS)
        await t.set_script(
            f"SELECT id, v AS {alias} FROM {TABLE} ORDER BY id LIMIT 20", typed=False
        )
        t.editor.focus()
        await t.run_key("f5")
        grid = t.panel.table
        card.ok("results_cells", column_of(grid) == SHOWN)
        await check_screen(t, card, "results", grid, ALIAS)
        raw = []
        for row in range(grid.row_count):
            t.panel.move_cursor_to(row, 1)
            raw.append(t.panel.cell_text())
        card.ok("results_clipboard_text_is_raw", raw == VALUES)

        t.app.open_table(cid, None, TABLE, False)
        panel = t.app.data_panel
        await t.until(
            lambda: (
                t.app.run_state is None
                and panel.current is not None
                and panel.current.loaded
                and not panel.current.loading
                and panel.grid.row_count == len(VALUES)
            ),
            30,
            "datos de la tabla",
        )
        card.ok("data_cells", column_of(panel.grid) == SHOWN)
        await check_screen(t, card, "data", panel.grid, "v")
        card.ok("data_values_are_raw", [r[1] for r in panel.current.rows] == VALUES)
        stored = await off(ctx.v.rows, f"SELECT v FROM {TABLE} ORDER BY id")
        card.ok("server_values_untouched", [r[0] for r in stored] == VALUES)
        card.merge_audit(t.audit())
        await t.quit()
    return card


@pytest.mark.parametrize("engine", list(SQL_ENGINES))
@pytest.mark.timeout(180)
def test_tui_flows_literal_cells(engine, ctx, record):
    record_card(record, f"tui_flows_literal_cells_{engine}", run(scenario_literal_cells(ctx)))

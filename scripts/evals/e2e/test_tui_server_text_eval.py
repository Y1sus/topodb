# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval corto: json y arreglos de PostgreSQL en la tui real se copian como INSERT sin cambiar.
# ruff: noqa: E501, S608
from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("tdb_tui")
from tdb_contracts import ArrayText, JsonText, ServerText  # noqa: E402
from tdb_tui.model import cell_text  # noqa: E402
from test_tui_flows_eval import (  # noqa: E402, F401
    _keyring_tripwire,
    edit_cell,
    off,
    open_tui,
    press,
    record_card,
    run,
    send_changes,
)
from tui_exit_helpers import Card, Verifier, conn_id, write_config  # noqa: E402

pytestmark = pytest.mark.eval

SCHEMA = "uif_srv"
BIG = "12345678901234567890.123"
TEXTS = ["a", None, "b,c", 'say "hi"', "back\\slash", "NULL"]
# columna -> (tipo, literal SQL, clase que debe llegar a la cuadrícula, valor al copiar como JSON)
COLUMNS = {
    "j": ("json", """'{"a":\n 1}'""", JsonText, {"a": 1}),
    "jb": ("jsonb", f"'{BIG}'", JsonText, Decimal(BIG)),
    "js": ("jsonb", """'"txt"'""", JsonText, "txt"),
    "ta": (
        "text[]",
        r"""ARRAY['a', NULL, 'b,c', 'say "hi"', E'back\\slash', 'NULL']""",
        ArrayText,
        TEXTS,
    ),
    "ia": ("int[]", "'{1,2,3}'", ArrayText, [1, 2, 3]),
    "m2": ("int[]", "'{{1,2},{3,4}}'", ArrayText, [[1, 2], [3, 4]]),
    "ja": (
        "jsonb[]",
        """ARRAY['{"a": 1}'::jsonb, '"x"'::jsonb, NULL]""",
        ArrayText,
        [{"a": 1}, "x", None],
    ),
    # los arreglos de tipos propios ya llegaban como texto: siguen siendo un `str` normal
    "ea": (f"{SCHEMA}.mood[]", f"ARRAY['happy', 'sad, very']::{SCHEMA}.mood[]", str, None),
    "d": (f"{SCHEMA}.doc", """'{"k": [1, 2]}'""", JsonText, {"k": [1, 2]}),
    "note": ("text", "'plano'", str, "plano"),
}
NAMES = list(COLUMNS)
ARRAYS = {"ia": "{1,2}", "na": "{1.50,2.00}", "ba": "{t,f}", "ea": "{happy}"}


@pytest.fixture
def ctx(request, tmp_path, eval_env, sql, driver_factory, caplog):
    engine = request.node.callspec.params["engine"]
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    write_config(cfg, eval_env, sql.database)
    v = Verifier(driver_factory, engine)
    drop = f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"
    v.exec(drop)
    v.exec(f"CREATE SCHEMA {SCHEMA}")
    v.exec(f"CREATE TYPE {SCHEMA}.mood AS ENUM ('happy', 'sad, very')")
    v.exec(f"CREATE DOMAIN {SCHEMA}.doc AS jsonb")
    columns = ", ".join(f"{name} {spec[0]}" for name, spec in COLUMNS.items())
    v.exec(f"CREATE TABLE {SCHEMA}.t (id int PRIMARY KEY, {columns})")
    v.exec(f"CREATE TABLE {SCHEMA}.twin (LIKE {SCHEMA}.t INCLUDING ALL)")
    values = ", ".join(spec[1] for spec in COLUMNS.values())
    v.exec(f"INSERT INTO {SCHEMA}.t (id, {', '.join(NAMES)}) VALUES (1, {values})")
    v.exec(
        f"CREATE TABLE {SCHEMA}.arr "
        f"(id int PRIMARY KEY, ia int[], na numeric(10,2)[], ba boolean[], ea {SCHEMA}.mood[])"
    )
    v.exec(f"INSERT INTO {SCHEMA}.arr (id) VALUES (1)")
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
    v.exec(drop)


async def scenario_server_text(ctx) -> Card:
    card = Card()
    cid = conn_id(ctx.engine, "local")
    await off(ctx.v.reopen)
    as_text = ", ".join(f"{name}::text" for name in NAMES)
    server = (await off(ctx.v.rows, f"SELECT {as_text} FROM {SCHEMA}.t"))[0]
    async with open_tui(ctx) as t:
        await t.open_connection(cid)
        t.app.open_table(cid, SCHEMA, "t", False)
        panel = t.app.data_panel
        await t.until(
            lambda: (
                t.app.run_state is None
                and panel.current is not None
                and panel.current.loaded
                and not panel.current.loading
                and panel.current.schema is not None
            ),
            30,
            "datos de la tabla",
        )
        tab = panel.current
        card.ok("table_is_editable", tab.edit_state() == (("id",), ""))
        row = tab.rows[0][1:]
        for name, value, text in zip(NAMES, row, server, strict=True):
            kind = COLUMNS[name][2]
            exact = isinstance(value, kind) and (
                kind is not str or not isinstance(value, ServerText)
            )
            card.ok(f"{name}_arrives_as_{kind.__name__}", exact)
            card.ok(f"{name}_is_server_text", cell_text(value) == text)
            shown = panel.grid.get_cell_at((0, NAMES.index(name) + 1)).plain
            card.ok(f"{name}_painted", shown == text.replace("\n", "↵"))

        for column, name in enumerate(NAMES, 1):
            if COLUMNS[name][2] is str:
                continue
            panel.grid.focus()
            panel.move_cursor_to(0, column)
            await t.press("f2")
            await t.pilot.pause()
            card.ok(f"{name}_is_read_only", not panel.editing and tab.edits.empty)
        panel.grid.focus()
        panel.move_cursor_to(0, NAMES.index("note") + 1)
        await t.press("f2")
        await t.until(lambda: panel.editing, 10, "una columna de texto sí se edita")
        await t.press("escape")

        panel.grid.focus()
        t.app.copy_as(panel.grid, "json")
        await t.until(lambda: t.app.clipboard.startswith("["), 15, "copia como JSON")
        copied = t.app.clipboard
        doc = json.loads(copied, parse_float=Decimal)[0]
        for name, (*_, want) in COLUMNS.items():
            if name == "ea":
                want = server[NAMES.index(name)]
            card.ok(f"{name}_json_nested", doc[name] == want and type(doc[name]) is type(want))
        card.ok("json_keeps_every_digit", BIG in copied)

        t.app.copy_as(panel.grid, "insert")
        await t.until(lambda: t.app.clipboard.startswith("INSERT INTO"), 15, "copia como INSERT")
        statement = t.app.clipboard.rstrip().removesuffix(";")
        target = f'"{SCHEMA}"."t"'
        card.ok("insert_targets_the_table", statement.count(target) == 1)
        await off(ctx.v.exec, statement.replace(target, f'"{SCHEMA}"."twin"', 1))
        await off(ctx.v.reopen)
        same = ", ".join(f"a.{n}::text IS NOT DISTINCT FROM b.{n}::text" for n in NAMES)
        result = await off(
            ctx.v.rows, f"SELECT {same} FROM {SCHEMA}.t a JOIN {SCHEMA}.twin b USING (id)"
        )
        card.num("twin_rows", len(result), "==", 1)
        for name, equal in zip(NAMES, result[0] if result else [False] * len(NAMES), strict=True):
            card.ok(f"{name}_insert_round_trip", equal is True)
        await array_edits(ctx, card, t, cid)
        card.merge_audit(t.audit())
        await t.quit()
    return card


async def array_edits(ctx, card, t, cid) -> None:
    """Celda NULL y fila nueva de arreglos numéricos, booleanos y de enum: llegan al servidor."""
    t.app.open_table(cid, SCHEMA, "arr", False)
    panel = t.app.data_panel
    await t.until(
        lambda: (
            panel.current is not None
            and panel.current.table == "arr"
            and panel.current.loaded
            and not panel.current.loading
            and panel.current.schema is not None
        ),
        30,
        "datos de arr",
    )
    tab = panel.current
    for column, text in enumerate(ARRAYS.values(), 1):
        await edit_cell(t, panel, 0, column, text)
    await press(t, "#d-add")
    for column, text in enumerate(("2", *ARRAYS.values())):
        await edit_cell(t, panel, 1, column, text)
    await send_changes(t, panel)
    await press(t, "#send")
    await t.until(lambda: tab.edits.empty and not tab.loading, 20, "arreglos enviados")
    await off(ctx.v.reopen)
    as_text = ", ".join(f"{name}::text" for name in ARRAYS)
    rows = await off(ctx.v.rows, f"SELECT {as_text} FROM {SCHEMA}.arr ORDER BY id")
    card.ok("null_array_cell_written", bool(rows) and list(rows[0]) == list(ARRAYS.values()))
    card.ok("new_row_arrays_written", rows[1:] == [tuple(ARRAYS.values())])


@pytest.mark.parametrize("engine", ["postgresql"])
@pytest.mark.timeout(180)
def test_tui_flows_server_text(engine, ctx, record):
    record_card(record, f"tui_flows_server_text_{engine}", run(scenario_server_text(ctx)))

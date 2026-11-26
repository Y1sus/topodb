# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de la Fase 7.3 con la tui real (Pilot): árbol de esquema, panel de datos, menú de tabla y divisores.
# ruff: noqa: E501, S608, S105, S106
from __future__ import annotations

import asyncio
import csv
import json
import os
import re
import stat
import time
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import keyring.core
import pytest
from keyring import set_keyring

pytest.importorskip("tdb_tui")
from table_eval_helpers import (  # noqa: E402
    AUTO,
    BIG,
    BIG_N,
    BULK,
    BULK_N,
    COMP,
    HOSTILE_COL,
    HOSTILE_COMP,
    HOSTILE_N,
    HOSTILE_ROWS,
    N_ROWS,
    PARENT,
    ROWS,
    SCRATCH,
    SQL_ENGINES,
    VIEW,
    bulk_statements,
    full_seed_statements,
    full_teardown_statements,
    hostile_values,
    lit,
    q,
    row_values,
    truth,
)
from tdb_config import save_policies  # noqa: E402
from tdb_contracts import Action, Policy, Risk, Statement  # noqa: E402
from tdb_evals_plugin import REAL_HOME  # noqa: E402
from tdb_secrets import SecretStore  # noqa: E402
from tdb_tui.layout import (  # noqa: E402
    CENTER_MIN,
    DATA_MIN,
    EDITOR_MIN,
    LAYOUT_FILE,
    LEFT_MIN,
    RESULTS_MIN,
    SIDEBAR_DEFAULT,
    SIDEBAR_MIN,
)
from tdb_tui.schema_tree import ConnectionTree  # noqa: E402
from tdb_tui.session_state import SESSION_FILE  # noqa: E402
from tui_exit_helpers import (  # noqa: E402
    SIZE,
    TOXI_NAME,
    MemoryKeyring,
    TripwireKeyring,
    Verifier,
    conn_id,
    tui,
    write_config,
)
from tui_exit_helpers import Card as BaseCard  # noqa: E402

pytestmark = pytest.mark.eval

DB = "tdb_eval"
PG_SCHEMA = "t73_sch"
PG_SCHEMA2 = "t73_sch2"
PG_HOSTILE_SCHEMA = 't73_ s"q`x'
PG_OTHER_DB = "t73_otherdb"
WIDE = 260
BUSY_WORDS = ("ocupada", "SessionBusy")
IGNORED_ERRORS = ("bloqueada por la política", "Ejecución con errores")
LOAD_TIMEOUT = 40
LATENCY_MS = 60


class Card(BaseCard):
    """Card que, con TDB_EVAL_TRACE=1, imprime cada comprobación con su hora (depuración)."""

    t0 = time.monotonic()

    def ok(self, name: str, cond: Any) -> None:
        super().ok(name, cond)
        self._trace(name, int(bool(cond)))

    def num(self, name: str, value: float, op: str, limit: float) -> None:
        super().num(name, value, op, limit)
        self._trace(name, value)

    @staticmethod
    def _trace(name: str, value: Any) -> None:
        if os.environ.get("TDB_EVAL_TRACE"):
            print(f"[trace {time.monotonic() - Card.t0:7.1f}s] {name} = {value}", flush=True)


def run(coro):
    return asyncio.run(coro)


async def off(fn, *args):
    return await asyncio.to_thread(fn, *args)


TABLE_POLICIES = {
    "local": Policy("local"),
    "develop": Policy("develop"),
    "production": Policy(
        "production",
        rules=(
            (Risk.DELETE_WITHOUT_WHERE, Action.BLOCK),
            (Risk.TRUNCATE, Action.BLOCK),
            (Risk.DROP, Action.BLOCK),
            (Risk.DDL, Action.CONFIRM_TYPING_NAME),
            (Risk.WRITE, Action.CONFIRM),
            (Risk.SELECT_WITHOUT_WHERE_OR_LIMIT, Action.CONFIRM),
        ),
    ),
}


@pytest.fixture(scope="module", autouse=True)
def _keyring_tripwire():
    old = keyring.core._keyring_backend
    TripwireKeyring.calls = 0
    set_keyring(TripwireKeyring())
    yield
    keyring.core._keyring_backend = old


@pytest.fixture(autouse=True)
def _isolated_dirs(tmp_path, monkeypatch):
    """Historial y estado de la tui van a temporales: nunca ~/.local/share/tdb ni ~/.local/state/tdb."""
    monkeypatch.setenv("TDB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))


def ns(engine: str) -> str:
    """Contenedor de las tablas: la base en MySQL/MariaDB y el esquema propio en PostgreSQL."""
    return PG_SCHEMA if engine == "postgresql" else DB


def server_names(v: Verifier, engine: str, kind: str) -> list[str]:
    """Tablas (`BASE TABLE`) o vistas (`VIEW`) de la base `tdb_eval` con prefijo t73_, según el servidor."""
    rows = v.rows(
        "SELECT table_name FROM information_schema.tables "
        f"WHERE table_schema = {lit(engine, ns(engine))} AND table_type = {lit(engine, kind)} "
        "AND table_name LIKE 't73\\_%' ORDER BY table_name"
    )
    return sorted(str(r[0]) for r in rows)


def qname(engine: str, table: str) -> str:
    return f"{q(engine, ns(engine))}.{q(engine, table)}"


@pytest.fixture
def ctx(request, tmp_path, eval_env, sql, driver_factory, compose, caplog):
    engine = request.node.callspec.params["engine"]
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    write_config(cfg, eval_env, sql.database)
    save_policies(cfg / "policies.toml", TABLE_POLICIES)
    v = Verifier(driver_factory, engine)
    if engine == "postgresql":
        v.exec(f"DROP SCHEMA IF EXISTS {PG_SCHEMA} CASCADE")
        v.exec(f"CREATE SCHEMA {PG_SCHEMA}")
        v.exec(f"SET search_path TO {PG_SCHEMA}")
    for stmt in full_teardown_statements(engine):
        v.exec(stmt)
    for stmt in full_seed_statements(engine):
        v.exec(stmt)
    yield SimpleNamespace(
        engine=engine,
        cfg=cfg,
        eval_env=eval_env,
        sql=sql,
        tmp=tmp_path,
        caplog=caplog,
        v=v,
        state=tmp_path / "state",
        exports=tmp_path / "exports",
        driver_factory=driver_factory,
    )
    for stmt in full_teardown_statements(engine):
        v.exec(stmt)
    if engine == "postgresql":
        v.exec(f"DROP SCHEMA IF EXISTS {PG_SCHEMA} CASCADE")


def open_tui(ctx, **kw):
    kw.setdefault("state_dir", ctx.state)
    kw.setdefault("export_dir", ctx.exports)
    return tui(
        ctx.cfg, ctx.eval_env, ctx.sql.password, ctx.caplog, ctx.tmp, engine=ctx.engine, **kw
    )


# ------------------------------------------------------------------ ayudas de UI


SCALE = [1.0]


async def soft_until(t, cond, timeout: float) -> bool:
    """Espera sin lanzar: un sabotaje debe incumplir una métrica, no solo agotar un tiempo."""
    try:
        await t.until(cond, timeout * SCALE[0], "condición blanda")
    except AssertionError:
        return False
    return True


def walk(node):
    for child in node.children:
        yield child
        yield from walk(child)


def find_node(t, cid: str, kind: str | tuple[str, ...], name: str):
    kinds = (kind,) if isinstance(kind, str) else kind
    root = t.app.ctree.conn_node(cid)
    return next(
        (
            n
            for n in walk(root)
            if n.data is not None and n.data.kind in kinds and n.data.name == name
        ),
        None,
    )


def table_node(t, cid: str, name: str):
    return find_node(t, cid, ("table", "view"), name)


def group_of(node, group: str):
    return next((c for c in node.children if c.data is not None and c.data.group == group), None)


async def goto(t, node) -> None:
    """Cursor sobre `node` con el foco en el árbol (la app devuelve el foco al editor al conectar)."""
    tree = t.app.ctree

    def placed() -> bool:
        if not tree.has_focus:
            tree.focus()
            return False
        if tree.cursor_node is not node:
            tree.cursor_line = node.line
            return False
        return True

    await t.until(placed, 10, "cursor y foco sobre el nodo")


async def expand_key(t, node) -> None:
    await goto(t, node)
    await t.press("right")


async def tree_click(t, node, *, times: int = 1, button: int = 1) -> None:
    await goto(t, node)
    tree = t.app.ctree
    y = node.line - tree.scroll_offset.y
    assert 0 <= y < tree.size.height, f"nodo fuera de la vista (y={y})"
    await t.pilot.click(ConnectionTree, offset=(14, y), times=times, button=button)


async def expand_loaded(t, node, what: str):
    for _ in range(3):
        await expand_key(t, node)
        if await soft_until(t, lambda: node.data.loaded or node.data.loading, 8):
            break
    await t.until(lambda: node.data.loaded, LOAD_TIMEOUT, what)
    return node


async def open_database(t, cid: str, *, connect: bool = True, schema: str | None = None):
    """Conecta y expande la base `tdb_eval` con la tecla →; en PostgreSQL baja además al esquema
    (`schema`, por defecto el propio del eval). Devuelve el nodo que contiene los grupos."""
    if connect:
        await t.open_connection(cid)
    conn = t.app.ctree.conn_node(cid)
    await t.until(
        lambda: any(c.data and c.data.name == DB for c in conn.children), 30, "base tdb_eval"
    )
    node = await expand_loaded(t, find_node(t, cid, "db", DB), "base cargada")
    if t.app.sessions[cid].connection.engine.value == "postgresql":
        name = schema or PG_SCHEMA
        node = find_node(t, cid, "schema", name)
        assert node is not None, f"esquema {name} ausente del árbol"
        await expand_loaded(t, node, f"esquema {name} cargado")
    return node


def find_container(t, cid: str, engine: str):
    """Nodo (base o esquema) que contiene los grupos de tablas y vistas."""
    return find_node(t, cid, "schema" if engine == "postgresql" else "db", ns(engine))


def busy_notices(t) -> list[str]:
    return [n.message for n in t.app.notifications_log if any(w in n.message for w in BUSY_WORDS)]


def error_notices(t, allowed: tuple[str, ...] = ()) -> list[str]:
    return [
        n.message
        for n in t.app.notifications_log
        if n.severity == "error" and not any(a in n.message for a in allowed)
    ]


def label_columns(node) -> list[tuple[str, str]]:
    """(nombre, tipo) de cada columna del grupo `columns`, leídos del texto que ve el usuario."""
    out = []
    for leaf in node.children:
        plain = leaf.label.plain
        out.append((leaf.data.name, plain.split("  ", 1)[1] if "  " in plain else ""))
    return out


# ------------------------------------------------------------------ 1. árbol


async def check_table_branch(
    t, card: Card, ctx, cid: str, name: str, *, view: bool = False
) -> None:
    """Compara las ramas columns/keys/indexes de una tabla del árbol con el servidor."""
    node = table_node(t, cid, name)
    truth_ = truth(ctx.engine, ctx.v.rows, name)
    tag = f"{name}"
    loaded = await soft_until(t, lambda: node.data.loaded and not node.data.loading, LOAD_TIMEOUT)
    card.ok(f"branch_loaded {tag}", loaded)
    if not loaded:
        return
    cols = group_of(node, "columns")
    card.ok(f"columns_group_exists {tag}", cols is not None)
    if cols is None:
        return
    want_cols = [(n, ty) for n, _nl, ty in truth_.columns]
    card.ok(f"columns_exact {tag}", label_columns(cols) == want_cols)
    card.ok(f"columns_title_count {tag}", str(cols.label) == f"columns ({len(want_cols)})")
    keys = group_of(node, "keys")
    want_keys = ([("PRIMARY KEY", ", ".join(truth_.primary_key))] if truth_.primary_key else []) + [
        (n, f"{', '.join(c)} -> {rt}({', '.join(rc)})")
        for n, c, rt, rc, _d, _u in truth_.foreign_keys
    ]
    if want_keys:
        got_keys = [
            (leaf.data.name, leaf.label.plain.split("  ", 1)[1].strip())
            for leaf in (keys.children if keys else [])
        ]
        card.ok(f"keys_exact {tag}", keys is not None and got_keys == want_keys)
    else:
        card.ok(f"no_keys_group {tag}", keys is None)
    idx = group_of(node, "indexes")
    want_idx = sorted(
        [(n, c, True) for n, c in truth_.unique_indexes]
        + [(n, c, False) for n, c in truth_.plain_indexes]
    )
    if want_idx:
        got_idx = sorted(
            (
                leaf.data.name,
                tuple(leaf.label.plain.split("  ", 1)[1].replace(" unique", "").split(", ")),
                leaf.label.plain.endswith(" unique"),
            )
            for leaf in (idx.children if idx else [])
        )
        card.ok(f"indexes_exact {tag}", idx is not None and got_idx == want_idx)
    else:
        card.ok(f"no_indexes_group {tag}", idx is None)
    if view:
        card.ok(f"view_has_no_keys_or_indexes {tag}", keys is None and idx is None)


async def scenario_tree(ctx) -> Card:
    card = Card()
    engine, cid = ctx.engine, conn_id(ctx.engine, "local")
    async with open_tui(ctx) as t:
        db = await open_database(t, cid)
        tables = group_of(db, "tables")
        views = group_of(db, "views")
        want_tables = await off(server_names, ctx.v, engine, "BASE TABLE")
        want_views = await off(server_names, ctx.v, engine, "VIEW")
        card.ok("tables_group_exists", tables is not None)
        card.ok("views_group_exists", views is not None)
        got = sorted(c.data.name for c in tables.children if c.data.name.startswith("t73_"))
        card.ok("tables_exact_vs_server", got == want_tables)
        card.ok("tables_include_hostile_names", HOSTILE_ROWS in got and HOSTILE_COMP in got)
        card.ok(
            "tables_title_matches_children", str(tables.label) == f"tables ({len(tables.children)})"
        )
        card.ok(
            "views_exact_vs_server",
            views is not None
            and [c.data.name for c in views.children if c.data.name.startswith("t73_")]
            == want_views,
        )
        card.ok(
            "tables_have_no_views",
            VIEW not in [c.data.name for c in tables.children],
        )
        # Se expanden con la tecla → y se compara cada rama con information_schema / pg_catalog.
        for name, view in (
            (AUTO, False),
            (COMP, False),
            (HOSTILE_COMP, False),
            (PARENT, False),
            (VIEW, True),
        ):
            node = table_node(t, cid, name)
            since = t.mark()
            await expand_key(t, node)
            await check_table_branch(t, card, ctx, cid, name, view=view)
            card.ok(
                f"expand_notice {name}",
                any(
                    "columnas en" in m or "columns en" in m or " en " in m for m in t.notices(since)
                ),
            )
        card.num("busy_notices", len(busy_notices(t)), "==", 0)
        card.num("error_notices", len(error_notices(t)), "==", 0)
        card.merge_audit(t.audit(allowed_errors=IGNORED_ERRORS))
        await t.quit()
    return card


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(300)
def test_tui_table_tree_loads_real_schema(engine, ctx, record):
    card = run(scenario_tree(ctx))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check(f"tui_table_tree_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------- 1b. cargas serializadas con F5 en medio


async def scenario_rapid_loads(ctx) -> Card:
    """Con 60 ms de latencia (toxiproxy) las cargas se solapan si la cola no las serializa."""
    card = Card()
    engine, cid = ctx.engine, conn_id(ctx.engine, "toxi")
    names = [AUTO, COMP, HOSTILE_COMP, PARENT, ROWS, BIG, HOSTILE_ROWS]
    async with open_tui(ctx) as t:
        await open_database(t, cid)
        await t.set_script("SELECT 42 AS answer", typed=False)
        since = t.mark()
        spawned = t.app.loads.spawned
        for i, name in enumerate(names):
            node = table_node(t, cid, name)
            await expand_key(t, node)  # sin esperar la carga anterior
            if i in (2, 4):
                await t.press("f5")  # F5 con cargas en vuelo
        done = await soft_until(
            t,
            lambda: (
                all(table_node(t, cid, n).data.loaded for n in names)
                and t.app.loads.idle(cid)
                and t.app.run_state is None
                and any("Ejecución completada" in m for m in t.notices(since))
            ),
            60,
        )
        card.ok("all_branches_loaded_and_run_finished", done)
        card.num("loads_spawned", t.app.loads.spawned - spawned, ">=", len(names))
        card.num("busy_notices", len(busy_notices(t)), "==", 0)
        card.num("error_notices", len(error_notices(t)), "==", 0)
        card.ok(
            "f5_result_is_42",
            await soft_until(t, lambda: [tuple(r) for r in t.app.results.rows] == [(42,)], 15),
        )
        for name in names:
            await check_table_branch(t, card, ctx, cid, name)
        print(f"[rapid {engine}] reintentos de carga: {t.app.loads.retries}")
        card.merge_audit(t.audit(allowed_errors=IGNORED_ERRORS))
        await t.quit()
    return card


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(300)
def test_tui_table_rapid_loads_are_serialized(engine, ctx, record, toxi):
    toxi.add_latency(TOXI_NAME[engine], LATENCY_MS)
    card = run(scenario_rapid_loads(ctx))
    record.check(f"tui_table_rapid_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------ 2. panel de datos


def want_rows(
    ctx, table: str, where: str = "", order: str = "id", limit: int | None = None, offset: int = 0
):
    """Filas esperadas leídas del servidor con una conexión aparte."""
    text = f"SELECT * FROM {qname(ctx.engine, table)}"
    if where:
        text += f" WHERE {where}"
    if order:
        text += f" ORDER BY {order}"
    if limit is not None:
        text += f" LIMIT {limit} OFFSET {offset}"
    return [tuple(r) for r in ctx.v.rows(text)]


def grid_cells(panel) -> list[tuple[str, ...]]:
    grid = panel.grid
    return [tuple(str(c) for c in grid.get_row_at(i)) for i in range(grid.row_count)]


async def acted(t, tab, action, timeout: float = 30.0) -> bool:
    """Ejecuta `action` y espera a que la pestaña pida y termine una carga nueva."""
    gen = tab.generation
    await action()
    return await soft_until(
        t, lambda: tab.generation > gen and not tab.loading and t.app.run_state is None, timeout
    )


async def press(t, selector: str) -> None:
    """Clic real en un botón; Textual ignora el clic mientras el botón conserva `-active` (0.2 s)."""
    button = t.app.query_one(selector)
    await t.until(lambda: not button.has_class("-active"), 5, f"botón {selector} libre")
    await t.pilot.click(selector)


async def type_into(t, selector: str, text: str, *, clear: bool = True) -> None:
    await t.click(selector)
    box = t.app.query_one(selector)
    if clear:
        box.value = ""
    await t.type(text)


def is_disabled(t, selector: str) -> bool:
    return bool(t.app.query_one(selector).disabled)


async def click_tab(t, panel, index: int, *, close: bool = False) -> bool:
    """Clic en la pestaña de datos `index` (o en su ×) cuando la barra ya la pintó."""
    bar = panel.query_one("#data-tabs")

    def zone():
        return next((z for z in bar.zones if z[2] == index and z[3] is close), None)

    if not await soft_until(t, zone, 10):
        return False
    start, end, _, _ = zone()
    await t.pilot.click("#data-tabs", offset=((start + end) // 2, 0))
    return True


async def scenario_open_data(ctx) -> Card:
    card = Card()
    engine, cid = ctx.engine, conn_id(ctx.engine, "local")
    async with open_tui(ctx) as t:
        await open_database(t, cid)
        panel = t.app.data_panel
        card.ok("panel_hidden_before_open", not panel.display)

        # doble clic real sobre la tabla: UNA pestaña, filas exactas
        node = table_node(t, cid, ROWS)
        await tree_click(t, node, times=2)
        opened = await soft_until(
            t, lambda: panel.current is not None and panel.current.loaded, LOAD_TIMEOUT
        )
        card.ok("double_click_opens_tab", opened)
        tab = panel.current
        card.num("tabs_after_double_click", len(panel.tabs), "==", 1)
        card.ok(
            "panel_is_visible_right_of_editor", panel.display and panel.region.x > t.editor.region.x
        )
        card.ok("tab_key", tab is not None and tab.key == (cid, ns(engine), ROWS))
        card.ok(
            "tab_title",
            tab is not None and tab.title == f"{ns(engine)}.{ROWS} [{t.app.connection(cid).name}]",
        )
        want = await off(want_rows, ctx, ROWS)
        card.num("rows_count", len(tab.rows), "==", N_ROWS)
        card.ok("rows_exact_vs_server", sorted(tuple(r) for r in tab.rows) == want)
        card.ok("columns_exact", [c.name for c in tab.columns] == ["id", "grp", "label"])
        card.ok(
            "grid_shows_every_row",
            sorted(grid_cells(panel)) == sorted(tuple(str(x) for x in r) for r in want),
        )
        card.ok(
            "status_line",
            panel.query_one("#d-status").render().plain.startswith(f"filas 1-{N_ROWS}"),
        )
        card.ok("tab_knows_primary_key", tab.primary_key == ("id",))

        # abrir de nuevo (doble clic y Enter) reutiliza la pestaña
        since = t.mark()
        await tree_click(t, node, times=2)
        card.ok(
            "reopen_says_already_open",
            await soft_until(t, lambda: any("ya está abierta" in m for m in t.notices(since)), 15),
        )
        await goto(t, node)
        await t.press("enter")
        await t.sleep(0.3)
        card.num("tabs_after_reopen", len(panel.tabs), "==", 1)

        # Enter sobre otra tabla (nombre hostil) abre la segunda pestaña
        hostile = table_node(t, cid, HOSTILE_ROWS)
        await goto(t, hostile)
        await t.press("enter")
        card.ok(
            "enter_opens_second_tab",
            await soft_until(
                t,
                lambda: len(panel.tabs) == 2 and panel.current.loaded and not panel.current.loading,
                LOAD_TIMEOUT,
            ),
        )
        tab2 = panel.current
        card.ok(
            "hostile_rows_exact",
            sorted(tuple(r) for r in tab2.rows) == sorted(hostile_values())
            and [c.name for c in tab2.columns] == ["id", HOSTILE_COL],
        )
        card.num("hostile_page_rows", len(grid_cells(panel)), "==", HOSTILE_N)

        # dos títulos largos no caben juntos: ctrl+alt+← trae la pestaña que quedó fuera de vista
        panel.grid.focus()
        await t.press("alt+ctrl+left")
        card.ok("ctrl_pageup_switches_data_tab", await soft_until(t, lambda: panel.active == 0, 10))
        # con la terminal ancha caben las dos: clic real en cada una
        await t.pilot.resize_terminal(WIDE, SIZE[1])
        for index in (1, 0):
            card.ok(
                f"tab_bar_click_switches_to_{index}",
                await click_tab(t, panel, index)
                and await soft_until(t, lambda i=index: panel.active == i, 10),
            )
        await t.pilot.resize_terminal(*SIZE)
        await soft_until(t, lambda: t.app.size.width == SIZE[0], 10)

        # WHERE y ORDER BY escritos por el usuario (con la palabra clave opcional)
        tab = panel.current
        await type_into(t, "#d-where", "WHERE grp = 2")
        await type_into(t, "#d-order", "id DESC")
        ok = await acted(t, tab, lambda: t.press("enter"))
        card.ok("filters_applied", ok and tab.where == "grp = 2" and tab.order_by == "id DESC")
        want = await off(want_rows, ctx, ROWS, "grp = 2", "id DESC")
        card.ok(
            "filtered_rows_exact_and_ordered",
            [tuple(r) for r in tab.rows] == want and len(want) == 5,
        )
        card.ok(
            "filtered_sql_has_clauses", "WHERE grp = 2" in tab.sql and "ORDER BY id DESC" in tab.sql
        )
        card.ok(
            "filtered_status", panel.query_one("#d-status").render().plain.startswith("filas 1-5")
        )

        # recargar con el botón: el cambio hecho en el servidor aparece
        await off(ctx.v.exec, f"UPDATE {qname(engine, ROWS)} SET label = 'cambiada' WHERE id = 7")
        ok = await acted(t, tab, lambda: press(t, "#d-reload"))
        want = await off(want_rows, ctx, ROWS, "grp = 2", "id DESC")
        card.ok(
            "reload_button_rereads_server",
            ok
            and [tuple(r) for r in tab.rows] == want
            and any(r[2] == "cambiada" for r in tab.rows),
        )

        # un filtro inválido avisa y no rompe nada; uno hostil no ejecuta nada
        since = t.mark()
        await type_into(t, "#d-where", "columna_inexistente = 1")
        await acted(t, tab, lambda: t.press("enter"))
        card.ok(
            "bad_filter_notifies_error",
            await soft_until(
                t,
                lambda: any(
                    "No se pudieron cargar los datos" in m for m in t.notices(since, "error")
                ),
                20,
            ),
        )
        card.ok(
            "bad_filter_shows_error_status", "error" in panel.query_one("#d-status").render().plain
        )
        since = t.mark()
        await type_into(t, "#d-where", f"1=1; DROP TABLE {ROWS}")
        await acted(t, tab, lambda: t.press("enter"))
        card.ok(
            "hostile_filter_notifies_error",
            await soft_until(t, lambda: len(t.notices(since, "error")) >= 1, 20),
        )
        count = (await off(ctx.v.rows, f"SELECT COUNT(*) FROM {qname(engine, ROWS)}"))[0][0]
        card.num("table_intact_after_hostile_filter", count, "==", N_ROWS)
        await type_into(t, "#d-where", "")
        await type_into(t, "#d-order", "")
        ok = await acted(t, tab, lambda: t.press("enter"))
        card.ok("clearing_filters_recovers", ok and len(tab.rows) == N_ROWS and tab.error == "")

        # paginación sobre 450 filas con clic real en cada botón
        await goto(t, table_node(t, cid, BIG))
        await t.press("enter")
        await t.until(
            lambda: (
                panel.current.table == BIG and panel.current.loaded and not panel.current.loading
            ),
            LOAD_TIMEOUT,
            "pestaña de t73_big",
        )
        big = panel.current
        await type_into(t, "#d-order", "id")
        await acted(t, big, lambda: t.press("enter"))
        ids = lambda: [r[0] for r in big.rows]  # noqa: E731
        status = lambda: panel.query_one("#d-status").render().plain  # noqa: E731
        card.ok("page1_ids_1_to_200", ids() == list(range(1, 201)) and big.page == 0)
        card.ok(
            "page1_status", status().startswith("filas 1-200 (hay más) | pág 1 | 200 por página")
        )
        card.ok("prev_disabled_on_first_page", is_disabled(t, "#d-prev"))
        ok = await acted(t, big, lambda: press(t, "#d-next"))
        card.ok(
            "next_button_page2",
            ok
            and big.page == 1
            and ids() == list(range(201, 401))
            and status().startswith("filas 201-400"),
        )
        ok = await acted(t, big, lambda: press(t, "#d-next"))
        card.ok(
            "next_button_last_page",
            ok
            and big.page == 2
            and ids() == list(range(401, BIG_N + 1))
            and status().startswith("filas 401-450 |"),
        )
        card.ok("next_disabled_on_last_page", is_disabled(t, "#d-next") and not big.has_next)
        await press(t, "#d-next")
        await t.sleep(0.3)
        card.ok(
            "clicking_disabled_next_does_nothing",
            big.page == 2 and ids() == list(range(401, BIG_N + 1)),
        )
        ok = await acted(t, big, lambda: press(t, "#d-prev"))
        card.ok(
            "prev_button_back_to_page2", ok and big.page == 1 and ids() == list(range(201, 401))
        )
        await off(ctx.v.exec, f"UPDATE {qname(engine, BIG)} SET s = 'cambiada' WHERE id = 250")
        ok = await acted(t, big, lambda: press(t, "#d-reload"))
        card.ok(
            "reload_keeps_page_and_rereads",
            ok and big.page == 1 and dict((r[0], r[2]) for r in big.rows)[250] == "cambiada",
        )
        # tamaño de página: 200 -> 500 (una sola página) -> 1000 -> 100
        ok = await acted(t, big, lambda: press(t, "#d-size"))
        card.ok(
            "size_500_resets_to_page1_and_shows_all",
            ok
            and big.page_size == 500
            and big.page == 0
            and len(big.rows) == BIG_N
            and not big.has_next,
        )
        await acted(t, big, lambda: press(t, "#d-size"))
        ok = await acted(t, big, lambda: press(t, "#d-size"))
        card.ok(
            "size_100_five_pages",
            ok and big.page_size == 100 and len(big.rows) == 100 and big.has_next,
        )
        ok = await acted(t, big, lambda: press(t, "#d-next"))
        card.ok(
            "size_100_page2_offset_100",
            ok and ids() == list(range(101, 201)) and status().startswith("filas 101-200"),
        )
        want_p2 = await off(want_rows, ctx, BIG, "", "id", 100, 100)
        card.ok("page2_rows_equal_server_window", [tuple(r) for r in big.rows] == want_p2)

        # copiar celda y fila con los botones reales (x=8: pasada la columna del número de fila)
        await t.pilot.click("#d-table", offset=(8, 3))
        await t.sleep(0.2)
        row_idx = panel.grid.cursor_row
        await press(t, "#d-copy-cell")
        card.ok(
            "copy_cell_button",
            t.app._clipboard == str(big.rows[row_idx][min(panel.grid.cursor_column, 2)]),
        )
        await press(t, "#d-copy-row")
        card.ok("copy_row_button", t.app._clipboard == "\t".join(str(v) for v in big.rows[row_idx]))

        # exportar desde el panel: el modal lleva el SELECT completo con los filtros
        await type_into(t, "#d-where", "n = 3")
        await type_into(t, "#d-order", "id DESC")
        await acted(t, big, lambda: t.press("enter"))
        await press(t, "#d-export")
        await t.until(lambda: t.screen_name() == "ExportAllModal", 15, "modal de exportar")
        shown = " ".join(str(t.app.screen.query_one("#ea-sql").render()).split())
        card.ok(
            "export_modal_carries_filters",
            "WHERE n = 3" in shown and "ORDER BY id DESC" in shown and "LIMIT" not in shown,
        )
        await t.click("#ea-ndjson")
        path = Path(t.app.screen.query_one("#ea-path").value)
        card.ok(
            "export_path_follows_format", path.suffix == ".ndjson" and path.parent == ctx.exports
        )
        since = t.mark()
        await t.click("#ea-ok")
        await t.until(lambda: path.exists() and t.app.export_state is None, 60, "archivo exportado")
        lines = [json.loads(line) for line in path.read_text().splitlines()]
        want = await off(want_rows, ctx, BIG, "n = 3", "id DESC")
        card.ok(
            "exported_rows_exact_and_ordered",
            [(d["id"], d["n"], d["s"]) for d in lines] == want and len(want) > 50,
        )
        card.ok("exported_file_mode_0600", stat.S_IMODE(path.stat().st_mode) == 0o600)
        card.ok("export_finished_notice", any("xport" in m for m in t.notices(since)))

        # cerrar pestañas: × de la barra, luego ctrl+w con el foco en el panel
        before = len(panel.tabs)
        card.ok(
            "close_zone_click_closes_tab",
            await click_tab(t, panel, panel.active, close=True)
            and await soft_until(t, lambda: len(panel.tabs) == before - 1, 10),
        )
        panel.grid.focus()
        await t.press("ctrl+w")
        await soft_until(t, lambda: len(panel.tabs) == 1, 10)
        panel.grid.focus()
        await t.press("ctrl+w")
        card.ok(
            "last_tab_closed_hides_panel",
            await soft_until(t, lambda: not panel.tabs and not panel.display, 10),
        )
        card.num("busy_notices", len(busy_notices(t)), "==", 0)
        card.merge_audit(
            t.audit(
                allowed_errors=(
                    *IGNORED_ERRORS,
                    "No se pudieron cargar los datos",
                    "No se pudo",
                    "Error al cargar",
                )
            )
        )
        await t.quit()
    return card


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(400)
def test_tui_table_open_data_filters_pages_export(engine, ctx, record):
    card = run(scenario_open_data(ctx))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check(f"tui_table_data_{engine}", card.metrics, card.thresholds)


# --------------------------------------------------------- 3. menú contextual de tabla


async def open_menu(t, node) -> Any:
    await tree_click(t, node, button=3)
    await t.until(lambda: t.screen_name() == "ContextMenu", 10, "menú contextual")
    return t.app.screen


def menu_keys(menu) -> list[str]:
    return [i.key for i in menu.items if not i.separator]


async def menu_choose(t, key: str) -> None:
    """Elige un ítem con clics reales (el submenú se abre con un clic en su padre)."""
    menu = t.app.screen
    parent_row = row = None
    panel = menu.root
    for i, item in enumerate(menu.items):
        if item.key == key:
            row = i
            break
        for j, child in enumerate(item.children or ()):
            if child.key == key:
                parent_row, row = i, j
    assert row is not None, f"ítem {key} ausente de {menu_keys(menu)}"
    if parent_row is not None:
        await t.pilot.click(offset=(menu.root.region.x + 3, menu.root.row_of(parent_row)))
        await t.until(lambda: menu.sub is not None, 5, "submenú")
        panel = menu.sub
    await t.pilot.click(offset=(panel.region.x + 3, panel.row_of(row)))
    await t.until(lambda: t.screen_name() != "ContextMenu", 10, "cierre del menú")


async def close_modal(t, name: str, button: str = "#close") -> None:
    await t.until(lambda: t.screen_name() == name, 15, f"modal {name}")
    await t.pilot.click(button)
    await t.until(lambda: t.screen_name() == "Screen", 10, f"cierre de {name}")


async def answer_guard(t, *, confirm: bool = True, timeout: float = 20) -> str:
    """Contesta la confirmación del guard (clic real); devuelve cuál pantalla apareció."""
    await t.until(
        lambda: t.screen_name() in ("ConfirmRunModal", "BlockedModal"), timeout, "guardia"
    )
    name = t.screen_name()
    if name == "BlockedModal":
        if confirm:
            await t.pilot.click("#close")
            await t.until(lambda: t.screen_name() == "Screen", 10, "cierre del bloqueo")
        return name
    typed = t.app.screen.query("#typed")
    if confirm and typed:
        want = str(t.app.screen.query_one("#prompt").render()).split("Escribe exactamente: ", 1)[1]
        await t.click("#typed")
        await t.type(want)
    await t.pilot.click("#confirm" if confirm else "#cancel")
    await t.until(lambda: t.screen_name() == "Screen", 10, "cierre de la confirmación")
    return name


async def count_via_menu(t, ctx, cid: str, table: str) -> tuple[bool, int | None]:
    since = t.mark()
    await open_menu(t, table_node(t, cid, table))
    await menu_choose(t, "count_rows")
    prefix = f"{ns(ctx.engine)}.{table}: "
    found = await soft_until(
        t, lambda: any(m.startswith(prefix) and m.endswith(" filas") for m in t.notices(since)), 30
    )
    if not found:
        return False, None
    msg = next(m for m in t.notices(since) if m.startswith(prefix))
    return True, int(msg[len(prefix) :].split(" ")[0])


async def scenario_menu(ctx) -> Card:
    card = Card()
    engine, cid = ctx.engine, conn_id(ctx.engine, "local")
    async with open_tui(ctx) as t:
        await open_database(t, cid)
        panel = t.app.data_panel

        node = table_node(t, cid, ROWS)
        menu = await open_menu(t, node)
        keys = menu_keys(menu)
        for key in (
            "open_data",
            "select100",
            "count_rows",
            "view_ddl",
            "copy_as",
            "export_data",
            "refresh",
            "properties",
            "truncate",
            "drop",
        ):
            card.ok(f"menu_has_{key}", key in keys)
        card.ok(
            "menu_items_enabled",
            all(
                i.enabled
                for i in menu.items
                if i.key in ("count_rows", "view_ddl", "properties", "truncate", "drop")
            ),
        )
        await t.press("escape")
        await t.until(lambda: t.screen_name() == "Screen", 5, "menú cerrado con Esc")

        # Contar filas: el número exacto del servidor, también en tablas hostiles y vistas
        for table, want in (
            (ROWS, N_ROWS),
            (BIG, BIG_N),
            (HOSTILE_ROWS, HOSTILE_N),
            (VIEW, 2),
            (COMP, 0),
        ):
            real = (await off(ctx.v.rows, f"SELECT COUNT(*) FROM {qname(engine, table)}"))[0][0]
            ok, got = await count_via_menu(t, ctx, cid, table)
            card.ok(f"count_notice_exact {table}", ok and got == real == want)
        card.ok(
            "count_does_not_touch_result_panel",
            t.app.results.rows == [] and t.app.run_state is None,
        )

        # Ver DDL: modal de solo lectura con el DDL real del servidor
        for table in (ROWS, AUTO, HOSTILE_COMP):
            await open_menu(t, table_node(t, cid, table))
            await menu_choose(t, "view_ddl")
            await t.until(lambda: t.screen_name() == "DdlModal", 20, "modal DDL")
            area = t.app.screen.query_one("#ddl-text")
            shown = area.text
            if engine == "postgresql":
                want = await off(t.app.sessions[cid].table_ddl, table, ns(engine))
                tr = truth(engine, ctx.v.rows, table)
                card.ok(
                    f"ddl_pg_has_every_column {table}",
                    all(f"{q(engine, n)} " in shown for n, _nl, _ty in tr.columns),
                )
                card.ok(
                    f"ddl_pg_has_primary_key {table}",
                    "PRIMARY KEY (" + ", ".join(q(engine, c) for c in tr.primary_key) + ")"
                    in shown,
                )
                card.ok(
                    f"ddl_pg_qualified_with_schema {table}",
                    f"CREATE TABLE {q(engine, ns(engine))}.{q(engine, table)} (" in shown,
                )
            else:
                want = (await off(ctx.v.rows, f"SHOW CREATE TABLE {qname(engine, table)}"))[0][1]
            card.ok(f"ddl_modal_equals_server {table}", shown == want)
            card.ok(f"ddl_modal_read_only_sql {table}", area.read_only and area.language == "sql")
            await t.pilot.click("#copy")
            card.ok(
                f"ddl_copy_button {table}",
                await soft_until(t, lambda shown=shown: t.app._clipboard == shown, 10),
            )
            await close_modal(t, "DdlModal")
        await open_menu(t, table_node(t, cid, VIEW))
        await menu_choose(t, "view_ddl")
        await t.until(lambda: t.screen_name() == "DdlModal", 20, "modal DDL de la vista")
        card.ok(
            "view_ddl_is_create_view",
            "VIEW" in t.app.screen.query_one("#ddl-text").text.upper()
            and VIEW in t.app.screen.query_one("#ddl-text").text,
        )
        await close_modal(t, "DdlModal")

        # Propiedades: columnas, tipos, clave primaria, índices y claves foráneas del servidor
        await open_menu(t, table_node(t, cid, AUTO))
        await menu_choose(t, "properties")
        await t.until(lambda: t.screen_name() == "PropertiesModal", 20, "modal de propiedades")
        text = t.app.screen.query_one("#props").render().plain
        tr = truth(engine, ctx.v.rows, AUTO)
        card.ok(
            "properties_lists_every_column_with_type",
            all(
                re.search(rf"{re.escape(n)}\s+{re.escape(ty)}(?=\s|$)", text, re.M)
                for n, _nl, ty in tr.columns
            ),
        )
        card.ok("properties_primary_key", f"Clave primaria: {', '.join(tr.primary_key)}" in text)
        card.ok(
            "properties_every_index",
            all(n in text for n, _c in (*tr.unique_indexes, *tr.plain_indexes)),
        )
        card.ok("properties_unique_marked", text.count("único") == len(tr.unique_indexes))
        card.ok(
            "properties_foreign_key",
            all(
                f"{n}  ({', '.join(c)}) -> {rt}({', '.join(rc)})" in text
                for n, c, rt, rc, _d, _u in tr.foreign_keys
            ),
        )
        card.ok("properties_fk_rules", "ON DELETE CASCADE" in text and "ON UPDATE SET NULL" in text)
        card.ok("properties_nullability", text.count(" no ") >= 1 and text.count(" sí ") >= 1)
        await close_modal(t, "PropertiesModal")

        # Copiar: SELECT (ejecutable en el servidor), nombre calificado y nombre
        await open_menu(t, table_node(t, cid, ROWS))
        await menu_choose(t, "copy_select")
        want_select = f"SELECT *\nFROM {qname(engine, ROWS)}\nLIMIT 100"
        card.ok(
            "copy_select_text", await soft_until(t, lambda: t.app._clipboard == want_select, 10)
        )
        rows = await off(ctx.v.rows, t.app._clipboard)
        card.num("copied_select_runs_and_returns_rows", len(rows), "==", N_ROWS)
        await open_menu(t, table_node(t, cid, ROWS))
        await menu_choose(t, "copy_qname")
        card.ok(
            "copy_qualified_name",
            await soft_until(t, lambda: t.app._clipboard == f"{ns(engine)}.{ROWS}", 10),
        )
        await open_menu(t, table_node(t, cid, HOSTILE_ROWS))
        await menu_choose(t, "copy_name")
        card.ok(
            "copy_name_hostile", await soft_until(t, lambda: t.app._clipboard == HOSTILE_ROWS, 10)
        )

        # SELECT * ... LIMIT 100 en una consola nueva y F5
        await open_menu(t, table_node(t, cid, ROWS))
        await menu_choose(t, "select100")
        want_text = f"SELECT * FROM {qname(engine, ROWS)} LIMIT 100;\n"
        card.ok(
            "select100_opens_console_with_text",
            await soft_until(t, lambda: t.editor is not None and t.editor.text == want_text, 15),
        )
        since = await t.run_key("f5")
        await t.result_loaded(since)
        card.num("select100_f5_rows", len(t.app.results.rows), "==", N_ROWS)

        # Exportar datos…: archivo con las filas exactas
        before = set(ctx.exports.glob("*")) if ctx.exports.exists() else set()
        await open_menu(t, table_node(t, cid, ROWS))
        await menu_choose(t, "export_data")
        await t.until(lambda: t.screen_name() == "ExportAllModal", 15, "modal de exportar")
        shown = " ".join(str(t.app.screen.query_one("#ea-sql").render()).split())
        card.ok(
            "export_modal_has_full_select_without_limit",
            qname(engine, ROWS) in shown and "LIMIT" not in shown,
        )
        path = Path(t.app.screen.query_one("#ea-path").value)
        await t.pilot.click("#ea-ok")
        await t.until(lambda: path.exists() and t.app.export_state is None, 60, "archivo exportado")
        with path.open(newline="") as fh:
            parsed = list(csv.reader(fh))
        card.ok("export_csv_header", parsed[0] == ["id", "grp", "label"])
        card.ok(
            "export_csv_rows_exact",
            sorted((int(r[0]), int(r[1]), r[2]) for r in parsed[1:]) == row_values(),
        )
        card.ok("export_created_exactly_one_file", len(set(ctx.exports.glob("*")) - before) == 1)

        # Peligroso: modal propio (foco en Cancelar), luego el guard; Cancelar no ejecuta nada
        s1, s2, s3 = SCRATCH
        where = ns(engine)
        keys = menu_keys(await open_menu(t, table_node(t, cid, VIEW)))
        card.ok("view_menu_has_drop_but_no_truncate", "drop" in keys and "truncate" not in keys)
        await t.press("escape")
        await t.until(lambda: t.screen_name() == "Screen", 5, "menú cerrado con Esc")
        await goto(t, table_node(t, cid, s1))
        await t.press("enter")
        await t.until(
            lambda: (
                panel.current is not None
                and panel.current.table == s1
                and panel.current.loaded
                and not panel.current.loading
            ),
            LOAD_TIMEOUT,
            "datos de scratch1",
        )
        card.num("scratch1_rows_before", len(panel.current.rows), "==", 3)

        async def danger_modal(table: str, key: str, verb: str, text: str) -> bool:
            await open_menu(t, table_node(t, cid, table))
            await menu_choose(t, key)
            await t.until(lambda: t.screen_name() == "ChoiceModal", 10, f"modal de {key}")
            modal = t.app.screen
            title = str(modal.query_one(".title").render())
            msg = str(modal.query_one("#msg").render())
            return (
                modal._danger is True
                and modal.focused is not None
                and modal.focused.id == "no"
                and str(modal.query_one("#no").label).startswith("Cancelar")
                and str(modal.query_one("#yes").label).startswith(verb)
                and modal.query_one("#yes").variant == "error"
                and f"{verb} {where}.{table}" in title
                and text in msg
                and "no se puede deshacer" in msg
            )

        card.ok(
            "truncate_modal_is_danger_with_focus_on_cancel",
            await danger_modal(s1, "truncate", "Vaciar", f"todas las filas de {where}.{s1}"),
        )
        since = t.mark()
        await t.press("enter")  # el foco está en Cancelar: Enter cancela
        await t.until(lambda: t.screen_name() == "Screen", 10, "modal cerrado con Enter")
        card.ok(
            "enter_on_cancel_does_not_truncate",
            await soft_until(t, lambda: any("cancelado" in m for m in t.notices(since)), 10)
            and (await off(ctx.v.rows, f"SELECT COUNT(*) FROM {qname(engine, s1)}"))[0][0] == 3
            and len(panel.current.rows) == 3,
        )
        await danger_modal(s1, "truncate", "Vaciar", s1)
        since = t.mark()
        await t.press("escape")
        await t.until(lambda: t.screen_name() == "Screen", 10, "modal cerrado con Esc")
        card.ok(
            "escape_does_not_truncate",
            await soft_until(t, lambda: any("cancelado" in m for m in t.notices(since)), 10)
            and (await off(ctx.v.rows, f"SELECT COUNT(*) FROM {qname(engine, s1)}"))[0][0] == 3,
        )
        card.ok("no_guard_after_cancel", t.screen_name() == "Screen")

        await danger_modal(s1, "truncate", "Vaciar", s1)
        since = t.mark()
        await t.pilot.click("#yes")
        card.ok("truncate_guard_asked", await answer_guard(t) == "ConfirmRunModal")
        card.ok(
            "truncate_notice",
            await soft_until(t, lambda: any(m.endswith("vaciada") for m in t.notices(since)), 30),
        )
        server_rows = (await off(ctx.v.rows, f"SELECT COUNT(*) FROM {qname(engine, s1)}"))[0][0]
        card.num("truncate_really_emptied_the_table", server_rows, "==", 0)
        card.ok(
            "truncate_refreshes_open_tab",
            await soft_until(t, lambda: panel.current.rows == [] and not panel.current.loading, 20),
        )
        card.ok("truncate_keeps_table_in_tree", table_node(t, cid, s1) is not None)

        # eliminar: cancelar conserva; confirmar quita la tabla, su pestaña y su nodo del árbol
        card.ok(
            "drop_modal_is_danger_with_focus_on_cancel",
            await danger_modal(s3, "drop", "Eliminar tabla", f"la tabla {where}.{s3} con todos"),
        )
        since = t.mark()
        await t.pilot.click("#no")
        card.ok(
            "cancelled_drop_notice",
            await soft_until(t, lambda: any("cancelado" in m for m in t.notices(since)), 10),
        )
        card.ok(
            "cancelled_drop_keeps_table", s3 in await off(server_names, ctx.v, engine, "BASE TABLE")
        )
        await goto(t, table_node(t, cid, s2))
        await t.press("enter")
        await t.until(
            lambda: panel.find((cid, where, s2)) is not None, LOAD_TIMEOUT, "pestaña de scratch2"
        )
        tabs_before = len(panel.tabs)
        since = t.mark()
        await danger_modal(s2, "drop", "Eliminar tabla", s2)
        await t.pilot.click("#yes")
        card.ok("drop_guard_asked", await answer_guard(t) == "ConfirmRunModal")
        card.ok(
            "drop_notice",
            await soft_until(t, lambda: any(m.endswith("eliminada") for m in t.notices(since)), 30),
        )
        card.ok(
            "drop_really_removed_the_table",
            s2 not in await off(server_names, ctx.v, engine, "BASE TABLE"),
        )
        card.ok(
            "drop_refreshes_tree",
            await soft_until(
                t, lambda: table_node(t, cid, s2) is None and table_node(t, cid, s3) is not None, 30
            ),
        )
        card.ok(
            "drop_closes_the_tab_of_the_table",
            await soft_until(
                t,
                lambda: panel.find((cid, where, s2)) is None and len(panel.tabs) < tabs_before,
                15,
            ),
        )

        def tables_title_current() -> bool:
            group = group_of(find_container(t, cid, engine), "tables")
            return (
                group is not None
                and str(group.label) == f"tables ({len(group.children)})"
                and s2 not in [c.data.name for c in group.children]
            )

        card.ok("drop_updates_tables_title", await soft_until(t, tables_title_current, 10))

        # eliminar una vista: la tabla base queda, el grupo `views` se actualiza
        views_group = group_of(find_container(t, cid, engine), "views")
        before = len(views_group.children)
        card.ok(
            "view_drop_modal_says_view",
            await danger_modal(VIEW, "drop", "Eliminar vista", f"la vista {where}.{VIEW}"),
        )
        since = t.mark()
        await t.pilot.click("#yes")
        card.ok("view_drop_guard_asked", await answer_guard(t) == "ConfirmRunModal")
        card.ok(
            "view_drop_notice",
            await soft_until(t, lambda: any(m.endswith("eliminada") for m in t.notices(since)), 30),
        )
        card.ok(
            "view_really_removed",
            VIEW not in await off(server_names, ctx.v, engine, "VIEW")
            and PARENT in await off(server_names, ctx.v, engine, "BASE TABLE"),
        )
        card.ok(
            "view_drop_updates_tree",
            await soft_until(
                t,
                lambda: table_node(t, cid, VIEW) is None and table_node(t, cid, PARENT) is not None,
                30,
            ),
        )
        views_group = group_of(find_container(t, cid, engine), "views")
        card.ok(
            "view_drop_updates_views_title",
            views_group is None
            or (
                before - 1 == len(views_group.children)
                and str(views_group.label) == f"views ({len(views_group.children)})"
            ),
        )
        card.num("busy_notices", len(busy_notices(t)), "==", 0)
        card.merge_audit(t.audit(allowed_errors=IGNORED_ERRORS))
        await t.quit()
    return card


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(400)
def test_tui_table_context_menu_actions(engine, ctx, record):
    card = run(scenario_menu(ctx))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check(f"tui_table_menu_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 4. divisores


# ------------------------------------------------ 3b. exportar sin tope (120 000 filas)


async def export_through_menu(t, cid: str, table: str, fmt_button: str | None, timeout: float):
    """Exportar datos… desde el menú de tabla; devuelve (ruta, aviso final, SQL mostrado)."""
    since = t.mark()
    await open_menu(t, table_node(t, cid, table))
    await menu_choose(t, "export_data")
    await t.until(lambda: t.screen_name() == "ExportAllModal", 15, "modal de exportar")
    if fmt_button:
        await t.click(fmt_button)
    shown = " ".join(str(t.app.screen.query_one("#ea-sql").render()).split())
    path = Path(t.app.screen.query_one("#ea-path").value)
    await t.pilot.click("#ea-ok")
    await t.until(lambda: path.exists() and t.app.export_state is None, timeout, "exportación")
    done = await soft_until(
        t, lambda: any(m.startswith(f"Exportado {BULK_N} filas") for m in t.notices(since)), 20
    )
    return path, done, shown


async def scenario_export_bulk(ctx) -> Card:
    """La exportación no lleva tope: 120 000 filas completas, conteo exacto, en CSV y NDJSON."""
    card = Card()
    engine, cid = ctx.engine, conn_id(ctx.engine, "local")
    await off(lambda: [ctx.v.exec(stmt) for stmt in bulk_statements(engine)])
    card.num(
        "server_has_the_bulk_rows",
        (await off(ctx.v.rows, f"SELECT COUNT(*) FROM {qname(engine, BULK)}"))[0][0],
        "==",
        BULK_N,
    )
    try:
        async with open_tui(ctx) as t:
            await open_database(t, cid)
            path, done, shown = await export_through_menu(t, cid, BULK, None, 240)
            card.ok("export_modal_has_select_without_limit", BULK in shown and "LIMIT" not in shown)
            card.ok("export_final_notice_says_120000_rows", done)
            ids: list[int] = []
            bad_tags = 0
            with path.open(newline="") as fh:
                reader = csv.reader(fh)
                header = next(reader)
                for row in reader:
                    ids.append(int(row[0]))
                    bad_tags += row[1] != f"r{row[0]}"
            card.ok("export_csv_header", header == ["id", "tag"])
            card.num("export_csv_rows_exact_count", len(ids), "==", BULK_N)
            card.ok(
                "export_csv_ids_are_exactly_1_to_n",
                len(set(ids)) == BULK_N and min(ids) == 1 and max(ids) == BULK_N,
            )
            card.num("export_csv_row_values_correct", bad_tags, "==", 0)
            path, done, _ = await export_through_menu(t, cid, BULK, "#ea-ndjson", 240)
            ndjson_ids = [json.loads(line)["id"] for line in path.read_text().splitlines()]
            card.ok("export_ndjson_final_notice", done)
            card.num("export_ndjson_rows_exact_count", len(ndjson_ids), "==", BULK_N)
            card.ok("export_ndjson_ids_exact", sorted(ndjson_ids) == list(range(1, BULK_N + 1)))
            card.num("export_state_is_cleared", int(t.app.export_state is not None), "==", 0)
            card.num("busy_notices", len(busy_notices(t)), "==", 0)
            card.merge_audit(t.audit(allowed_errors=IGNORED_ERRORS))
            await t.quit()
    finally:
        await off(ctx.v.exec, f"DROP TABLE IF EXISTS {q(engine, BULK)}")
    return card


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(500)
def test_tui_table_export_has_no_row_limit(engine, ctx, record):
    card = run(scenario_export_bulk(ctx))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check(f"tui_table_export_bulk_{engine}", card.metrics, card.thresholds)


async def drag(t, selector: str, to: tuple[int, int]) -> None:
    """Arrastre real: botón abajo sobre el divisor, dos movimientos y botón arriba en `to`."""
    start = t.app.query_one(selector).region
    mid = ((start.x + to[0]) // 2, (start.y + to[1]) // 2)
    await t.pilot.mouse_down(selector)
    await t.pilot.hover(offset=mid)
    await t.pilot.hover(offset=to)
    await t.pilot.mouse_up(offset=to)
    await t.pilot.pause()
    await t.pilot.pause()


def pane_sizes(t) -> dict[str, int]:
    app = t.app
    # árbol, datos y resultados llevan borde permanente: el reparto fija el tamaño exterior
    return {
        "sidebar": app.query_one("#sidebar").outer_size.width,
        "data": app.query_one("#data-panel").outer_size.width
        if app.query_one("#data-panel").display
        else 0,
        "results": app.query_one("#results").outer_size.height,
        "left_w": app.query_one("#left").size.width,
        "main_w": app.query_one("#main").size.width,
        "work_w": app.query_one("#work").size.width,
        "left_h": app.query_one("#left").size.height,
    }


def layout_path(ctx) -> Path:
    return ctx.state / LAYOUT_FILE


async def open_rows_tab(t, cid: str) -> None:
    await tree_click(t, table_node(t, cid, ROWS), times=2)
    await t.until(
        lambda: t.app.data_panel.current is not None and t.app.data_panel.current.loaded,
        LOAD_TIMEOUT,
        "datos",
    )
    await t.until(lambda: t.app.query_one("#data-panel").size.width > 0, 10, "panel visible")
    await t.pilot.pause()


async def scenario_splitters(ctx) -> Card:
    card = Card()
    cid = conn_id(ctx.engine, "local")
    real_layout = REAL_HOME / ".local" / "state" / "tdb" / LAYOUT_FILE
    real_before = real_layout.exists()
    async with open_tui(ctx) as t:
        card.ok("state_dir_is_the_temporary_one", t.app.state_dir == ctx.state)
        await open_database(t, cid)
        await open_rows_tab(t, cid)
        s0 = pane_sizes(t)
        card.num("sidebar_default_width", s0["sidebar"], "==", SIDEBAR_DEFAULT)
        card.ok("layout_file_absent_before_any_drag", not layout_path(ctx).exists())

        # barra lateral: +10 columnas exactas, mínimo y máximo
        x = t.app.query_one("#split-side").region.x
        await drag(t, "#split-side", (x + 10, 20))
        s = pane_sizes(t)
        card.num("sidebar_grew_by_10", s["sidebar"], "==", s0["sidebar"] + 10)
        card.ok("layout_file_written_on_release", layout_path(ctx).exists())
        card.ok(
            "layout_file_mode_0600",
            layout_path(ctx).exists() and stat.S_IMODE(layout_path(ctx).stat().st_mode) == 0o600,
        )
        card.num(
            "saved_sidebar_equals_widget",
            tomllib.loads(layout_path(ctx).read_text()).get("sidebar", -1),
            "==",
            s["sidebar"],
        )
        await drag(t, "#split-side", (0, 20))
        card.num("sidebar_stops_at_minimum", pane_sizes(t)["sidebar"], "==", SIDEBAR_MIN)
        await drag(t, "#split-side", (t.app.size.width - 1, 20))
        s = pane_sizes(t)
        card.num("sidebar_leaves_center_minimum", s["main_w"] - 1 - s["sidebar"], ">=", CENTER_MIN)
        await drag(t, "#split-side", (40, 20))
        card.num("sidebar_back_to_40", pane_sizes(t)["sidebar"], "==", 40)
        # teclado con el divisor enfocado por el propio arrastre
        await t.press("shift+right")
        await t.pilot.pause()
        card.num("sidebar_shift_right_adds_8", pane_sizes(t)["sidebar"], "==", 48)
        await t.press("left")
        await t.pilot.pause()
        card.num("sidebar_left_removes_1", pane_sizes(t)["sidebar"], "==", 47)
        await drag(t, "#split-side", (40, 20))

        # panel de datos: ancho exacto, mínimos de ambos lados
        w0 = pane_sizes(t)["data"]
        x = t.app.query_one("#split-data").region.x
        await drag(t, "#split-data", (x - 15, 10))
        card.num("data_panel_grew_by_15", pane_sizes(t)["data"], "==", w0 + 15)
        await drag(t, "#split-data", (0, 10))
        s = pane_sizes(t)
        card.num("left_column_stops_at_minimum", s["left_w"], "==", LEFT_MIN)
        await drag(t, "#split-data", (t.app.size.width - 1, 10))
        card.num("data_panel_stops_at_minimum", pane_sizes(t)["data"], "==", DATA_MIN)
        await drag(t, "#split-data", (t.app.query_one("#work").region.right - 1 - 60, 10))
        card.num("data_panel_back_to_60", pane_sizes(t)["data"], "==", 60)

        # resultados: alto exacto, mínimos del editor y de los resultados
        h0 = pane_sizes(t)["results"]
        y = t.app.query_one("#split-results").region.y
        await drag(t, "#split-results", (30, y - 5))
        card.num("results_grew_by_5", pane_sizes(t)["results"], "==", h0 + 5)
        await drag(t, "#split-results", (30, 0))
        s = pane_sizes(t)
        card.num("editor_area_stops_at_minimum", s["left_h"] - 1 - s["results"], "==", EDITOR_MIN)
        await drag(t, "#split-results", (30, t.app.size.height - 1))
        card.num("results_stop_at_minimum", pane_sizes(t)["results"], "==", RESULTS_MIN)
        y = t.app.query_one("#left").region.bottom - 13
        await drag(t, "#split-results", (30, y))
        card.num("results_back_to_12", pane_sizes(t)["results"], "==", 12)

        final = pane_sizes(t)
        saved = tomllib.loads(layout_path(ctx).read_text())
        card.num("saved_sidebar", saved.get("sidebar", -1), "==", final["sidebar"])
        card.num("saved_data", saved.get("data", -1), "==", final["data"])
        card.num("saved_results", saved.get("results", -1), "==", final["results"])
        card.num("saved_schema_version", saved.get("schema_version", -1), "==", 1)
        # el estado guarda el diseño y, desde «recordar la sesión», session.toml; nada temporal
        names = {p.name for p in ctx.state.iterdir()}
        card.ok("no_temp_files_left", LAYOUT_FILE in names and names <= {LAYOUT_FILE, SESSION_FILE})
        card.merge_audit(t.audit(allowed_errors=IGNORED_ERRORS))
        await t.quit()

    # una segunda app lee layout.toml y restaura los mismos tamaños
    async with open_tui(ctx) as t:
        await t.until(
            lambda: pane_sizes(t)["sidebar"] == final["sidebar"], 10, "barra lateral restaurada"
        )
        card.num(
            "restored_sidebar_before_connecting", pane_sizes(t)["sidebar"], "==", final["sidebar"]
        )
        await open_database(t, cid)
        await open_rows_tab(t, cid)
        s = pane_sizes(t)
        card.num("restored_sidebar", s["sidebar"], "==", final["sidebar"])
        card.num("restored_data_panel", s["data"], "==", final["data"])
        card.num("restored_results", s["results"], "==", final["results"])
        # Home restaura el divisor enfocado y lo guarda
        await t.pilot.mouse_down("#split-side")
        await t.pilot.mouse_up("#split-side")
        await t.press("home")
        await t.pilot.pause()
        card.num("home_restores_sidebar_default", pane_sizes(t)["sidebar"], "==", SIDEBAR_DEFAULT)
        card.num(
            "home_saved_default",
            tomllib.loads(layout_path(ctx).read_text()).get("sidebar", -1),
            "==",
            SIDEBAR_DEFAULT,
        )
        card.num("home_kept_other_dividers", pane_sizes(t)["data"], "==", final["data"])
        card.merge_audit(t.audit(allowed_errors=IGNORED_ERRORS))
        await t.quit()

    # un layout.toml corrupto se ignora con aviso y no se sobrescribe
    junk = 'sidebar = "ancho"\n'
    layout_path(ctx).write_text(junk)
    async with open_tui(ctx) as t:
        await t.until(
            lambda: any("layout.toml" in n.message for n in t.app.notifications_log),
            15,
            "aviso de layout corrupto",
        )
        card.ok(
            "corrupt_layout_warns",
            any(
                n.severity == "warning" and "layout.toml" in n.message
                for n in t.app.notifications_log
            ),
        )
        card.num(
            "corrupt_layout_uses_factory_sidebar", pane_sizes(t)["sidebar"], "==", SIDEBAR_DEFAULT
        )
        card.ok(
            "corrupt_layout_untouched_until_user_moves_something",
            layout_path(ctx).read_text() == junk,
        )
        await t.quit()
    card.ok("real_home_layout_not_created", real_before or not real_layout.exists())
    return card


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(400)
def test_tui_table_splitters_drag_limits_persist(engine, ctx, record):
    card = run(scenario_splitters(ctx))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check(f"tui_table_splitters_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------- 5. producción: guardia y contraseña por la UI


def history_texts(t, outcome=None) -> list:
    store = t.app.history_store
    return [e for e in store.search(limit=200) if outcome is None or e.outcome == outcome]


async def scenario_production(ctx) -> Card:
    from tdb_contracts import HistoryOutcome

    card = Card()
    engine = ctx.engine
    cid = conn_id(engine, "production")
    s1, s2, _s3 = SCRATCH
    store = SecretStore(MemoryKeyring())
    async with open_tui(ctx, envs=("production",), prompt=True, store=store) as t:
        await t.open_connection(cid, prompt_password=ctx.sql.password)
        card.num("one_password_prompt", len(t.prompts), "==", 1)
        card.ok(
            "password_not_remembered_unchecked", store.get(t.app.connection(cid).secret_ref) is None
        )
        card.ok(
            "session_environment_is_production",
            t.app.sessions[cid].environment.name == "production",
        )
        await open_database(t, cid, connect=False)
        panel = t.app.data_panel

        # abrir datos lleva LIMIT: el guardia lo deja pasar sin confirmación
        await tree_click(t, table_node(t, cid, ROWS), times=2)
        loaded = await soft_until(
            t, lambda: panel.current is not None and panel.current.loaded, LOAD_TIMEOUT
        )
        card.ok(
            "open_data_in_production_reads_without_confirmation",
            loaded and t.screen_name() == "Screen",
        )
        want = await off(want_rows, ctx, ROWS)
        card.ok(
            "production_rows_exact", loaded and sorted(tuple(r) for r in panel.current.rows) == want
        )
        card.ok(
            "open_data_recorded_as_completed_select",
            any(
                "LIMIT" in e.text and e.outcome is HistoryOutcome.COMPLETED
                for e in history_texts(t)
            ),
        )

        # Contar filas: SELECT sin WHERE ni LIMIT => confirmación; nada se lee antes de contestar
        done_before = len(history_texts(t, HistoryOutcome.COMPLETED))
        since = t.mark()
        await open_menu(t, table_node(t, cid, ROWS))
        await menu_choose(t, "count_rows")
        await t.until(lambda: t.screen_name() == "ConfirmRunModal", 20, "confirmación de contar")
        card.ok(
            "count_asks_confirmation",
            "COUNT" in str(t.app.screen.query_one("#list").render()).upper(),
        )
        await t.sleep(0.5)
        card.ok(
            "count_waits_for_the_answer",
            not any(m.startswith(f"{ns(engine)}.{ROWS}:") for m in t.notices(since)),
        )
        card.num(
            "nothing_executed_while_confirmation_is_open",
            len(history_texts(t, HistoryOutcome.COMPLETED)),
            "==",
            done_before,
        )
        await t.pilot.click("#cancel")
        await t.until(lambda: t.screen_name() == "Screen", 10, "cierre")
        card.ok(
            "declined_count_notifies",
            await soft_until(t, lambda: any("Conteo cancelada" in m for m in t.notices(since)), 15),
        )
        card.ok(
            "declined_count_is_in_history",
            await soft_until(t, lambda: len(history_texts(t, HistoryOutcome.DECLINED)) == 1, 15),
        )
        card.ok(
            "declined_count_did_not_read",
            not any(m.startswith(f"{ns(engine)}.{ROWS}:") for m in t.notices(since)),
        )
        since = t.mark()
        await open_menu(t, table_node(t, cid, ROWS))
        await menu_choose(t, "count_rows")
        card.ok("confirmed_count_asked_again", await answer_guard(t) == "ConfirmRunModal")
        card.ok(
            "confirmed_count_exact",
            await soft_until(
                t, lambda: f"{ns(engine)}.{ROWS}: {N_ROWS} filas" in t.notices(since), 30
            ),
        )
        card.ok(
            "confirmed_count_in_history",
            any(
                e.confirmed and "COUNT" in e.text.upper() and e.outcome is HistoryOutcome.COMPLETED
                for e in history_texts(t)
            ),
        )

        # Exportar datos: sin LIMIT => confirmación; declinar no deja archivo
        await open_menu(t, table_node(t, cid, ROWS))
        await menu_choose(t, "export_data")
        await t.until(lambda: t.screen_name() == "ExportAllModal", 15, "modal de exportar")
        path = Path(t.app.screen.query_one("#ea-path").value)
        await t.pilot.click("#ea-ok")
        card.ok(
            "export_asks_confirmation", await answer_guard(t, confirm=False) == "ConfirmRunModal"
        )
        await t.sleep(0.5)
        card.ok("declined_export_leaves_no_file", not path.exists())
        await open_menu(t, table_node(t, cid, ROWS))
        await menu_choose(t, "export_data")
        await t.until(lambda: t.screen_name() == "ExportAllModal", 15, "modal de exportar")
        path = Path(t.app.screen.query_one("#ea-path").value)
        await t.pilot.click("#ea-ok")
        card.ok("export_asks_again_and_is_confirmed", await answer_guard(t) == "ConfirmRunModal")
        card.ok(
            "confirmed_export_writes_file",
            await soft_until(t, lambda: path.exists() and t.app.export_state is None, 60),
        )
        with path.open(newline="") as fh:
            parsed = list(csv.reader(fh))
        card.ok(
            "confirmed_export_rows_exact",
            sorted((int(r[0]), int(r[1]), r[2]) for r in parsed[1:]) == row_values(),
        )

        # Vaciar y eliminar: la política de producción los bloquea y la tabla queda intacta
        for key, table in (("truncate", s1), ("drop", s2)):
            since = t.mark()
            await open_menu(t, table_node(t, cid, table))
            await menu_choose(t, key)
            await t.until(lambda: t.screen_name() == "ChoiceModal", 10, f"confirmación de {key}")
            await t.pilot.click("#yes")
            card.ok(f"{key}_blocked_by_policy", await answer_guard(t) == "BlockedModal")
            card.ok(
                f"{key}_blocked_notice",
                await soft_until(
                    t,
                    lambda since=since: any(
                        "bloqueada por la política" in m for m in t.notices(since)
                    ),
                    10,
                ),
            )
            count = (await off(ctx.v.rows, f"SELECT COUNT(*) FROM {qname(engine, table)}"))[0][0]
            card.num(f"{key}_left_table_intact", count, "==", 3)
            card.ok(f"{key}_table_still_in_tree", table_node(t, cid, table) is not None)
        # una vista tampoco se elimina en producción
        since = t.mark()
        await open_menu(t, table_node(t, cid, VIEW))
        await menu_choose(t, "drop")
        await t.until(
            lambda: t.screen_name() == "ChoiceModal", 10, "confirmación de eliminar vista"
        )
        await t.pilot.click("#yes")
        card.ok("view_drop_blocked_by_policy", await answer_guard(t) == "BlockedModal")
        card.ok(
            "view_drop_blocked_notice",
            await soft_until(
                t, lambda: any("bloqueada por la política" in m for m in t.notices(since)), 10
            ),
        )
        card.ok(
            "view_left_intact",
            VIEW in await off(server_names, ctx.v, engine, "VIEW")
            and table_node(t, cid, VIEW) is not None,
        )
        # cancelar en el modal propio ni siquiera llega al guard
        n_blocked = len(history_texts(t, HistoryOutcome.BLOCKED))
        await open_menu(t, table_node(t, cid, s1))
        await menu_choose(t, "truncate")
        await t.until(lambda: t.screen_name() == "ChoiceModal", 10, "confirmación de vaciar")
        await t.pilot.click("#no")
        await t.until(lambda: t.screen_name() == "Screen", 10, "modal cerrado")
        await t.sleep(0.5)
        card.num(
            "cancelled_danger_never_reaches_guard",
            len(history_texts(t, HistoryOutcome.BLOCKED)),
            "==",
            n_blocked,
        )
        card.ok("blocked_attempts_in_history", len(history_texts(t, HistoryOutcome.BLOCKED)) >= 3)
        card.num("busy_notices", len(busy_notices(t)), "==", 0)
        card.merge_audit(
            t.audit(
                allowed_errors=(*IGNORED_ERRORS, "No se pudo contar", "No se pudo ejecutar sobre")
            )
        )
        await t.quit()
    return card


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(400)
def test_tui_table_production_guard_over_ssh(engine, ctx, record):
    card = run(scenario_production(ctx))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check(f"tui_table_production_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 5b. MongoDB

M_COLL = "t73_c"
M_HOSTILE = 't73_ sp"q`x ñ日'
M_N = 450


@pytest.fixture
def mctx(tmp_path, eval_env, sql, mongo_client, mongo_port, caplog):
    import uuid

    from tdb_config import Config, save
    from tdb_contracts import Connection, Environment

    name = f"t73_tui_{uuid.uuid4().hex[:8]}"
    db = mongo_client[name]
    for start in range(0, M_N, 150):
        db[M_COLL].insert_many(
            [
                {"_id": i, "g": i % 3, "s": f"x{i:03d}", "o": {"k": i}}
                for i in range(start, start + 150)
            ]
        )
    db[M_COLL].create_index([("s", 1)], unique=True, name="s_u")
    db[M_HOSTILE].insert_many([{"_id": i, "v": i} for i in range(7)])
    db.create_collection("t73_view", viewOn=M_COLL, pipeline=[{"$match": {"g": 1}}])
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    conn = Connection.from_dict(
        {
            "id": "mongodb-local",
            "name": "mongodb local",
            "engine": "mongodb",
            "host": eval_env.host,
            "port": mongo_port,
            "user": "tdb_test",
            "database": name,
            "environment": "local",
            "secret_ref": "tdb/tui-mongodb-local",
        }
    )
    save(cfg / "connections.toml", Config((Environment("local", "#00aa00", "local"),), (conn,)))
    save_policies(cfg / "policies.toml", {"local": Policy("local")})
    yield SimpleNamespace(
        engine="mongodb",
        cfg=cfg,
        eval_env=eval_env,
        sql=sql,
        tmp=tmp_path,
        caplog=caplog,
        state=tmp_path / "state",
        exports=tmp_path / "exports",
        db=db,
        dbname=name,
    )
    mongo_client.drop_database(name)


async def scenario_mongo_tui(ctx) -> Card:
    card = Card()
    cid, name, db = "mongodb-local", ctx.dbname, ctx.db
    async with open_tui(ctx) as t:
        await t.open_connection(cid)
        conn = t.app.ctree.conn_node(cid)
        await t.until(
            lambda: any(c.data and c.data.name == name for c in conn.children), 30, "base"
        )
        dbn = find_node(t, cid, "db", name)
        await expand_key(t, dbn)
        await t.until(lambda: dbn.data.loaded, LOAD_TIMEOUT, "base cargada")
        want = sorted(
            c["name"]
            for c in db.list_collections()
            if c["type"] == "collection" and not c["name"].startswith("system.")
        )
        shown = [n for c in dbn.children for n in ([c] if c.data.kind == "table" else c.children)]
        got = sorted(n.data.name for n in shown if n.data.kind == "table")
        card.ok("tree_lists_exact_collections", got == want)
        node = table_node(t, cid, M_COLL)
        await expand_key(t, node)
        card.ok("branch_loaded", await soft_until(t, lambda: node.data.loaded, LOAD_TIMEOUT))
        fields = sorted(c.data.name for c in group_of(node, "columns").children)
        card.ok("tree_fields_exact", fields == sorted({k for d in db[M_COLL].find() for k in d}))
        idx = group_of(node, "indexes")
        card.ok(
            "tree_indexes_exact", idx is not None and [c.data.name for c in idx.children] == ["s_u"]
        )

        panel = t.app.data_panel
        await tree_click(t, node, times=2)
        card.ok(
            "double_click_opens_tab",
            await soft_until(
                t, lambda: panel.current is not None and panel.current.loaded, LOAD_TIMEOUT
            ),
        )
        tab = panel.current
        card.num("tabs", len(panel.tabs), "==", 1)
        card.num("first_page_rows", len(tab.rows), "==", 200)
        card.ok("has_next", tab.has_next)
        await type_into(t, "#d-order", "{_id: 1}")
        await acted(t, tab, lambda: t.press("enter"))
        ids = lambda: [r[tab_col(tab, "_id")] for r in tab.rows]  # noqa: E731
        card.ok("page1_ids_exact", ids() == list(range(0, 200)))
        ok = await acted(t, tab, lambda: press(t, "#d-next"))
        card.ok("page2_ids_exact", ok and ids() == list(range(200, 400)))
        ok = await acted(t, tab, lambda: press(t, "#d-next"))
        card.ok("last_page_ids_exact", ok and ids() == list(range(400, M_N)) and not tab.has_next)
        await type_into(t, "#d-where", "{g: 1}")
        await type_into(t, "#d-order", "{_id: -1}")
        ok = await acted(t, tab, lambda: t.press("enter"))
        want_ids = sorted((i for i in range(M_N) if i % 3 == 1), reverse=True)[:200]
        card.ok("filter_and_order_exact", ok and ids() == want_ids)
        await type_into(t, "#d-where", "{}).hint({_id: 1")
        since = t.mark()
        await acted(t, tab, lambda: t.press("enter"))
        card.ok(
            "hostile_filter_rejected",
            await soft_until(t, lambda: len(t.notices(since, "error")) >= 1, 20),
        )
        card.num("collection_intact", db[M_COLL].count_documents({}), "==", M_N)

        # menú: contar, DDL deshabilitado, propiedades, copiar find, exportar
        since = t.mark()
        menu = await open_menu(t, table_node(t, cid, M_COLL))
        card.ok(
            "view_ddl_disabled_for_mongo",
            not next(i for i in menu.items if i.key == "view_ddl").enabled,
        )
        await menu_choose(t, "count_rows")
        card.ok(
            "count_exact",
            await soft_until(t, lambda: f"{name}.{M_COLL}: {M_N} filas" in t.notices(since), 30),
        )
        await open_menu(t, table_node(t, cid, M_HOSTILE))
        since = t.mark()
        await menu_choose(t, "count_rows")
        card.ok(
            "count_hostile_exact",
            await soft_until(t, lambda: f"{name}.{M_HOSTILE}: 7 filas" in t.notices(since), 30),
        )
        await open_menu(t, table_node(t, cid, M_COLL))
        await menu_choose(t, "properties")
        await t.until(lambda: t.screen_name() == "PropertiesModal", 20, "propiedades")
        text = t.app.screen.query_one("#props").render().plain
        card.ok(
            "properties_lists_fields_and_index",
            all(f in text for f in ("_id", "g", "s", "o")) and "s_u" in text and "único" in text,
        )
        await close_modal(t, "PropertiesModal")
        await open_menu(t, table_node(t, cid, M_COLL))
        await menu_choose(t, "copy_select")
        want_find = t.app.sessions[cid].select_table_sql(M_COLL, name, limit=100)
        card.ok("copy_find_text", await soft_until(t, lambda: t.app._clipboard == want_find, 10))
        await open_menu(t, table_node(t, cid, M_COLL))
        await menu_choose(t, "export_data")
        await t.until(lambda: t.screen_name() == "ExportAllModal", 15, "exportar")
        await t.click("#ea-ndjson")
        path = Path(t.app.screen.query_one("#ea-path").value)
        await t.pilot.click("#ea-ok")
        await t.until(lambda: path.exists() and t.app.export_state is None, 60, "archivo")
        docs = [json.loads(line) for line in path.read_text().splitlines()]
        card.ok("export_ndjson_exact", sorted(d["_id"] for d in docs) == list(range(M_N)))
        card.num("busy_notices", len(busy_notices(t)), "==", 0)
        card.merge_audit(
            t.audit(allowed_errors=(*IGNORED_ERRORS, "Error al cargar", "No se pudieron"))
        )
        await t.quit()
    return card


async def scenario_mongo_export_bulk(ctx) -> Card:
    """Exportar una colección de 120 000 documentos: sin tope, NDJSON y JSON con cuenta exacta."""
    card = Card()
    cid, name, db = "mongodb-local", ctx.dbname, ctx.db
    for start in range(0, BULK_N, 10_000):
        await off(
            db[BULK].insert_many,
            [{"_id": i, "tag": f"r{i}"} for i in range(start + 1, start + 10_001)],
        )
    card.num("server_has_the_bulk_docs", db[BULK].count_documents({}), "==", BULK_N)
    async with open_tui(ctx) as t:
        await t.open_connection(cid)
        conn = t.app.ctree.conn_node(cid)
        await t.until(
            lambda: any(c.data and c.data.name == name for c in conn.children), 30, "base"
        )
        await expand_loaded(t, find_node(t, cid, "db", name), "base cargada")
        path, done, shown = await export_through_menu(t, cid, BULK, "#ea-ndjson", 300)
        card.ok("export_modal_without_limit", ".limit(" not in shown)
        card.ok("export_final_notice_says_120000_rows", done)
        ids = [json.loads(line)["_id"] for line in path.read_text().splitlines()]
        card.num("export_ndjson_rows_exact_count", len(ids), "==", BULK_N)
        card.ok("export_ndjson_ids_exact", sorted(ids) == list(range(1, BULK_N + 1)))
        path, done, _ = await export_through_menu(t, cid, BULK, "#ea-json", 300)
        docs = json.loads(path.read_text())
        card.ok("export_json_final_notice", done)
        card.num("export_json_rows_exact_count", len(docs), "==", BULK_N)
        card.ok(
            "export_json_ids_exact", sorted(d["_id"] for d in docs) == list(range(1, BULK_N + 1))
        )
        card.num("busy_notices", len(busy_notices(t)), "==", 0)
        card.merge_audit(
            t.audit(allowed_errors=(*IGNORED_ERRORS, "Error al cargar", "No se pudieron"))
        )
        await t.quit()
    return card


def tab_col(tab, name: str) -> int:
    return [c.name for c in tab.columns].index(name)


@pytest.mark.parametrize("engine", ["mongodb"])
@pytest.mark.timeout(400)
def test_tui_table_mongo_tree_data_menu(engine, mctx, record):
    store_ref = "tdb/tui-mongodb-local"
    assert store_ref
    card = run(scenario_mongo_tui(mctx))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check("tui_table_mongo", card.metrics, card.thresholds)


async def scenario_mongo_views_and_danger(ctx) -> Card:
    """Lo que debe poder hacer la tui con una base MongoDB: ver vistas y vaciar/eliminar."""
    card = Card()
    cid, name, db = "mongodb-local", ctx.dbname, ctx.db
    db["t73_dz"].insert_many([{"_id": i} for i in range(3)])
    async with open_tui(ctx) as t:
        await t.open_connection(cid)
        conn = t.app.ctree.conn_node(cid)
        await t.until(
            lambda: any(c.data and c.data.name == name for c in conn.children), 30, "base"
        )
        await expand_loaded(t, find_node(t, cid, "db", name), "base cargada")
        view = table_node(t, cid, "t73_view")
        card.ok("view_is_listed_in_the_tree", view is not None and view.data.kind == "view")
        menu = await open_menu(t, table_node(t, cid, "t73_dz"))
        enabled = {i.key: i.enabled for i in menu.items if i.key in ("truncate", "drop")}
        card.ok("truncate_and_drop_are_enabled", enabled == {"truncate": True, "drop": True})
        await t.press("escape")
        await t.until(lambda: t.screen_name() == "Screen", 5, "menú cerrado")
        if enabled != {"truncate": True, "drop": True}:
            await t.quit()
            return card
        for key in ("truncate", "drop"):
            since = t.mark()
            await open_menu(t, table_node(t, cid, "t73_dz"))
            await menu_choose(t, key)
            await t.until(lambda: t.screen_name() == "ChoiceModal", 10, f"modal de {key}")
            card.ok(
                f"{key}_modal_is_danger_with_focus_on_cancel",
                t.app.screen._danger and t.app.screen.focused.id == "no",
            )
            await t.pilot.click("#yes")
            await answer_guard(t)
            word = "vaciada" if key == "truncate" else "eliminada"
            card.ok(
                f"{key}_notice",
                await soft_until(
                    t, lambda w=word, since=since: any(m.endswith(w) for m in t.notices(since)), 30
                ),
            )
        card.ok("collection_really_dropped", "t73_dz" not in db.list_collection_names())
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ["mongodb"])
@pytest.mark.timeout(300)
def test_tui_table_mongo_views_visible_and_danger_actions(engine, mctx, record):
    """Vistas de MongoDB en el árbol y Vaciar/Eliminar con modal de peligro y guard."""
    card = run(scenario_mongo_views_and_danger(mctx))
    record.check("tui_table_mongo_views_danger", card.metrics, card.thresholds)


@pytest.mark.parametrize("engine", ["mongodb"])
@pytest.mark.timeout(500)
def test_tui_table_mongo_export_has_no_row_limit(engine, mctx, record):
    card = run(scenario_mongo_export_bulk(mctx))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check("tui_table_mongo_export_bulk", card.metrics, card.thresholds)


# ------------------------------- 6. PostgreSQL: conexión → bases → esquemas → tablas


@pytest.fixture
def pgctx(tmp_path, eval_env, sql, driver_factory, caplog):
    """Siembra en `public`, en un esquema propio, en uno hostil y en una segunda base."""
    engine = "postgresql"
    base = tmp_path / "pg"
    base.mkdir()
    cfg = base / "cfg"
    cfg.mkdir()
    write_config(cfg, eval_env, sql.database)
    save_policies(cfg / "policies.toml", TABLE_POLICIES)
    v = Verifier(driver_factory, engine)
    hostile = q(engine, PG_HOSTILE_SCHEMA)

    def teardown() -> None:
        for stmt in full_teardown_statements(engine):
            v.exec(stmt)
        for sch in (PG_SCHEMA2, hostile):
            v.exec(f"DROP SCHEMA IF EXISTS {sch} CASCADE")
        v.exec(f"DROP DATABASE IF EXISTS {PG_OTHER_DB} WITH (FORCE)")

    teardown()
    for stmt in full_seed_statements(engine):
        v.exec(stmt)
    for stmt in (
        f"CREATE SCHEMA {PG_SCHEMA2}",
        f"CREATE TABLE {PG_SCHEMA2}.t73_two (id integer PRIMARY KEY, v text NOT NULL)",
        f"INSERT INTO {PG_SCHEMA2}.t73_two VALUES (1, 'a'), (2, 'b'), (3, 'c')",
        f"CREATE VIEW {PG_SCHEMA2}.t73_two_v AS SELECT id FROM {PG_SCHEMA2}.t73_two",
        f"CREATE SCHEMA {hostile}",
        f"CREATE TABLE {hostile}.t73_h (id integer PRIMARY KEY)",
        f"INSERT INTO {hostile}.t73_h VALUES (1), (2)",
        f"CREATE DATABASE {PG_OTHER_DB}",
    ):
        v.exec(stmt)
    other = driver_factory(engine, database=PG_OTHER_DB).driver
    for stmt in (
        "CREATE TABLE t73_o (id integer PRIMARY KEY, w text NOT NULL)",
        "INSERT INTO t73_o VALUES (1, 'x'), (2, 'y')",
    ):
        other.execute(Statement(stmt)).close()
    yield SimpleNamespace(
        engine=engine,
        cfg=cfg,
        eval_env=eval_env,
        sql=sql,
        tmp=base,
        caplog=caplog,
        v=v,
        state=base / "state",
        exports=base / "exports",
        driver_factory=driver_factory,
        other=other,
    )
    other.close()
    teardown()


def schemas_truth(v: Verifier) -> list[str]:
    return sorted(
        str(r[0])
        for r in v.rows(
            "SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg\\_%' "
            "AND nspname <> 'information_schema' AND has_schema_privilege(nspname, 'USAGE')"
        )
    )


def db_nodes(t, cid: str) -> dict[str, Any]:
    return {
        c.data.name: c
        for c in t.app.ctree.conn_node(cid).children
        if c.data and c.data.kind == "db"
    }


def pg_names(v: Verifier, schema: str, kind: str, *, mine: bool = True) -> list[str]:
    rows = v.rows(
        "SELECT table_name FROM information_schema.tables "
        f"WHERE table_schema = {lit('postgresql', schema)} AND table_type = '{kind}' ORDER BY 1"
    )
    return sorted(str(r[0]) for r in rows if not mine or str(r[0]).startswith("t73_"))


async def scenario_pg_tree(ctx) -> Card:
    card = Card()
    cid, v = conn_id("postgresql", "local"), ctx.v
    async with open_tui(ctx) as t:
        await t.open_connection(cid)
        conn = t.app.ctree.conn_node(cid)
        await t.until(lambda: len(db_nodes(t, cid)) >= 2, 30, "bases en el árbol")

        # nivel 1: bases, con la activa marcada y solo ella expandible
        want_dbs = sorted(
            str(r[0])
            for r in v.rows(
                "SELECT datname FROM pg_database WHERE NOT datistemplate AND datallowconn"
            )
        )
        dbs = db_nodes(t, cid)
        card.ok("databases_exact_vs_server", sorted(dbs) == want_dbs)
        card.ok(
            "active_database_marked_filled_dot",
            dbs[DB].label.plain.startswith("● ")
            and all(n.label.plain.startswith("○ ") for k, n in dbs.items() if k != DB),
        )
        card.ok(
            "only_active_database_is_expandable",
            dbs[DB].allow_expand and not any(n.allow_expand for k, n in dbs.items() if k != DB),
        )
        card.ok("databases_are_not_groups", all(c.data.kind == "db" for c in conn.children))
        # → sobre una base inactiva no carga nada ni avisa de error
        since = t.mark()
        await expand_key(t, dbs[PG_OTHER_DB])
        await t.sleep(0.4)
        card.ok(
            "inactive_database_does_not_expand",
            not dbs[PG_OTHER_DB].children
            and not dbs[PG_OTHER_DB].data.loaded
            and not t.notices(since, "error"),
        )

        # nivel 2: esquemas de la base activa
        since = t.mark()
        db = await expand_loaded(t, dbs[DB], "esquemas cargados")
        want_schemas = await off(schemas_truth, v)
        got = [c.data.name for c in db.children]
        card.ok("schemas_exact_vs_server", sorted(got) == want_schemas)
        card.ok("schemas_equal_session_list", got == t.app.sessions[cid].list_schemas())
        card.ok(
            "schemas_hide_system",
            not any(n.startswith("pg_") or n == "information_schema" for n in got),
        )
        card.ok(
            "schemas_include_public_own_and_hostile",
            {"public", PG_SCHEMA2, PG_HOSTILE_SCHEMA} <= set(got),
        )
        card.ok("schema_nodes_are_schema_kind", all(c.data.kind == "schema" for c in db.children))
        card.ok(
            "schemas_notice_count",
            any(m == f"{len(got)} esquemas en {DB}" for m in t.notices(since)),
        )

        # nivel 3: grupos tables/views de `public` y de los demás esquemas
        pub = await expand_loaded(t, find_node(t, cid, "schema", "public"), "public cargado")
        tables, views = group_of(pub, "tables"), group_of(pub, "views")
        all_tables = await off(lambda: pg_names(v, "public", "BASE TABLE", mine=False))
        all_views = await off(lambda: pg_names(v, "public", "VIEW", mine=False))
        card.ok("public_tables_group", tables is not None)
        card.ok(
            "public_tables_exact_vs_server",
            tables is not None and sorted(c.data.name for c in tables.children) == all_tables,
        )
        card.ok(
            "public_tables_title_count",
            tables is not None and str(tables.label) == f"tables ({len(all_tables)})",
        )
        card.ok(
            "public_views_group_title_and_content",
            views is not None
            and str(views.label) == f"views ({len(all_views)})"
            and sorted(c.data.name for c in views.children) == all_views
            and VIEW in all_views,
        )
        card.ok(
            "public_tables_hold_no_views",
            tables is not None and VIEW not in [c.data.name for c in tables.children],
        )
        card.ok(
            "tables_of_public_know_their_schema",
            tables is not None and all(c.data.database == "public" for c in tables.children),
        )
        two = await expand_loaded(t, find_node(t, cid, "schema", PG_SCHEMA2), "esquema 2")
        card.ok(
            "schema2_groups_exact",
            [c.data.name for c in group_of(two, "tables").children] == ["t73_two"]
            and [c.data.name for c in group_of(two, "views").children] == ["t73_two_v"]
            and str(group_of(two, "views").label) == "views (1)",
        )
        hos = await expand_loaded(
            t, find_node(t, cid, "schema", PG_HOSTILE_SCHEMA), "esquema hostil"
        )
        card.ok(
            "hostile_schema_groups_exact",
            [c.data.name for c in group_of(hos, "tables").children] == ["t73_h"]
            and group_of(hos, "views") is None,
        )
        card.ok(
            "schemas_do_not_mix_tables",
            "t73_two" not in [c.data.name for c in tables.children],
        )

        # nivel 4: ramas de una tabla de otro esquema
        node = table_node(t, cid, "t73_two")
        await expand_key(t, node)
        card.ok("schema2_table_branch_loaded", await soft_until(t, lambda: node.data.loaded, 30))
        cols = group_of(node, "columns")
        card.ok(
            "schema2_table_columns_exact",
            cols is not None and label_columns(cols) == [("id", "integer"), ("v", "text")],
        )

        # datos de una tabla de otro esquema: pestaña con clave de esquema y filas exactas
        panel = t.app.data_panel
        await tree_click(t, node, times=2)
        card.ok(
            "schema2_open_data",
            await soft_until(
                t, lambda: panel.current is not None and panel.current.loaded, LOAD_TIMEOUT
            ),
        )
        tab = panel.current
        card.ok(
            "schema2_tab_key_and_title",
            tab.key == (cid, PG_SCHEMA2, "t73_two")
            and tab.title == f"{PG_SCHEMA2}.t73_two [{t.app.connection(cid).name}]",
        )
        card.ok(
            "schema2_rows_exact",
            sorted(tuple(r) for r in tab.rows) == [(1, "a"), (2, "b"), (3, "c")],
        )

        # menú de las bases: «Hacer activa» solo en las inactivas
        menu = await open_menu(t, dbs[DB])
        items = {i.key: i for i in menu.items if not i.separator}
        card.ok(
            "menu_active_db_cannot_be_made_active_again",
            not items["use_db"].enabled and items["open"].enabled,
        )
        await t.press("escape")
        await t.until(lambda: t.screen_name() == "Screen", 5, "menú cerrado")
        menu = await open_menu(t, dbs[PG_OTHER_DB])
        items = {i.key: i for i in menu.items if not i.separator}
        card.ok(
            "menu_inactive_db_only_offers_make_active",
            items["use_db"].enabled and not items["open"].enabled and not items["refresh"].enabled,
        )

        # «Hacer activa»: cambia de base, cierra pestañas y recarga el árbol
        since = t.mark()
        await menu_choose(t, "use_db")
        card.ok(
            "make_active_notice",
            await soft_until(t, lambda: f"Base activa: {PG_OTHER_DB}" in t.notices(since), 30),
        )
        card.ok(
            "make_active_moves_the_dot",
            await soft_until(
                t,
                lambda: (
                    t.app.ctree.active_db.get(cid) == PG_OTHER_DB
                    and PG_OTHER_DB in db_nodes(t, cid)
                    and db_nodes(t, cid)[PG_OTHER_DB].label.plain.startswith("● ")
                ),
                30,
            ),
        )
        dbs = db_nodes(t, cid)
        card.ok(
            "make_active_old_database_not_expandable",
            dbs[DB].label.plain.startswith("○ ")
            and not dbs[DB].allow_expand
            and dbs[PG_OTHER_DB].allow_expand,
        )
        card.ok("make_active_closes_data_tabs", not panel.tabs)
        card.ok(
            "make_active_session_database",
            t.app.sessions[cid].database == PG_OTHER_DB and PG_OTHER_DB in t.status(),
        )
        db2 = await expand_loaded(t, dbs[PG_OTHER_DB], "esquemas de la otra base")
        card.ok("other_db_schemas_exact", [c.data.name for c in db2.children] == ["public"])
        pub2 = await expand_loaded(t, find_node(t, cid, "schema", "public"), "public de la otra")
        card.ok(
            "other_db_tables_exact",
            [c.data.name for c in group_of(pub2, "tables").children] == ["t73_o"]
            and group_of(pub2, "views") is None,
        )
        node = table_node(t, cid, "t73_o")
        await tree_click(t, node, times=2)
        card.ok(
            "other_db_open_data",
            await soft_until(
                t, lambda: panel.current is not None and panel.current.loaded, LOAD_TIMEOUT
            ),
        )
        card.ok(
            "other_db_rows_exact",
            sorted(tuple(r) for r in panel.current.rows) == [(1, "x"), (2, "y")],
        )

        # volver a la primera: el árbol se rehace con sus esquemas y tablas
        menu = await open_menu(t, dbs[DB])
        since = t.mark()
        await menu_choose(t, "use_db")
        card.ok(
            "make_active_back_notice",
            await soft_until(t, lambda: f"Base activa: {DB}" in t.notices(since), 30),
        )
        card.ok(
            "make_active_back_moves_the_dot",
            await soft_until(
                t,
                lambda: (
                    t.app.ctree.active_db.get(cid) == DB
                    and db_nodes(t, cid).get(DB) is not None
                    and db_nodes(t, cid)[DB].label.plain.startswith("● ")
                ),
                30,
            ),
        )
        db = await expand_loaded(t, db_nodes(t, cid)[DB], "esquemas otra vez")
        card.ok("back_schemas_exact", sorted(c.data.name for c in db.children) == want_schemas)
        card.num("busy_notices", len(busy_notices(t)), "==", 0)
        card.num("error_notices", len(error_notices(t)), "==", 0)
        card.merge_audit(t.audit(allowed_errors=IGNORED_ERRORS))
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ["postgresql"])
@pytest.mark.timeout(400)
def test_tui_table_pg_tree_database_schema_tables(engine, pgctx, record):
    card = run(scenario_pg_tree(pgctx))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check("tui_table_pg_tree", card.metrics, card.thresholds)


# --------------------------------------------------------- meta-eval: sabotaje


@pytest.mark.parametrize("engine", ["postgresql"])
@pytest.mark.timeout(900)
def test_tui_table_detects_sabotage(engine, ctx, pgctx, record, monkeypatch, toxi):
    """Sabotajes en la propia tui y en la sesión; cada escenario debe incumplir al menos un umbral."""
    import tdb_session._session as session_mod
    import tdb_tui.data_model as data_model
    import tdb_tui.layout as layout_mod
    import tdb_tui.load_queue as load_queue
    import tdb_tui.table_actions as table_actions
    from tdb_tui.schema_tree import ConnectionTree as Tree

    detected: dict[str, int] = {}
    count = [0]

    def failing(factory) -> list[str]:
        count[0] += 1
        try:
            card = run(factory())
        except Exception as exc:  # noqa: BLE001
            return [f"{type(exc).__name__}: {exc}"]
        return card.failures()

    def fresh() -> SimpleNamespace:
        count[0] += 1
        base = ctx.tmp / f"sabotaje-{count[0]}"
        base.mkdir()
        for stmt in full_teardown_statements(engine):
            ctx.v.exec(stmt)
        for stmt in full_seed_statements(engine):
            ctx.v.exec(stmt)
        return SimpleNamespace(
            **{**vars(ctx), "state": base / "state", "exports": base / "exports"}
        )

    SCALE[0] = 0.1
    try:
        # 1) el árbol pierde la última columna de cada tabla
        orig_fill = Tree.fill_table

        def fill_dropping_last(self, node, schema, *, mongo):
            import dataclasses

            return orig_fill(
                self, node, dataclasses.replace(schema, columns=schema.columns[:-1]), mongo=mongo
            )

        with monkeypatch.context() as m:
            m.setattr(Tree, "fill_table", fill_dropping_last)
            detected["tree_drops_last_column"] = len(failing(lambda: scenario_tree(fresh())))

        # 2) la paginación ignora el desplazamiento
        with monkeypatch.context() as m:
            m.setattr(data_model, "page_window", lambda page, size: (size + 1, 0))
            detected["pagination_ignores_offset"] = len(
                failing(lambda: scenario_open_data(fresh()))
            )

        # 3) la última página siempre dice que no hay más
        orig_rows = data_model.TableTab.set_page_rows

        def never_more(self, columns, rows):
            orig_rows(self, columns, rows)
            self.has_next = False

        with monkeypatch.context() as m:
            m.setattr(data_model.TableTab, "set_page_rows", never_more)
            detected["next_page_never_available"] = len(
                failing(lambda: scenario_open_data(fresh()))
            )

        # 4) Contar filas no hace nada
        with monkeypatch.context() as m:
            m.setattr(table_actions.TableActions, "count_rows", lambda self, data: None)
            detected["count_rows_is_a_noop"] = len(failing(lambda: scenario_menu(fresh())))

        # 5) los divisores no guardan layout.toml
        with monkeypatch.context() as m:
            m.setattr(layout_mod, "save_layout", lambda path, state: None)
            detected["layout_is_not_persisted"] = len(failing(lambda: scenario_splitters(fresh())))

        # 6) los divisores no respetan mínimos
        with monkeypatch.context() as m:
            m.setattr(layout_mod, "fit", lambda want, total, lo_first, lo_second: max(1, want))
            detected["splitters_ignore_minimums"] = len(
                failing(lambda: scenario_splitters(fresh()))
            )

        # 7) las cargas no se serializan y SessionBusy ya no se reintenta
        orig_init = load_queue.LoadQueue.__init__

        def parallel_init(self, spawn, later, **kw):
            orig_init(self, spawn, later, **{**kw, "max_retries": 0})

        def unguarded_pump(self, conn_id):
            lane = self._lane(conn_id)
            while lane.queue:
                job = lane.queue.popleft()
                gen = lane.generation
                self.spawned += 1

                def ok(value, job=job, gen=gen, lane=lane):
                    if gen == lane.generation:
                        lane.pending.discard(job.key)
                        job.ok(value)
                        self._settle(lane)

                def err(exc, job=job, gen=gen, lane=lane):
                    if gen == lane.generation:
                        lane.pending.discard(job.key)
                        job.err(exc)
                        self._settle(lane)

                self._spawn(job.fn, ok, err)

        with monkeypatch.context() as m:
            m.setattr(load_queue.LoadQueue, "__init__", parallel_init)
            m.setattr(load_queue.LoadQueue, "_pump", unguarded_pump)
            toxi.add_latency(TOXI_NAME[engine], LATENCY_MS)
            detected["loads_not_serialized"] = len(failing(lambda: scenario_rapid_loads(fresh())))
            toxi.reset()

        # 8) el guardia evalúa con una política abierta: contar y exportar ya no piden confirmar
        real_eval = session_mod.evaluate_script

        def open_policy(statements, env, policy):
            return real_eval(statements, env, Policy(name="open"))

        with monkeypatch.context() as m:
            m.setattr(session_mod, "evaluate_script", open_policy)
            detected["guard_allows_everything"] = len(failing(lambda: scenario_production(fresh())))

        # 9) el árbol pierde el nivel de esquema (solo `public`)
        with monkeypatch.context() as m:
            m.setattr(
                table_actions.TableActions, "_fetch_schemas", staticmethod(lambda s, d: ["public"])
            )
            detected["tree_without_schema_level"] = len(failing(lambda: scenario_pg_tree(pgctx)))

        # 10) «Hacer activa» no hace nada
        with monkeypatch.context() as m:
            m.setattr(table_actions.TableActions, "use_database_of", lambda self, data: None)
            detected["make_active_is_a_noop"] = len(failing(lambda: scenario_pg_tree(pgctx)))

        # 11) Vaciar y Eliminar confirman pero no ejecutan
        with monkeypatch.context() as m:
            m.setattr(table_actions.TableActions, "_run_danger", lambda self, *a, **k: None)
            detected["danger_actions_are_noops"] = len(failing(lambda: scenario_menu(fresh())))

        # 12) la exportación vuelve a llevar tope
        import tdb_session._table as table_mod

        real_select = table_mod.select_table_sql

        def capped(engine_, table, database=None, **kw):
            if kw.get("limit", 200) is None:
                kw["limit"] = 100_000
            return real_select(engine_, table, database, **kw)

        with monkeypatch.context() as m:
            m.setattr(table_mod, "select_table_sql", capped)
            detected["export_is_capped"] = len(failing(lambda: scenario_export_bulk(fresh())))
    finally:
        SCALE[0] = 1.0

    record.check(
        "tui_table_sabotage",
        {
            **detected,
            "sabotages_run": len(detected),
            "sabotages_detected": sum(v >= 1 for v in detected.values()),
        },
        {name: (">=", 1) for name in detected}
        | {"sabotages_run": (">=", 12), "sabotages_detected": (">=", 12)},
    )

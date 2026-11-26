# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval corto por funcionalidad nueva de la tui (cuadrícula, conexiones, sesión, avisos, vim, árbol).
# ruff: noqa: E501, S608, S105, S106
from __future__ import annotations

import asyncio
import contextlib
import stat
import subprocess
import tomllib
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import keyring.core
import pytest
from keyring import set_keyring

pytest.importorskip("tdb_tui")
from exec_feedback_helpers import CANCEL, WARN  # noqa: E402
from table_eval_helpers import SQL_ENGINES  # noqa: E402
from tdb_config import save_policies  # noqa: E402
from tdb_contracts import Policy, SecretRef  # noqa: E402
from tdb_secrets import SecretStore  # noqa: E402
from tdb_tui.clipboard import Clipboard  # noqa: E402
from tdb_tui.context_bar import ContextBar  # noqa: E402
from tdb_tui.data_panel import DataPanel  # noqa: E402
from tdb_tui.edit_model import MSG_READ_ONLY  # noqa: E402
from tdb_tui.grid_edit import CellEditor  # noqa: E402
from tdb_tui.marks import MarkState  # noqa: E402
from tdb_tui.vim_footer import ModeBadge  # noqa: E402
from test_tui_table_eval import (  # noqa: E402
    grid_cells,
    menu_choose,
    open_database,
    soft_until,
    table_node,
    tree_click,
)
from textual.widgets import Button, Input, RadioButton, Select, Static  # noqa: E402
from tui_exit_helpers import (  # noqa: E402
    POLICIES,
    Card,
    MemoryKeyring,
    TripwireKeyring,
    Verifier,
    conn_id,
    tui,
    write_config,
)

pytestmark = pytest.mark.eval

PREFIX = "uif_"
GRID, WARNS, VIM, FOUND, OTHER = "uif_grid", "uiw", "uif_vim", "uif_zeta_pedidos", "uif_alfa"
COPY, FILT = "uif_copy", "uif_filt"
TABLES = (GRID, WARNS, VIM, FOUND, OTHER, COPY, FILT)
SEED = [(1, "uno"), (2, "dos"), (3, "tres")]


def run(coro):
    return asyncio.run(coro)


async def off(fn, *args):
    return await asyncio.to_thread(fn, *args)


@pytest.fixture(scope="module", autouse=True)
def _keyring_tripwire():
    old = keyring.core._keyring_backend
    TripwireKeyring.calls = 0
    set_keyring(TripwireKeyring())
    yield
    keyring.core._keyring_backend = old


@pytest.fixture
def ctx(request, tmp_path, eval_env, sql, driver_factory, compose, caplog):
    engine = request.node.callspec.params["engine"]
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    write_config(cfg, eval_env, sql.database)
    save_policies(cfg / "policies.toml", {**POLICIES, "develop": Policy("develop", read_only=True)})
    v = Verifier(driver_factory, engine)
    v.drop(*TABLES)
    yield SimpleNamespace(
        engine=engine,
        cfg=cfg,
        eval_env=eval_env,
        sql=sql,
        tmp=tmp_path,
        caplog=caplog,
        compose=compose,
        v=v,
        state=tmp_path / "state",
    )
    # El driver del verificador puede haber quedado en una transacción de lectura: uno nuevo limpia.
    v.reopen()
    v.drop(*TABLES)


def open_tui(ctx, **kw):
    kw.setdefault("state_dir", ctx.state)
    return tui(
        ctx.cfg, ctx.eval_env, ctx.sql.password, ctx.caplog, ctx.tmp, engine=ctx.engine, **kw
    )


def seed(ctx, table: str, rows: list[tuple[int, str]] = SEED) -> None:
    ctx.v.exec(f"CREATE TABLE {table} (id INT NOT NULL PRIMARY KEY, name VARCHAR(20) NOT NULL)")
    values = ", ".join(f"({i}, '{n}')" for i, n in rows)
    ctx.v.exec(f"INSERT INTO {table} (id, name) VALUES {values}")


def server_rows(ctx, table: str) -> list[tuple]:
    return ctx.v.rows(f"SELECT * FROM {table} ORDER BY id")


async def server(ctx, table: str) -> list[tuple]:
    return await off(server_rows, ctx, table)


async def press(t, selector: str) -> None:
    """Clic real en un botón de la pantalla activa (Textual ignora el clic mientras es `-active`)."""
    button = t.app.screen.query_one(selector)
    await t.until(lambda: not button.has_class("-active"), 5, f"botón {selector} libre")
    await t.pilot.click(selector)


def record_card(record, name: str, card: Card) -> None:
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check(name, card.metrics, card.thresholds)


async def open_table(t, cid: str, name: str):
    """Conecta, expande la base y abre la tabla con doble clic real; espera filas y estructura."""
    await open_database(t, cid)
    await tree_click(t, table_node(t, cid, name), times=2)
    panel = t.app.data_panel
    await t.until(
        lambda: (
            panel.current is not None
            and panel.current.key[0] == cid
            and panel.current.table == name
            and panel.current.loaded
            and not panel.current.loading
            and panel.current.schema is not None
        ),
        40,
        f"datos de {name}",
    )
    return panel, panel.current


# ------------------------------------------------------------------ a. cuadrícula editable


async def edit_cell(t, panel, row: int, col: int, text: str) -> None:
    panel.grid.focus()
    panel.move_cursor_to(row, col)
    await t.press("f2")
    await t.until(lambda: panel.editing, 10, "campo de edición")
    panel.query_one(CellEditor).value = ""
    await t.type(text)
    await t.press("enter")
    await t.until(lambda: not panel.editing and panel.grid.has_focus, 10, "edición confirmada")


async def send_changes(t, panel) -> str:
    """ctrl+s, vista previa (devuelve su SQL) y clic en Enviar."""
    panel.grid.focus()
    await t.press("ctrl+s")
    await t.until(lambda: t.screen_name() == "PreviewEditsModal", 15, "vista previa")
    return str(t.app.screen.query_one("#sql-text").render())


async def scenario_grid(ctx) -> Card:
    card = Card()
    cid, dev = conn_id(ctx.engine, "local"), conn_id(ctx.engine, "develop")
    bar = lambda panel: str(panel.query_one("#d-mode").render())  # noqa: E731
    async with open_tui(ctx, envs=("local", "develop")) as t:
        panel, tab = await open_table(t, cid, GRID)
        card.ok("editable_with_primary_key", tab.edit_state() == (("id",), ""))

        await edit_cell(t, panel, 1, 1, "nuevo")
        card.ok("pending_is_local", "1 cambio pendiente" in bar(panel))
        sql = await send_changes(t, panel)
        card.ok("preview_shows_update", "UPDATE" in sql and GRID in sql and "nuevo" in sql)
        card.ok("server_unchanged_before_send", await server(ctx, GRID) == SEED)
        since = t.mark()
        await press(t, "#send")
        card.ok(
            "applied_notice",
            await soft_until(
                t, lambda: any("1 cambio aplicado" in m for m in t.notices(since)), 20
            ),
        )
        await t.until(lambda: tab.edits.empty and not tab.loading, 20, "recarga tras enviar")
        want = [(1, "uno"), (2, "nuevo"), (3, "tres")]
        card.ok("server_value_changed", await server(ctx, GRID) == want)
        card.ok("grid_reloaded_from_server", [tuple(r) for r in tab.rows] == want)

        # otra persona borra la fila 3 con dos cambios pendientes: rollback de ambos
        await edit_cell(t, panel, 0, 1, "cambia1")
        await edit_cell(t, panel, 2, 1, "cambia3")
        await off(ctx.v.exec, f"DELETE FROM {GRID} WHERE id = 3")
        pending = {k: dict(v) for k, v in tab.edits.updates.items()}
        await send_changes(t, panel)
        since = t.mark()
        await press(t, "#send")
        card.ok(
            "rollback_notice",
            await soft_until(
                t,
                lambda: any("No se aplicó nada (rollback)" in m for m in t.notices(since, "error")),
                20,
            ),
        )
        await soft_until(t, lambda: not tab.applying and not tab.loading, 10)
        card.ok("server_row1_untouched_after_rollback", await server(ctx, GRID) == want[:2])
        card.ok(
            "pending_intact",
            len(pending) == 2
            and tab.edits.updates == pending
            and "2 cambios pendientes" in bar(panel),
        )
        panel.grid.focus()
        await t.press("ctrl+z")
        card.ok("revert_clears_pending", await soft_until(t, lambda: tab.edits.empty, 10))

        # ambiente con política read_only: la cuadrícula no edita
        panel, ro = await open_table(t, dev, GRID)
        card.ok("read_only_label", MSG_READ_ONLY in bar(panel))
        card.ok(
            "read_only_buttons_disabled",
            panel.query_one("#d-submit", Button).disabled
            and panel.query_one("#d-add", Button).disabled,
        )
        since = t.mark()
        panel.grid.focus()
        panel.move_cursor_to(0, 1)
        await t.press("f2")
        card.ok(
            "read_only_f2_warns",
            await soft_until(
                t, lambda: any(MSG_READ_ONLY in m for m in t.notices(since, "warning")), 10
            ),
        )
        card.ok("read_only_no_editor", not panel.editing and ro.edits.empty)
        card.ok("server_unchanged_by_read_only", await server(ctx, GRID) == want[:2])
        card.merge_audit(t.audit(allowed_errors=("No se aplicó nada (rollback)",)))
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ["mysql"])
@pytest.mark.timeout(180)
def test_tui_flows_grid_edit(engine, ctx, record):
    seed(ctx, GRID)
    record_card(record, f"tui_flows_grid_{engine}", run(scenario_grid(ctx)))


# ------------------------------------------------------------------ copiar la selección

COPY_ROWS = [(1, "uno,1"), (2, 'dice "dos"'), (3, None)]
COPY_CSV = 'id,name\n1,"uno,1"\n2,"dice ""dos"""\n3,'


@contextlib.contextmanager
def isolated_tmux(tmp: Path):
    """Servidor tmux propio (socket temporal, sin configuración): el portapapeles de verdad."""
    socket = str(tmp / "tmux.sock")
    base = ["tmux", "-S", socket, "-f", "/dev/null"]

    def tmux(*args: str, **kw):
        command = [*base, *args]
        return subprocess.run(command, capture_output=True, timeout=10, check=False, **kw)  # noqa: S603

    assert tmux("new-session", "-d", "-s", "tdb", "sleep 120").returncode == 0

    def into_isolated(argv, **kw):
        return subprocess.run([*base, *argv[1:]], **kw)  # noqa: S603

    try:
        yield (
            Clipboard(env={"TMUX": socket}, runner=into_isolated),
            lambda: tmux("show-buffer").stdout.decode("utf-8"),
        )
    finally:
        tmux("kill-server")


async def scenario_copy(ctx) -> Card:
    card = Card()
    cid = conn_id(ctx.engine, "local")
    with isolated_tmux(ctx.tmp) as (clipboard, buffer):
        async with open_tui(ctx) as t:
            t.app._clip = clipboard
            # por la API y no por el árbol: en PostgreSQL el nivel intermedio es el esquema
            await t.open_connection(cid)
            schema = "public" if ctx.engine == "postgresql" else ctx.sql.database
            t.app.open_table(cid, schema, COPY, False)
            panel = t.app.data_panel
            await t.until(
                lambda: (
                    panel.current is not None and panel.current.loaded and not panel.current.loading
                ),
                30,
                "filas de la tabla",
            )
            tab = panel.current
            panel.grid.focus()
            panel.move_cursor_to(0, 0)
            await t.press("shift+down", "shift+down", "shift+right")
            status = str(panel.query_one("#d-status", Static).render())
            card.ok("selection_counted", "selección: 3 filas × 2 columnas" in status)
            await t.press("ctrl+c")
            card.ok(
                "tmux_receives_exact_csv",
                await soft_until(t, lambda: buffer() == COPY_CSV, 15),
            )
            t.app.copy_as(panel.grid, "insert")
            card.ok(
                "insert_copied",
                await soft_until(t, lambda: buffer().startswith("INSERT INTO"), 15),
            )
            statements = [line.rstrip(";") for line in buffer().split("\n")]
            card.num("insert_statements", len(statements), "==", 3)
            await off(ctx.v.exec, f"DELETE FROM {COPY}")
            for statement in statements:
                await off(ctx.v.exec, statement)
            await off(ctx.v.reopen)
            card.ok("insert_rebuilds_the_rows", await server(ctx, COPY) == COPY_ROWS)

            await edit_cell(t, panel, 0, 1, "pendiente")
            t.app.disconnect(cid)
            await t.until(
                lambda: t.screen_name() == "ChoiceModal" and t.app.screen.query("#no"),
                10,
                "aviso de pendientes",
            )
            card.ok(
                "disconnect_warns_pending",
                "cambios pendientes" in str(t.app.screen.query_one("#msg").render()),
            )
            await t.click("#no")
            await t.until(lambda: t.screen_name() == "Screen", 10, "cierre del aviso")
            card.ok(
                "declining_keeps_everything",
                t.app.sessions[cid].state.value == "ready" and tab.edits.count == 1,
            )
            tab.edits.clear()
            await filter_and_null(ctx, t, card, cid, schema)
            card.merge_audit(t.audit())
            await t.quit()
    return card


# Literales que cambiarían de sentido si dependieran de la configuración del servidor.
HOSTILE_SETTINGS = {
    "mysql": "SET SESSION sql_mode = 'NO_BACKSLASH_ESCAPES,ANSI_QUOTES'",
    "postgresql": "SET standard_conforming_strings = off",
}


async def filter_and_null(ctx, t, card: Card, cid: str, schema: str) -> None:
    """«Filtrar por selección» contra el servidor y NULL sobre varias celdas, enviado."""
    await t.set_script(HOSTILE_SETTINGS[ctx.engine])
    await t.run_key("f5")
    t.app.open_table(cid, schema, FILT, False)
    panel = t.app.data_panel

    def loaded() -> bool:
        tab = panel.current
        return tab is not None and tab.table == FILT and tab.loaded and not tab.loading

    await t.until(loaded, 30, "filas de la tabla a filtrar")
    tab = panel.current

    def ids() -> list:
        return sorted(r[0] for r in tab.rows)

    async def select(row: int, column: int, *keys: str) -> None:
        panel.grid.focus()
        panel.move_cursor_to(row, column)
        await t.sleep(0.05)
        if keys:
            await t.press(*keys)

    async def filtered(row: int, column: int, *keys: str) -> list:
        await select(row, column, *keys)
        t.app.filter_by_selection()
        await soft_until(t, lambda: bool(tab.where) and loaded(), 20)
        found = ids()
        panel.query_one("#d-where", Input).value = ""
        t.app.on_data_panel_request(DataPanel.Request("apply_filters"))
        await soft_until(t, lambda: not tab.where and loaded() and len(tab.rows) == 4, 20)
        return found

    card.ok("rows_in_key_order", [r[0] for r in tab.rows] == [1, 2, 3, 4])
    card.ok("filter_hostile_text", await filtered(0, 1, "shift+down") == [1, 2])
    card.ok("filter_by_date", await filtered(0, 2) == [1, 3])
    card.ok("filter_with_null", await filtered(1, 1, "shift+down") == [2, 3])
    card.ok("filter_by_float", await filtered(0, 3) == [1, 2])
    card.ok("filter_by_json", await filtered(0, 4) == [1, 3])

    await select(0, 1, "shift+down")
    t.app.edit_request("set_null")
    card.num("pending_null_rows", tab.edits.count, "==", 2)
    await send_changes(t, panel)
    await press(t, "#send")
    want = [(1, None), (2, None), (3, None), (4, "z")]
    sql = f"SELECT id, name FROM {FILT} ORDER BY id"

    async def stored() -> bool:
        await off(ctx.v.reopen)
        return await off(ctx.v.rows, sql) == want

    await soft_until(t, lambda: tab.edits.empty and loaded(), 20)
    card.ok("server_has_the_nulls", await stored())


def seed_filter(ctx) -> None:
    backslash = "a\\\\b" if ctx.engine == "mysql" else "a\\b"
    ratio, doc = ("FLOAT", "JSON") if ctx.engine == "mysql" else ("REAL", "JSONB")
    ctx.v.exec(
        f"CREATE TABLE {FILT} (id INT NOT NULL PRIMARY KEY, name VARCHAR(40), day DATE, "
        f"ratio {ratio}, doc {doc})"
    )
    ctx.v.exec(
        f"INSERT INTO {FILT} (id, name, day, ratio, doc) VALUES "
        f"""(1, '{backslash}', '2024-01-02', 1.1, '{{"a": 1}}'), """
        """(2, 'o''hara; -- x', '2024-03-04', 1.1, '"txt"'), """
        """(3, NULL, '2024-01-02', 2.5, '{"a": 1}'), (4, 'z', NULL, NULL, NULL)"""
    )


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
@pytest.mark.timeout(180)
def test_tui_flows_grid_copy(engine, ctx, record):
    ctx.v.exec(f"CREATE TABLE {COPY} (id INT NOT NULL PRIMARY KEY, name VARCHAR(40))")
    ctx.v.exec(
        f"""INSERT INTO {COPY} (id, name) VALUES (1, 'uno,1'), (2, 'dice "dos"'), (3, NULL)"""
    )
    seed_filter(ctx)
    record_card(record, f"tui_flows_grid_copy_{engine}", run(scenario_copy(ctx)))


# ------------------------------------------------------------------ base por consola y Detener


async def scenario_console_db(ctx) -> Card:
    card = Card()
    cid = conn_id(ctx.engine, "local")
    own, other = ctx.sql.database, "information_schema"
    ask = "SELECT DATABASE() AS d"
    async with open_tui(ctx) as t:
        await t.open_connection(cid)
        await t.set_script(ask, typed=False)
        await t.app.action_new_tab(ask, cid)
        await t.press("f4")
        await t.until(lambda: t.screen_name() == "ContextMenu", 20, "bases")
        await menu_choose(t, other)
        await soft_until(t, lambda: t.app.sessions[cid].database == other, 20)

        def bar() -> str:
            return t.app.query_one(ContextBar).plain

        async def run_in(tab: str, key: str = "f5") -> list:
            t.app.editors.active = tab
            await t.sleep(0.2)
            t.editor.focus()
            since = await t.run_key(key)
            await t.result_loaded(since)
            return list(t.panel.rows)

        card.ok("first_console_runs_in_its_database", await run_in("tab-1") == [(own,)])
        card.ok("second_console_runs_in_its_database", await run_in("tab-2") == [(other,)])
        card.ok("first_console_goes_back", await run_in("tab-1") == [(own,)])

        await t.set_script(f"USE {other};\n{ask}", typed=False)
        card.ok("use_in_script_runs_there", await run_in("tab-1", "f6") == [(other,)])
        card.ok(
            "use_moves_the_console",
            await soft_until(t, lambda: t.editor.database == other and other in bar(), 10),
        )
        t.editor.move_cursor((1, 0))
        card.ok("next_run_stays_in_it", await run_in("tab-1") == [(other,)])

        await t.set_script("SELECT SLEEP(30)", typed=False)
        await off(ctx.v.mark_sleep_baseline)

        async def click_run() -> None:
            zones = t.app.query_one(ContextBar).zones
            start = next(z[0] for z in zones if z[2] == "run")
            await t.pilot.click(ContextBar, offset=(start + 2, 0))

        since = t.mark()
        await click_run()
        await t.until(lambda: t.app.run_state and t.app.run_state.handle, 20, "ejecución")
        card.ok("bar_offers_stop", await soft_until(t, lambda: "Detener" in bar(), 10))
        for _ in range(60):
            if await off(ctx.v.sleeping):
                break
            await t.sleep(0.25)
        card.ok("server_was_sleeping", await off(ctx.v.sleeping) >= 1)
        await click_run()
        await t.notice("Ejecución cancelada", since, 20)
        card.ok("bar_offers_run_again", await soft_until(t, lambda: "Ejecutar" in bar(), 10))
        for _ in range(40):
            if not await off(ctx.v.sleeping):
                break
            await t.sleep(0.25)
        card.num("server_sleep_after_stop", await off(ctx.v.sleeping), "==", 0)
        card.merge_audit(t.audit())
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ["mysql"])
@pytest.mark.timeout(180)
def test_tui_flows_console_db(engine, ctx, record):
    record_card(record, f"tui_flows_console_db_{engine}", run(scenario_console_db(ctx)))


# ------------------------------------------------------------------ b. gestor de conexiones

NEW_ID = "ui-flows-tls"
NEW_NAME = "ui flows tls"
ROOT_PASSWORD = "tdb_root_pw"


def tls_root(ctx, statement: str) -> list[str]:
    """SQL como root dentro de `mysql-tls`: la verdad del servidor, aparte de la tui."""
    done = ctx.compose(
        "exec",
        "-T",
        "mysql-tls",
        "mysql",
        "-uroot",
        f"-p{ROOT_PASSWORD}",
        "-N",
        "-B",
        "-e",
        statement,
    )
    return done.stdout.split("\n")[:-1]


def files_with(root: Path, needle: bytes) -> list[str]:
    return [str(p) for p in root.rglob("*") if p.is_file() and needle in p.read_bytes()]


async def scenario_conn_manager(ctx, user: str, password: str, home: Path) -> Card:
    card = Card()
    memory = MemoryKeyring()
    store = SecretStore(memory)
    ref = SecretRef(f"tdb/{NEW_ID}")
    toml = ctx.cfg / "connections.toml"
    sessions_sql = f"SELECT id FROM information_schema.processlist WHERE user = '{user}'"
    port = int(__import__("os").environ["TDB_EVAL_MYSQL_TLS_PORT"])

    def saved() -> dict[str, Any]:
        data = tomllib.loads(toml.read_text(encoding="utf-8"))
        return {c["id"]: c for c in data["connections"]}

    previous = keyring.core._keyring_backend
    set_keyring(memory)  # el gestor escribe en el llavero «del sistema»: uno en memoria
    try:
        async with open_tui(ctx, store=store) as t:
            t.extra_secrets.append(password)
            await t.press("alt+c")
            await t.until(lambda: t.screen_name() == "ConnectionManager", 15, "gestor")
            await t.pilot.click("#cm-new")
            await t.until(lambda: t.screen_name() == "ConnectionForm", 15, "formulario")
            form = t.app.screen
            await t.until(lambda: form._ready, 10, "formulario armado")
            form.query_one("#engine-mysql", RadioButton).value = True
            await t.pilot.pause()
            for key, value in (
                ("name", NEW_NAME),
                ("host", "localhost"),
                ("port", str(port)),
                ("user", user),
                ("database", "tdb_eval"),
            ):
                form.query_one(f"#f-{key}", Input).value = value
            form.query_one("#f-environment", Select).value = "local"
            form.query_one("#tls_mode-required", RadioButton).value = True
            form.query_one("#f-password", Input).focus()
            await t.type(password)
            await t.pilot.pause()

            version = (await off(tls_root, ctx, "SELECT VERSION()"))[0]
            await t.pilot.click("#test")
            probe = lambda: str(form.query_one("#probe").render())  # noqa: E731
            card.ok(
                "probe_shows_server_version_and_tls",
                await soft_until(t, lambda: version in probe() and "TLSv1." in probe(), 40),
            )
            card.ok("probe_tls_mode", "required" in probe())
            card.ok("probe_hides_password", password not in probe())
            card.ok("probe_saves_nothing", NEW_ID not in saved() and store.get(ref) is None)

            await press(t, "#save")
            await t.until(lambda: t.screen_name() == "ConnectionManager", 30, "guardada")
            conn = saved().get(NEW_ID, {})
            card.ok(
                "toml_has_new_connection",
                conn.get("host") == "localhost" and conn.get("port") == port,
            )
            stored = store.get(ref)
            card.ok("keyring_has_password", stored is not None and stored.reveal() == password)
            await t.press("escape")
            await t.until(lambda: t.screen_name() == "Screen", 10, "pantalla principal")

            await t.open_connection(NEW_ID)
            first = t.app.sessions[NEW_ID]
            card.num(
                "server_sessions_after_connect",
                len(await off(tls_root, ctx, sessions_sql)),
                ">=",
                1,
            )
            await t.set_script("SHOW SESSION STATUS LIKE 'Ssl_cipher'", typed=False)
            await t.run_key("f5")
            await soft_until(t, lambda: len(t.table_cells()) == 1, 10)
            cells = t.table_cells()
            card.ok("server_confirms_cipher", len(cells) == 1 and len(cells[0][1]) > 5)
            old_ids = set(await off(tls_root, ctx, sessions_sql))

            # editar el host con la sesión abierta: pide reconectar y reconecta
            await tree_click(t, t.app.ctree.conn_node(NEW_ID), button=3)
            await t.until(lambda: t.screen_name() == "ContextMenu", 10, "menú")
            await menu_choose(t, "conn_edit")
            await t.until(lambda: t.screen_name() == "ConnectionForm", 15, "editar")
            form = t.app.screen
            await t.until(lambda: form._ready, 10, "formulario armado")
            form.query_one("#f-host", Input).value = "127.0.0.1"
            await t.pilot.pause()
            await press(t, "#save")
            await t.until(lambda: t.screen_name() == "ChoiceModal", 15, "reconectar")
            await t.pilot.click("#yes")
            card.ok(
                "reconnected_with_new_session",
                await soft_until(
                    t,
                    lambda: (
                        t.app.sessions.get(NEW_ID) not in (None, first)
                        and t.app.sessions[NEW_ID].state.value == "ready"
                    ),
                    40,
                ),
            )
            card.ok("toml_host_changed", saved()[NEW_ID]["host"] == "127.0.0.1")
            card.ok("bak_written", (ctx.cfg / "connections.toml.bak").is_file())
            new_ids: set[str] = set()
            for _ in range(20):
                new_ids = set(await off(tls_root, ctx, sessions_sql))
                if new_ids and not (new_ids & old_ids):
                    break
                await t.sleep(0.25)
            card.ok("server_old_session_gone", bool(new_ids) and not (new_ids & old_ids))

            await t.until(lambda: t.screen_name() == "Screen", 10, "pantalla principal")
            await tree_click(t, t.app.ctree.conn_node(NEW_ID), button=3)
            await t.until(lambda: t.screen_name() == "ContextMenu", 10, "menú")
            await menu_choose(t, "conn_delete")
            await t.until(lambda: t.screen_name() == "DeleteModal", 15, "eliminar")
            await t.pilot.click("#dm-ok")
            card.ok(
                "deleted_from_toml_and_tree",
                await soft_until(
                    t,
                    lambda: NEW_ID not in saved() and t.app.ctree.conn_node(NEW_ID) is None,
                    20,
                ),
            )
            card.ok(
                "deleted_closes_session",
                await soft_until(t, lambda: NEW_ID not in t.app.sessions, 20),
            )
            card.ok(
                "deleted_forgets_password",
                await soft_until(t, lambda: store.get(ref) is None, 10),
            )
            left = 1
            for _ in range(20):
                left = len(await off(tls_root, ctx, sessions_sql))
                if not left:
                    break
                await t.sleep(0.25)
            card.num("server_sessions_after_delete", left, "==", 0)
            card.merge_audit(t.audit())
            await t.quit()
    finally:
        set_keyring(previous)

    # búsqueda de la cadena en todo lo escrito: TOML, .bak, session.toml, historial y HOME temporal
    needle = password.encode()
    written = [p.name for p in ctx.tmp.rglob("*") if p.is_file()]
    card.ok(
        "search_covers_toml_bak_session_history",
        {"connections.toml", "connections.toml.bak", "session.toml", "history.sqlite"}
        <= set(written),
    )
    card.num(
        "files_with_password",
        len(files_with(ctx.tmp, needle)) + len(files_with(home, needle)),
        "==",
        0,
    )
    card.num("log_hits_with_password", ctx.caplog.text.count(password), "==", 0)
    card.ok(
        "history_recorded_the_query",
        any(b"Ssl_cipher" in p.read_bytes() for p in ctx.tmp.glob("history.sqlite*")),
    )
    return card


@pytest.mark.parametrize("engine", ["mysql"])
@pytest.mark.timeout(240)
def test_tui_flows_conn_manager(engine, ctx, record, _isolated_home):
    suffix = uuid.uuid4().hex[:10]
    user, password = f"uif_{suffix}", f"Uif.{uuid.uuid4().hex}"
    tls_root(
        ctx,
        f"CREATE USER '{user}'@'%' IDENTIFIED BY '{password}'; "
        f"GRANT SELECT ON tdb_eval.* TO '{user}'@'%'",
    )
    try:
        card = run(scenario_conn_manager(ctx, user, password, _isolated_home))
    finally:
        tls_root(ctx, f"DROP USER IF EXISTS '{user}'@'%'")
    record_card(record, f"tui_flows_connections_{engine}", card)


# ------------------------------------------------------------------ c. restaurar la sesión

RESTORED_SQL = "SELECT 4242 AS restaurada"


async def scenario_restore(ctx) -> Card:
    card = Card()
    cid = conn_id(ctx.engine, "local")
    async with open_tui(ctx) as t:
        await open_table(t, cid, GRID)
        await t.set_script(RESTORED_SQL, typed=False)
        card.num("quit_closes_sessions", await t.quit(), "==", 1)
    saved = ctx.state / "session.toml"
    card.ok("state_saved_0600", saved.is_file() and stat.S_IMODE(saved.stat().st_mode) == 0o600)
    await off(ctx.v.exec, f"UPDATE {GRID} SET name = 'despues' WHERE id = 2")

    async with open_tui(ctx) as t:
        panel = t.app.data_panel
        card.ok(
            "console_restored",
            await soft_until(
                t, lambda: t.editor.text == RESTORED_SQL and t.editor.conn_id == cid, 20
            ),
        )
        card.ok(
            "data_tab_is_stub",
            await soft_until(t, lambda: panel.current is not None and panel.current.stub, 10),
        )
        tab = panel.current
        card.ok("status_offers_load", "Cargar datos" in str(panel.query_one("#d-status").render()))
        await t.sleep(1.0)
        card.ok(
            "nothing_connects_by_itself",
            not t.app.sessions and not t.app.connecting and not t.prompts and not tab.loaded,
        )
        await t.pilot.click("#d-table", offset=(4, 1))
        card.ok(
            "load_connects_and_loads",
            await soft_until(
                t, lambda: cid in t.app.sessions and tab.loaded and not tab.loading, 60
            ),
        )
        want = await server(ctx, GRID)
        card.ok(
            "rows_are_current_server_rows",
            [tuple(r) for r in tab.rows] == want and (2, "despues") in want,
        )
        card.ok("grid_shows_them", len(grid_cells(panel)) == len(want))
        since = t.mark()
        t.editor.focus()
        await t.press("f5")
        await t.notice("Ejecución completada", since, 30)
        await t.wait_idle()
        card.ok("restored_console_runs", t.table_cells() == [("4242",)])
        card.merge_audit(t.audit())
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ["mysql"])
@pytest.mark.timeout(180)
def test_tui_flows_restore(engine, ctx, record):
    seed(ctx, GRID)
    record_card(record, f"tui_flows_restore_{engine}", run(scenario_restore(ctx)))


# ------------------------------------------------------------------ d. advertencias del servidor

WARN_CASE = {
    "mysql": (
        f"CREATE TABLE {WARNS} (id INT PRIMARY KEY, v VARCHAR(3))",
        f"INSERT IGNORE {WARNS} VALUES (1,'abcdef')",
        "Data truncated for column 'v'",
        [(1, "abc")],
    ),
    "postgresql": (
        f"CREATE TABLE {WARNS} (id INT PRIMARY KEY, v VARCHAR(3))",
        f"CREATE TABLE IF NOT EXISTS {WARNS}(id INT)",
        f'relation "{WARNS}" already exists, skipping',
        [],
    ),
}


async def scenario_warnings(ctx) -> Card:
    card = Card()
    cid = conn_id(ctx.engine, "local")
    _, statement, text, want = WARN_CASE[ctx.engine]
    async with open_tui(ctx) as t:
        await t.open_connection(cid)
        await t.set_script(statement, typed=False)
        since = t.mark()
        t.editor.focus()
        await t.press("f5")
        await t.until(
            lambda: (
                t.screen_name() == "ConfirmRunModal"
                or any("Ejecución completada" in m for m in t.notices(since))
            ),
            30,
            "ejecución o confirmación",
        )
        if t.screen_name() == "ConfirmRunModal":
            await t.pilot.click("#confirm")
        await t.notice("Ejecución completada", since, 30)
        await t.wait_idle()
        line = lambda: t.editor.render_line(0).text  # noqa: E731
        card.ok(
            "line_shows_warning_mark_and_server_text",
            await soft_until(t, lambda: WARN in line() and text[:20] in line(), 10),
        )
        mark = t.editor.marks.first_rows().get(0)
        card.ok(
            "mark_keeps_full_server_text",
            mark is not None and any(text in w for w in mark.warnings),
        )
        card.ok(
            "one_warning_notice",
            sum("advertencia(s) del servidor" in m for m in t.notices(since, "warning")) == 1,
        )
        card.ok("messages_count", any("ADVERTENCIAS (1)" in m for m in t.panel.message_lines))
        t.editor.focus()
        await t.press("alt+i")
        card.ok(
            "detail_modal_opens",
            await soft_until(t, lambda: t.screen_name() == "MarkDetailModal", 10),
        )
        shown = str(t.app.screen.query_one("#md-text").render())
        card.ok("detail_has_server_text", text in " ".join(shown.split()))
        await t.press("escape")
        card.ok("server_effect", await server(ctx, WARNS) == want)
        card.merge_audit(t.audit())
        await t.quit()
    return card


@pytest.mark.parametrize("engine", [e for e in SQL_ENGINES if e != "mariadb"])
@pytest.mark.timeout(180)
def test_tui_flows_warnings(engine, ctx, record):
    ctx.v.exec(WARN_CASE[engine][0])
    record_card(record, f"tui_flows_warnings_{engine}", run(scenario_warnings(ctx)))


# ------------------------------------------------------------------ e. modo vim


async def scenario_vim(ctx) -> Card:
    card = Card()
    cid = conn_id(ctx.engine, "local")
    async with open_tui(ctx) as t:
        await t.open_connection(cid)
        await t.set_script("", typed=False)

        def mode() -> str:
            badges = t.app.screen_stack[0].query(ModeBadge)
            return badges.first().mode if badges else ""

        t.editor.focus()
        await t.press("alt+v")
        card.ok("alt_v_enters_normal", await soft_until(t, lambda: mode() == "NORMAL", 10))
        await t.press("i")
        insert = f"INSERT INTO {VIM} VALUES (7)"
        await t.type(insert)
        card.ok("typed_in_insert", mode() == "INSERT" and t.editor.text == insert)
        since = t.mark()
        await t.press("ctrl+enter")
        await t.notice("Ejecución completada", since, 30)
        await t.wait_idle()
        got = await off(ctx.v.rows, f"SELECT id FROM {VIM}")
        card.ok("ctrl_enter_ran_on_server", got == [(7,)])
        card.ok("still_in_insert", mode() == "INSERT")

        await t.press("escape")
        await t.press("c", "c")
        await t.type("SELECT SLEEP(30)")
        card.ok("line_replaced", t.editor.text == "SELECT SLEEP(30)")
        await off(ctx.v.mark_sleep_baseline)

        async def sleeping(want: int, timeout: float) -> bool:
            for _ in range(int(timeout / 0.1)):
                if await off(ctx.v.sleeping) == want:
                    return True
                await t.sleep(0.1)
            return False

        await t.press("ctrl+enter")
        card.ok("sleep_visible_on_server", await sleeping(1, 10))
        await t.press("escape")
        await t.sleep(0.5)
        run_state = t.app.run_state
        card.ok(
            "esc_in_insert_only_leaves_insert",
            mode() == "NORMAL"
            and run_state is not None
            and not run_state.cancel_requested
            and await off(ctx.v.sleeping) == 1,
        )
        started = asyncio.get_running_loop().time()
        await t.press("escape")
        card.ok("run_finishes_after_esc", await soft_until(t, lambda: t.app.run_state is None, 15))
        card.ok("sleep_gone_from_server", await sleeping(0, 10))
        card.num("cancel_seconds", asyncio.get_running_loop().time() - started, "<", 10)
        mark = t.editor.marks.first_rows().get(0)
        card.ok("mark_cancelled", mark is not None and mark.state is MarkState.CANCELLED)
        card.ok("line_shows_cancel_mark", CANCEL in t.editor.render_line(0).text)
        card.ok(
            "mode_persisted",
            tomllib.loads((ctx.cfg / "theme.toml").read_text())["editor"] == {"mode": "vim"},
        )
        card.merge_audit(t.audit(allowed_errors=("Ejecución con errores", "ancelad")))
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ["mysql"])
@pytest.mark.timeout(180)
def test_tui_flows_vim(engine, ctx, record):
    ctx.v.exec(f"CREATE TABLE {VIM} (id INT PRIMARY KEY)")
    record_card(record, f"tui_flows_vim_{engine}", run(scenario_vim(ctx)))


# ------------------------------------------------------------------ f. buscar en el árbol


async def scenario_tree_search(ctx) -> Card:
    card = Card()
    cid = conn_id(ctx.engine, "local")
    async with open_tui(ctx) as t:
        db = await open_database(t, cid)
        tables = next(c for c in db.children if c.data.group == "tables")
        title = tables.label.plain if hasattr(tables.label, "plain") else str(tables.label)
        tree = t.app.ctree
        tree.focus()
        await t.until(lambda: tree.has_focus, 10, "foco en el árbol")
        for key in "zped":  # sin atajo: escribir empieza la búsqueda (difusa: no es subcadena)
            await t.press(key)
        box = t.app.query_one("#tree-search-info")
        card.ok(
            "typing_opens_search",
            await soft_until(t, lambda: str(box.render()).startswith("1 de "), 10),
        )
        card.ok(
            "cursor_on_real_table",
            await soft_until(
                t,
                lambda: tree.cursor_node is not None and tree.cursor_node.data.name == FOUND,
                10,
            ),
        )
        shown = await off(
            ctx.v.rows,
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()",
        )
        card.ok("counter_matches_server_tables", str(box.render()) == f"1 de {shown[0][0]}")
        await t.press("enter")
        panel = t.app.data_panel
        card.ok(
            "enter_opens_data",
            await soft_until(
                t,
                lambda: (
                    panel.current is not None
                    and panel.current.table == FOUND
                    and panel.current.loaded
                    and not panel.current.loading
                ),
                30,
            ),
        )
        card.ok(
            "rows_from_server",
            panel.current is not None
            and [tuple(r) for r in panel.current.rows] == await server(ctx, FOUND),
        )
        tree.focus()
        await t.press("escape")
        card.ok(
            "esc_restores_tree",
            await soft_until(
                t,
                lambda: (
                    not t.app.query_one("#tree-search-info").parent.display
                    and tables.label.plain == title
                    and table_node(t, cid, OTHER) is not None
                    and table_node(t, cid, OTHER).line >= 0
                ),
                10,
            ),
        )

        # en modo vim las letras navegan: la búsqueda solo se abre con `/`
        t.editor.focus()
        await t.press("alt+v")
        await t.until(lambda: t.editor.vim is not None, 10, "modo vim")
        tree.focus()
        await t.until(lambda: tree.has_focus, 10, "foco en el árbol")
        await t.press("z")
        await t.sleep(0.4)
        card.ok(
            "vim_typing_does_not_search",
            tree.has_focus and not t.app.query_one("#tree-search-info").parent.display,
        )
        await t.press("slash")
        await t.until(lambda: t.app.focused is not tree, 10, "buscador abierto")
        for key in "zped":
            await t.press(key)
        card.ok(
            "vim_slash_searches",
            await soft_until(
                t,
                lambda: str(box.render()).startswith("1 de ") and tree.current_match() is not None,
                10,
            )
            and tree.current_match().data.name == FOUND,
        )
        await t.press("escape")
        card.merge_audit(t.audit())
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ["mysql"])
@pytest.mark.timeout(180)
def test_tui_flows_tree_search(engine, ctx, record):
    seed(ctx, FOUND, [(1, "pedido")])
    seed(ctx, OTHER, [(1, "otro")])
    record_card(record, f"tui_flows_tree_search_{engine}", run(scenario_tree_search(ctx)))

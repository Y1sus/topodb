# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval real de la Fase 5 con la tui real (Pilot), sesión real, túnel ssh y los 3 motores.
# ruff: noqa: S608, S105, S106
from __future__ import annotations

import asyncio
import csv
import gc
import json
import math
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("tdb_tui")
import keyring.core  # noqa: E402
from keyring import set_keyring  # noqa: E402
from tdb_contracts import HistoryOutcome, SecretRef  # noqa: E402
from tdb_secrets import SecretStore  # noqa: E402
from tdb_session import forget_password  # noqa: E402
from tdb_tui import app as tui_app  # noqa: E402
from tdb_tui.app import TdbApp  # noqa: E402
from tdb_tui.export_screen import ExportAllModal, ExportChoice  # noqa: E402
from textual.widgets import Checkbox, DataTable, Input, Select  # noqa: E402
from tui_exit_helpers import (  # noqa: E402
    ENGINES,
    TOXI_NAME,
    Card,
    MemoryKeyring,
    TripwireKeyring,
    Verifier,
    conn_id,
    tui,
    write_config,
)

pytestmark = pytest.mark.eval

ROOT_PASSWORD = "tdb_root_pw"
WRONG = "wrong_pw_phase5_9d2f"
SECRET_LIT = "p5ui_s3cret_zz"
SAVED = "Contraseña guardada en el llavero"
LAG_MAX_MS = 250.0
EXPORT_ROWS = 50_000
BIG_ROWS = 10_000_000
BIG_MARK = "p5ui_big10m"
CANCEL_MAX_S = 20.0
LATENCY_MS = 80
IGNORED_ERRORS = ("bloqueada por la política", "Ejecución con errores")


def run(coro):
    return asyncio.run(coro)


async def off(fn, *args):
    return await asyncio.to_thread(fn, *args)


class Beat:
    """Latido del bucle de eventos: mide cuánto se retrasa un `sleep(0.01)` mientras se trabaja."""

    def __init__(self) -> None:
        self.lags: list[float] = []
        self._stop = False
        self._task: asyncio.Task | None = None

    async def _run(self) -> None:
        last = time.perf_counter()
        while not self._stop:
            await asyncio.sleep(0.01)
            now = time.perf_counter()
            self.lags.append(now - last - 0.01)
            last = now

    async def __aenter__(self) -> Beat:
        gc.collect()
        self._task = asyncio.create_task(self._run())
        return self

    async def __aexit__(self, *exc) -> None:
        self._stop = True
        if self._task is not None:
            await self._task

    @property
    def max_ms(self) -> float:
        return round(max(self.lags, default=9e9) * 1000, 1)


def rows_sql(engine: str, n: int, marker: str = "") -> str:
    extra = f", 1 AS {marker}" if marker else ""
    if engine == "postgresql":
        return f"SELECT g AS n, 'fila-' || g AS s{extra} FROM generate_series(1, {n}) AS g"
    k = max(1, math.ceil(math.log10(n)))
    digits = "(" + " UNION ALL ".join(f"SELECT {i} AS d" for i in range(10)) + ")"
    cross = ", ".join(f"{digits} {chr(97 + i)}" for i in range(k))
    expr = " + ".join(f"{10**i} * {chr(97 + i)}.d" for i in range(k)) + " + 1"
    where = f" WHERE n <= {n}" if 10**k != n else ""
    return (
        f"SELECT n, CONCAT('fila-', n) AS s{extra} FROM (SELECT {expr} AS n FROM {cross}) t{where}"
    )


@pytest.fixture(scope="module", autouse=True)
def _keyring_tripwire():
    old = keyring.core._keyring_backend
    TripwireKeyring.calls = 0
    set_keyring(TripwireKeyring())
    yield
    keyring.core._keyring_backend = old


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """Cualquier ruta por defecto del historial cae en el temporal, nunca en ~/.local/share."""
    monkeypatch.setenv("TDB_DATA_DIR", str(tmp_path / "data"))


@pytest.fixture
def ctx(tmp_path, eval_env, sql, driver_factory, compose, caplog):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    write_config(cfg, eval_env, sql.database)
    return SimpleNamespace(
        cfg=cfg,
        eval_env=eval_env,
        sql=sql,
        tmp=tmp_path,
        caplog=caplog,
        compose=compose,
        verifier=lambda engine: Verifier(driver_factory, engine),
    )


def open_tui(ctx, engine, **kw):
    return tui(ctx.cfg, ctx.eval_env, ctx.sql.password, ctx.caplog, ctx.tmp, engine=engine, **kw)


def prepare_canary(v: Verifier, table: str) -> None:
    v.exec(f"DROP TABLE IF EXISTS {table}")
    v.exec(f"CREATE TABLE {table} (id INT PRIMARY KEY, v VARCHAR(20))")
    v.exec(f"INSERT INTO {table} VALUES (1, 'a'), (2, 'b'), (3, 'c')")


def canary_ids(v: Verifier, table: str) -> list:
    return sorted(r[0] for r in v.rows(f"SELECT id FROM {table}"))


async def click_yes(t, button: str = "#yes", *, closes_to: str | None = "Screen") -> None:
    """Pulsa un botón del ChoiceModal; `closes_to=None` no espera una pantalla concreta."""
    await t.until(lambda: t.screen_name() == "ChoiceModal", 15, "modal de elección")
    await t.click(button)
    await t.until(
        lambda: t.screen_name() == (closes_to or t.screen_name()) != "ChoiceModal",
        10,
        "cierre del modal",
    )


async def settle(t, seconds: float = 1.0) -> None:
    await t.sleep(seconds)
    await t.until(lambda: t.app.run_state is None and t.app.export_state is None, 30, "reposo")


# ------------------------------------------------------------------ 1. historial


async def history_rows(t) -> list[tuple[str, ...]]:
    table = t.app.screen.query_one("#h-table", DataTable)
    return [tuple(str(c) for c in table.get_row_at(i)) for i in range(table.row_count)]


async def history_wait(t, total: int | None = None) -> None:
    await t.until(
        lambda: (
            t.screen_name() == "HistoryScreen"
            and t.app.screen.idle
            and (total is None or t.app.screen.total == total)
        ),
        15,
        f"historial cargado (total={total})",
    )


def history_files_blob(tmp: Path) -> bytes:
    return b"".join(p.read_bytes() for p in sorted(tmp.glob("history.sqlite*")))


async def scenario_history(ctx, engine, v, pfx="p5ui") -> Card:
    card = Card()
    canary = f"{pfx}_canary"
    await off(prepare_canary, v, canary)
    local, prod = conn_id(engine, "local"), conn_id(engine, "production")
    s1 = "SELECT 42 AS zebra"
    s2 = f"SELECT * FROM {pfx}_no_existe"
    s3 = (
        "SELECT 1 AS cebra FROM (SELECT 'x' AS password) t "
        f"WHERE t.password = '{SECRET_LIT}' OR 1=1"
    )
    s4 = f"DELETE FROM {canary}"
    async with open_tui(ctx, engine, envs=("local", "production")) as t:
        store = t.app.history_store
        card.ok("history_store_is_the_temp_one", store is not None and store.path.parent == ctx.tmp)
        card.num("history_starts_empty", store.count(), "==", 0)
        await t.open_connection(local)
        await t.set_script(s1)
        since = await t.run_key("f5")
        await t.result_loaded(since)
        await t.set_script(s2)
        await t.run_key("f5", done="Ejecución con errores")
        await t.set_script(s3)
        since = await t.run_key("f5")
        await t.result_loaded(since)
        await t.open_connection(prod)
        await t.app.action_new_tab(conn_id=prod)
        await t.until(
            lambda: t.app.active_editor() is not None and t.app.active_editor().conn_id == prod,
            10,
            "pestaña de producción activa",
        )
        await t.sleep(0.4)
        await t.set_script(s4)
        await t.press("f5")
        await t.until(lambda: t.screen_name() == "BlockedModal", 20, "bloqueo de producción")
        await t.click("#close")
        await t.until(lambda: t.screen_name() == "Screen", 10, "cierre del bloqueo")
        await settle(t, 0.3)
        await t.until(lambda: store.count() == 4, 20, "4 entradas en el historial")
        card.ok("canary_intact_after_block", await off(canary_ids, v, canary) == [1, 2, 3])
        stored = store.search(limit=10)
        card.ok(
            "store_outcomes_exact",
            [e.outcome for e in stored]
            == [
                HistoryOutcome.BLOCKED,
                HistoryOutcome.COMPLETED,
                HistoryOutcome.FAILED,
                HistoryOutcome.COMPLETED,
            ],
        )

        # historial por f9: tabla exacta
        await t.set_script("")
        await t.press("f9")
        await history_wait(t, 4)
        card.ok("f9_opens_history_screen", t.screen_name() == "HistoryScreen")
        rows = await history_rows(t)
        card.num("table_rows", len(rows), "==", 4)
        card.ok(
            "table_outcomes_in_order",
            [r[3] for r in rows] == ["BLOQUEADO", "completado", "FALLÓ", "completado"],
        )
        card.ok(
            "table_connections",
            [r[1] for r in rows]
            == [f"{engine} production", f"{engine} local", f"{engine} local", f"{engine} local"],
        )
        card.ok(
            "table_environments", [r[2] for r in rows] == ["production", "local", "local", "local"]
        )
        card.ok(
            "table_statements",
            "DELETE FROM" in rows[0][5]
            and "cebra" in rows[1][5]
            and "no_existe" in rows[2][5]
            and "zebra" in rows[3][5],
        )
        card.ok(
            "page_footer_total", "4 entradas" in str(t.app.screen.query_one("#h-page").render())
        )

        # búsqueda de texto y filtro de resultado
        await t.type("zebra")
        await history_wait(t, 1)
        found = await history_rows(t)
        card.ok(
            "search_filters_to_one",
            len(found) == 1 and "zebra" in found[0][5] and found[0][3] == "completado",
        )
        t.app.screen.query_one("#h-q", Input).value = ""
        await history_wait(t, 4)
        t.app.screen.query_one("#h-out", Select).value = HistoryOutcome.BLOCKED.value
        await t.until(lambda: t.app.screen.total == 1 and t.app.screen.idle, 15, "filtro bloqueado")
        card.ok("outcome_filter_blocked", [r[3] for r in await history_rows(t)] == ["BLOQUEADO"])
        t.app.screen.query_one("#h-out", Select).value = ""
        await history_wait(t, 4)

        # secretos: ni en pantalla ni en el archivo
        screen_blob = t.app.export_screenshot()
        card.ok("secret_not_on_history_screen", SECRET_LIT not in screen_blob)
        card.ok("db_password_not_on_history_screen", t.password not in screen_blob)
        card.merge_audit(t.audit(allowed_errors=IGNORED_ERRORS))

        # insertar: pone el texto, no ejecuta
        await t.type("zebra")
        await history_wait(t, 1)
        elapsed_before, notes_before = t.app.last_elapsed, t.mark()
        await t.click("#h-insert")
        await t.until(lambda: t.screen_name() == "Screen", 10, "cierre del historial")
        await t.until(lambda: t.editor.text != "", 10, "texto insertado")
        card.ok("insert_puts_text_in_editor", t.editor.text == s1)
        card.ok(
            "insert_notice_says_not_executed",
            any("no se ejecutó" in m for m in t.notices(notes_before)),
        )
        await t.sleep(1.5)
        card.ok("insert_did_not_start_run", t.app.run_state is None)
        card.ok("insert_did_not_touch_last_elapsed", t.app.last_elapsed == elapsed_before)
        card.num("history_count_after_insert", store.count(), "==", 4)
        card.ok("canary_intact_after_insert", await off(canary_ids, v, canary) == [1, 2, 3])
        card.ok("insert_session_ready", t.app.sessions[prod].state.value == "ready")
        card.merge_audit(t.audit(allowed_errors=IGNORED_ERRORS))
        await t.quit()
    blob = history_files_blob(ctx.tmp)
    card.ok("sqlite_exists", (ctx.tmp / "history.sqlite").exists())
    card.num("db_password_in_sqlite", blob.count(ctx.sql.password.encode()), "==", 0)
    card.num("secret_literal_in_sqlite", blob.count(SECRET_LIT.encode()), "==", 0)
    card.ok("sqlite_has_statement_text", b"zebra" in blob)
    return card


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(300)
def test_tui_phase5_history_by_ui(engine, ctx, record):
    v = ctx.verifier(engine)
    try:
        card = run(scenario_history(ctx, engine, v))
    finally:
        v.drop("p5ui_canary")
    record.check(f"tui_phase5_history_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 2. EXPLAIN

# Medido contra los servidores reales: MariaDB (ANALYZE) y PostgreSQL ejecutan de verdad el DELETE.
# MySQL 8 acepta EXPLAIN ANALYZE DELETE de una tabla pero solo devuelve el plan y no borra nada.
ANALYZE_DELETE_EXECUTES = {"mysql": False, "mariadb": True, "postgresql": True}
PLAN_COLUMN = {"mysql": "table", "mariadb": "table", "postgresql": "QUERY PLAN"}


async def scenario_explain(ctx, engine, v, pfx="p5ui") -> Card:
    card = Card()
    canary = f"{pfx}_canary"
    await off(prepare_canary, v, canary)
    prod = conn_id(engine, "production")
    plan_prefix = ("EXPLAIN", "ANALYZE")
    async with open_tui(ctx, engine, envs=("production",)) as t:
        await t.open_connection(prod)
        # f7 sobre SELECT: plan en el panel, sin escribir
        await t.set_script(f"SELECT * FROM {canary} WHERE id = 1")
        since = await t.run_key("f7")
        await t.result_loaded(since)
        source = t.app.results.source
        card.ok("f7_ran_an_explain", source is not None and source[1].upper().startswith("EXPLAIN"))
        cols = t.table_columns()
        cells = t.table_cells()
        card.num("plan_columns", len(cols), ">=", 1)
        card.num("plan_rows", len(cells), ">=", 1)
        card.ok("plan_column_is_engine_specific", PLAN_COLUMN[engine] in cols)
        card.ok(
            "plan_cells_not_empty_and_name_table",
            all(any(c.strip() for c in r) for r in cells)
            and any(canary in c for r in cells for c in r),
        )
        card.ok("f7_wrote_nothing", await off(canary_ids, v, canary) == [1, 2, 3])
        card.ok("f7_no_modal", t.screen_name() == "Screen")

        # f7 sobre DDL no aplica y no ejecuta
        await t.set_script(f"DROP TABLE {canary}")
        since = t.mark()
        await t.press("f7")
        await t.notice("EXPLAIN no aplica a DROP", since)
        card.ok("f7_ddl_refused", t.app.run_state is None and t.screen_name() == "Screen")
        card.ok("f7_ddl_table_still_there", await off(v.table_exists, canary))

        # shift+f7 sobre SELECT: avisa, pasa por el guardia y devuelve el plan analizado
        await t.set_script(f"SELECT * FROM {canary} WHERE id = 2")
        since = t.mark()
        await t.press("shift+f7")
        await click_yes(t)
        await t.notice("Ejecución completada", since, 60)
        await t.wait_idle()
        await t.result_loaded(since)
        src = t.app.results.source
        card.ok("analyze_select_ran", src is not None and src[1].upper().startswith(plan_prefix))
        card.num("analyze_select_rows", len(t.table_cells()), ">=", 1)

        # shift+f7 y «Cancelar» en el aviso: no ejecuta
        await t.set_script(f"DELETE FROM {canary} WHERE id = 3")
        since = t.mark()
        await t.press("shift+f7")
        await click_yes(t, "#no")
        card.ok(
            "analyze_declined_notice",
            any("EXPLAIN ANALYZE cancelado" in m for m in t.notices(since)),
        )
        card.ok("analyze_declined_no_run", t.app.run_state is None)
        card.ok("analyze_declined_row_kept", await off(canary_ids, v, canary) == [1, 2, 3])

        # shift+f7 sobre DELETE con WHERE: aviso -> guardia -> confirmar; cancelar no ejecuta
        await t.set_script(f"DELETE FROM {canary} WHERE id = 3")
        since = t.mark()
        await t.press("shift+f7")
        await click_yes(t, closes_to=None)
        await t.until(lambda: t.screen_name() == "ConfirmRunModal", 20, "confirmación del guardia")
        card.ok("guard_modal_for_analyze_delete", t.screen_name() == "ConfirmRunModal")
        listing = str(t.app.screen.query_one("#list").render())
        card.ok("guard_modal_lists_delete", "DELETE" in listing.upper())
        card.ok("row_kept_before_confirm", await off(canary_ids, v, canary) == [1, 2, 3])
        await t.press("escape")
        await t.notice("Ejecución cancelada", since)
        await t.wait_idle()
        card.ok("guard_cancel_row_kept", await off(canary_ids, v, canary) == [1, 2, 3])

        since = t.mark()
        await t.press("shift+f7")
        await click_yes(t, closes_to=None)
        await t.until(lambda: t.screen_name() == "ConfirmRunModal", 20, "confirmación (2)")
        await t.click("#confirm")
        executes = ANALYZE_DELETE_EXECUTES[engine]
        await t.notice("Ejecución completada", since, 60)
        await t.wait_idle()
        await t.result_loaded(since)
        left = await off(canary_ids, v, canary)
        card.num("rows_left_after_confirmed_analyze", len(left), "==", 2 if executes else 3)
        card.ok("analyze_delete_effect_matches_engine", left == ([1, 2] if executes else [1, 2, 3]))
        card.ok("analyze_delete_returned_plan", len(t.table_cells()) >= 1)
        card.ok("session_ready_after_delete", t.app.sessions[prod].state.value == "ready")

        # shift+f7 sobre DELETE sin WHERE en producción: el guardia lo bloquea
        await t.set_script(f"DELETE FROM {canary}")
        before = await off(canary_ids, v, canary)
        since = t.mark()
        await t.press("shift+f7")
        await click_yes(t, closes_to=None)
        await t.until(lambda: t.screen_name() == "BlockedModal", 20, "bloqueo de EXPLAIN ANALYZE")
        card.ok("analyze_delete_all_blocked", t.screen_name() == "BlockedModal")
        await t.click("#close")
        await t.until(lambda: t.screen_name() == "Screen", 10, "cierre")
        card.ok("blocked_nothing_deleted", await off(canary_ids, v, canary) == before)
        card.ok(
            "blocked_notice",
            any("bloqueada por la política" in m for m in t.notices(since, "error")),
        )
        card.merge_audit(t.audit(allowed_errors=(*IGNORED_ERRORS, "No se pudo")))
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(300)
def test_tui_phase5_explain_and_analyze_under_guard(engine, ctx, record):
    v = ctx.verifier(engine)
    try:
        card = run(scenario_explain(ctx, engine, v))
    finally:
        v.drop("p5ui_canary")
    record.check(f"tui_phase5_explain_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 3. exportar todo


async def open_export(t, fmt: str, path: Path) -> None:
    await t.press("ctrl+shift+e")
    await t.until(lambda: t.screen_name() == "ExportAllModal", 15, "modal de exportar")
    if fmt != "csv":
        await t.click(f"#ea-{fmt}")
        await t.until(lambda: t.app.screen.fmt == fmt, 10, "formato elegido")
    t.app.screen.query_one("#ea-path", Input).value = str(path)


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


async def scenario_export_files(ctx, engine, pfx="p5ui") -> Card:
    card = Card()
    cid = conn_id(engine, "local")
    out = ctx.tmp / "salida"
    out.mkdir()
    csv_path, nd_path = out / "todo.csv", out / "todo.ndjson"
    async with open_tui(ctx, engine) as t:
        await t.open_connection(cid)
        await t.set_script(rows_sql(engine, EXPORT_ROWS))
        since = await t.run_key("f5")
        await t.result_loaded(since)
        card.ok("first_page_is_partial", t.app.results.has_more)

        await open_export(t, "csv", csv_path)
        since = t.mark()
        await t.click("#ea-ok")
        done = await t.notice("Exportado ", since, 180)
        await t.until(lambda: t.app.export_state is None, 30, "fin del estado de exportación")
        card.ok(
            "done_notice_has_path_and_rows",
            str(csv_path) in done and f"{EXPORT_ROWS} filas" in done,
        )
        card.ok("status_bar_not_exporting", "exportando" not in t.status())
        card.ok("csv_exists", csv_path.is_file())
        card.ok("csv_mode_octal", oct(mode_of(csv_path)) == "0o600")
        with csv_path.open(newline="", encoding="utf-8") as fh:
            table = list(csv.reader(fh))
        card.ok("csv_header", table[0] == ["n", "s"])
        card.num("csv_rows", len(table) - 1, "==", EXPORT_ROWS)
        nums = sorted(int(r[0]) for r in table[1:])
        card.ok("csv_values_exact", nums == list(range(1, EXPORT_ROWS + 1)))
        card.ok("csv_second_column", all(r[1] == f"fila-{r[0]}" for r in table[1:]))
        card.ok("export_no_temp_left", sorted(p.name for p in out.iterdir()) == ["todo.csv"])
        card.ok("session_ready_after_export", t.app.sessions[cid].state.value == "ready")

        # ndjson sobre un destino que ya existe: no sobrescribe sin confirmar
        sentinel = "NO TOCAR\n"
        nd_path.write_text(sentinel, encoding="utf-8")
        await open_export(t, "ndjson", nd_path)
        card.ok("ndjson_format_selected", t.app.screen.fmt == "ndjson")
        await t.click("#ea-ok")
        await t.until(lambda: t.screen_name() == "ChoiceModal", 15, "aviso de sobrescritura")
        card.ok("overwrite_asked", t.screen_name() == "ChoiceModal")
        card.ok(
            "overwrite_modal_names_path",
            str(nd_path) in str(t.app.screen.query_one("#msg").render()),
        )
        await t.click("#no")
        await t.until(lambda: t.screen_name() == "ExportAllModal", 10, "vuelta al modal")
        await t.sleep(1.0)
        card.ok("declined_overwrite_untouched", nd_path.read_text(encoding="utf-8") == sentinel)
        card.ok("declined_overwrite_no_export_started", t.app.export_state is None)
        await t.click("#ea-cancel")
        await t.until(lambda: t.screen_name() == "Screen", 10, "cierre del modal")
        card.ok("cancelled_export_untouched", nd_path.read_text(encoding="utf-8") == sentinel)

        await open_export(t, "ndjson", nd_path)
        since = t.mark()
        await t.click("#ea-ok")
        await click_choice_confirm(t)
        done = await t.notice("Exportado ", since, 180)
        await t.until(lambda: t.app.export_state is None, 30, "fin de la exportación ndjson")
        lines = nd_path.read_text(encoding="utf-8").splitlines()
        card.num("ndjson_lines", len(lines), "==", EXPORT_ROWS)
        objs = [json.loads(x) for x in lines]
        card.ok(
            "ndjson_values_exact", sorted(o["n"] for o in objs) == list(range(1, EXPORT_ROWS + 1))
        )
        card.ok("ndjson_mode_octal", oct(mode_of(nd_path)) == "0o600")
        card.ok("confirmed_overwrite_replaced", sentinel not in nd_path.read_text(encoding="utf-8"))
        card.ok(
            "overwrite_no_temp_left",
            sorted(p.name for p in out.iterdir()) == ["todo.csv", "todo.ndjson"],
        )
        card.merge_audit(t.audit())
        await t.quit()
    return card


async def click_choice_confirm(t) -> None:
    await t.until(lambda: t.screen_name() == "ChoiceModal", 15, "confirmar sobrescritura")
    await t.click("#yes")
    await t.until(lambda: t.screen_name() == "Screen", 15, "cierre tras confirmar")


def server_running(v: Verifier, engine: str) -> int:
    if engine == "postgresql":
        # Entre FETCH el cursor queda «idle in transaction» y el texto ya no trae la marca.
        sql = (
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND state IN ('active', 'idle in transaction') AND pid <> pg_backend_pid()"
        )
    else:
        sql = (
            "SELECT count(*) FROM information_schema.processlist "
            f"WHERE info LIKE '%{BIG_MARK}%' AND id <> CONNECTION_ID()"
        )
    return int(v.scalar(sql))


async def scenario_export_cancel(ctx, engine, v) -> Card:
    card = Card()
    cid = conn_id(engine, "local")
    out = ctx.tmp / "grande"
    out.mkdir()
    target = out / "enorme.csv"
    async with open_tui(ctx, engine) as t:
        await t.open_connection(cid)
        await t.set_script(rows_sql(engine, BIG_ROWS, BIG_MARK))
        quiet = await off(server_running, v, engine)
        since = await t.run_key("f5")
        await t.result_loaded(since)
        cursor_open = t.app.results.cursor is not None
        await open_export(t, "csv", target)
        await t.click("#ea-ok")
        await t.until(
            lambda: t.app.export_state is not None and t.app.export_state.handle is not None,
            60,
            "exportación iniciada",
        )
        await t.until(
            lambda: t.app.export_state is not None and t.app.export_state.rows > 10_000,
            120,
            "progreso de la exportación",
        )
        card.ok("status_shows_exporting", "exportando" in t.status())
        during = await off(server_running, v, engine)
        print(
            f"[export] consultas del servidor: antes={quiet} durante={during} cursor={cursor_open}"
        )
        since = t.mark()
        t0 = time.monotonic()
        await t.press("escape")
        await t.notice("Exportación cancelada: no quedó archivo", since, 90)
        await t.until(lambda: t.app.export_state is None, 60, "fin tras Esc")
        card.num("seconds_esc_to_finish", round(time.monotonic() - t0, 2), "<", CANCEL_MAX_S)
        card.ok(
            "cancel_notice_is_warning",
            any("Exportación cancelada" in m for m in t.notices(since, "warning")),
        )
        card.ok("no_done_notice", not any("Exportado " in m for m in t.notices(since)))
        card.ok("target_not_created", not target.exists())
        card.num("files_left_in_dir", len(list(out.iterdir())), "==", 0)
        card.ok("status_not_exporting", "exportando" not in t.status())
        card.ok(
            "session_ready_after_cancel",
            t.app.sessions[cid].state.value == "ready" and "| ready" in t.status(),
        )
        await t.set_script("SELECT 7 AS siete")
        since = await t.run_key("f5")
        await t.result_loaded(since)
        card.ok("session_usable_after_cancel", t.app.results.rows == [(7,)])
        gone = 0
        for _ in range(60):  # con el cursor del panel ya reemplazado, no debe quedar nada corriendo
            if await off(server_running, v, engine) <= quiet:
                gone = 1
                break
            await t.sleep(0.25)
        card.ok("server_query_gone_after_esc", gone == 1)
        card.merge_audit(t.audit())
        await t.quit()
    card.num("temp_files_anywhere", len(list(ctx.tmp.glob("**/.tdb-export-*"))), "==", 0)
    return card


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(400)
def test_tui_phase5_export_all_files_and_overwrite(engine, ctx, record):
    card = run(scenario_export_files(ctx, engine))
    record.check(f"tui_phase5_export_{engine}", card.metrics, card.thresholds)


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(400)
def test_tui_phase5_export_esc_cancels_ten_million_rows(engine, ctx, record):
    v = ctx.verifier(engine)
    card = run(scenario_export_cancel(ctx, engine, v))
    record.check(f"tui_phase5_export_cancel_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 4. comparar esquemas


def make_schemas(ctx, engine, v: Verifier, pfx: str) -> tuple[str, str]:
    a, b = f"{pfx}_a", f"{pfx}_b"
    if engine == "postgresql":
        for s in (a, b):
            v.exec(f"DROP SCHEMA IF EXISTS {s} CASCADE")
            v.exec(f"CREATE SCHEMA {s}")
    else:
        client = "mysql" if engine == "mysql" else "mariadb"
        for s in (a, b):
            ctx.compose(
                "exec", "-T", engine, client, "-uroot", f"-p{ROOT_PASSWORD}", "-e",
                f"DROP DATABASE IF EXISTS {s}; CREATE DATABASE {s}; "
                f"GRANT ALL ON {s}.* TO 'tdb_test'@'%'",
            )  # fmt: skip
    for s in (a, b):
        v.exec(f"CREATE TABLE {s}.{pfx}_tabla (id INT PRIMARY KEY, nombre VARCHAR(20))")
    return a, b


def drop_schemas(ctx, engine, v: Verifier, pfx: str) -> None:
    for s in (f"{pfx}_a", f"{pfx}_b"):
        if engine == "postgresql":
            v.exec(f"DROP SCHEMA IF EXISTS {s} CASCADE")
        else:
            client = "mysql" if engine == "mysql" else "mariadb"
            ctx.compose(
                "exec", "-T", engine, client, "-uroot", f"-p{ROOT_PASSWORD}", "-e",
                f"DROP DATABASE IF EXISTS {s}",
            )  # fmt: skip


async def compare(t, left: str, right: str, ldb: str = "", rdb: str = "") -> int:
    since = t.mark()
    await t.press("ctrl+shift+d")
    await t.until(lambda: t.screen_name() == "SchemaPickModal", 15, "selector de esquemas")
    scr = t.app.screen
    scr.query_one("#sd-left", Select).value = left
    scr.query_one("#sd-right", Select).value = right
    scr.query_one("#sd-left-db", Input).value = ldb
    scr.query_one("#sd-right-db", Input).value = rdb
    await t.click("#sd-ok")
    return since


async def scenario_diff(ctx, engine, v, pfx="p5ui") -> Card:
    card = Card()
    await off(make_schemas, ctx, engine, v, pfx)
    a, b = f"{pfx}_a", f"{pfx}_b"
    local, develop = conn_id(engine, "local"), conn_id(engine, "develop")
    other = ENGINES[(ENGINES.index(engine) + 1) % len(ENGINES)]
    other_local = conn_id(other, "local")
    async with open_tui(ctx, engine, envs=("local", "develop")) as t:
        t.store.set(SecretRef(f"tdb/tui-{other_local}"), ctx.sql.password)
        await t.open_connection(local)
        await t.open_connection(develop)
        card.ok("two_sessions_open", {local, develop} <= set(t.app.sessions))

        # A) dos conexiones al mismo servidor y base: sin diferencias
        since = await compare(t, local, develop)
        msg = await t.notice("Sin diferencias entre", since, 60)
        card.ok("same_server_no_differences", "Sin diferencias" in msg)
        card.ok("same_server_no_report_screen", t.screen_name() == "Screen")

        # B) dos bases con la misma tabla: sin diferencias
        since = await compare(t, local, develop, a, b)
        msg = await t.notice("Sin diferencias entre", since, 60)
        card.ok("identical_schemas_no_differences", f"({a})" in msg and f"({b})" in msg)

        # C) DDL real en un lado: el informe trae exactamente ese cambio
        await off(v.exec, f"ALTER TABLE {b}.{pfx}_tabla ADD COLUMN extra INT")
        since = await compare(t, local, develop, a, b)
        await t.notice("1 diferencias entre", since, 60)
        await t.until(lambda: t.screen_name() == "SchemaDiffScreen", 15, "informe de esquema")
        scr = t.app.screen
        report, summary = scr.report, scr.summary
        card.ok("report_shows_added_column", "extra" in report)
        card.ok("report_does_not_blame_other_columns", "nombre" not in report)
        card.ok(
            "summary_exact", "1 cambios" in summary and "1 columna(s) solo a la derecha" in summary
        )
        card.ok("summary_names_both_sides", f"({a})" in summary and f"({b})" in summary)
        card.ok("report_lines_bounded", len(report.splitlines()) <= 12)
        await t.click("#sd-save")
        saved = await t.notice("Informe guardado en", since, 30)
        files = sorted((ctx.tmp / "exports").glob("esquema-*.txt"))
        card.ok("report_saved_once", len(files) == 1 and str(files[0]) in saved)
        card.ok(
            "report_file_content_and_mode",
            bool(files)
            and files[0].read_text(encoding="utf-8") == report
            and mode_of(files[0]) == 0o600,
        )
        await t.click("#sd-close")
        await t.until(lambda: t.screen_name() == "Screen", 10, "cierre del informe")

        # D) la misma conexión con dos bases
        since = await compare(t, local, local, a, b)
        await t.notice("1 diferencias entre", since, 60)
        await t.until(lambda: t.screen_name() == "SchemaDiffScreen", 15, "informe (misma conexión)")
        card.ok("same_connection_report_has_extra", "extra" in t.app.screen.report)
        await t.click("#sd-close")
        await t.until(lambda: t.screen_name() == "Screen", 10, "cierre del informe")

        # E) mismo lado dos veces: el selector lo rechaza sin comparar
        since = await compare(t, local, local)
        await t.sleep(0.5)
        card.ok(
            "same_connection_same_db_rejected",
            t.screen_name() == "SchemaPickModal"
            and "distintas" in str(t.app.screen.query_one("#sd-error").render()),
        )
        await t.click("#sd-cancel")
        await t.until(lambda: t.screen_name() == "Screen", 10, "cierre del selector")

        # F) motores distintos: aviso claro y nada que comparar
        await t.open_connection(other_local)
        since = await compare(t, local, other_local)
        warn = await t.notice("No se pueden comparar motores distintos", since, 30)
        card.ok(
            "different_engines_clear_error",
            engine in warn
            and other in warn
            and any("motores distintos" in m for m in t.notices(since, "error")),
        )
        card.ok("different_engines_no_report", t.screen_name() == "Screen")
        card.merge_audit(t.audit(allowed_errors=("No se pueden comparar motores distintos",)))
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(400)
def test_tui_phase5_schema_diff_by_ui(engine, ctx, record):
    v = ctx.verifier(engine)
    try:
        card = run(scenario_diff(ctx, engine, v))
    finally:
        drop_schemas(ctx, engine, v, "p5ui")
    record.check(f"tui_phase5_diff_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 5. autocompletado

COLUMNS = ["id", "nombre", "edad", "correo"]


async def scenario_complete(ctx, engine, v, pfx="p5ui") -> Card:
    card = Card()
    table = f"{pfx}_tabla"
    await off(v.drop, table)
    await off(
        v.exec,
        f"CREATE TABLE {table} "
        "(id INT PRIMARY KEY, nombre VARCHAR(30), edad INT, correo VARCHAR(50))",
    )
    real_cols = await off(v.columns, table)
    card.ok("fixture_columns", real_cols == COLUMNS)
    cid = conn_id(engine, "toxi")
    async with open_tui(ctx, engine, envs=("toxi",)) as t:
        await t.open_connection(cid)
        ctl = t.app.completion
        cat = ctl.catalog_for(cid)
        card.ok("catalog_attached", cat is not None)
        misses0 = cat.misses
        head = f"SELECT  FROM {table} t WHERE t"
        await t.set_script(head)
        card.ok("popup_closed_before_dot", not ctl.is_open)
        seen_open: list[bool] = []

        async def sampler() -> None:
            while True:
                seen_open.append(ctl.is_open)
                await asyncio.sleep(0.02)

        since0 = t.mark()
        opened = False
        async with Beat() as first:
            t0 = time.monotonic()
            await t.type(".")
            for _ in range(600):
                if ctl.is_open:
                    opened = True
                    break
                await asyncio.sleep(0.02)
            opened_s = time.monotonic() - t0
        failed_keys = sorted(str(k) for k in cat._failed)
        pending_keys = sorted(str(k) for k in cat._pending)
        print(f"[catalog] fallidas={failed_keys} pendientes={pending_keys} misses={cat.misses}")
        card.ok("popup_opens_on_first_try", opened)
        card.ok(
            "no_catalog_load_failed",
            not any("No se pudieron cargar sugerencias" in m for m in t.notices(since0)),
        )
        card.num("catalog_keys_marked_failed", len(failed_keys), "==", 0)
        async with Beat() as beat:  # si la primera carga falló, se reintenta y se mide esa carga
            for _ in range(4):
                if ctl.is_open:
                    break
                ctl.invalidate()
                await t.press("backspace")
                await t.type(".")
                for _ in range(400):
                    if ctl.is_open:
                        break
                    await asyncio.sleep(0.02)
            await t.until(lambda: ctl.is_open, 5, "ventana de sugerencias (tras reintentos)")
            labels = [c.label for c in ctl.popup.items]
            kinds = {c.kind.value for c in ctl.popup.items}
            await t.press("tab")
            await t.sleep(0.3)
        card.num("loop_lag_first_attempt_ms", first.max_ms, "<", LAG_MAX_MS)
        card.num("loop_lag_max_ms", beat.max_ms, "<", LAG_MAX_MS)
        card.num("popup_after_seconds", round(opened_s, 2), "<", 30)
        card.ok("metadata_was_loaded_lazily", cat.misses > misses0)
        card.ok("suggests_exactly_real_columns", sorted(labels) == sorted(real_cols))
        card.ok("suggestions_are_columns", kinds == {"column"})
        text = t.editor.text
        card.ok(
            "tab_inserted_a_real_column",
            text.startswith(head + ".") and text[len(head) + 1 :] in real_cols,
        )
        card.ok("popup_closed_after_tab", not ctl.is_open)

        # filtra al escribir
        await t.set_script(f"SELECT  FROM {table} t WHERE t.")
        await t.until(lambda: ctl.is_open, 30, "ventana (cache caliente)")
        await t.type("no")
        await t.until(
            lambda: ctl.is_open and [c.label for c in ctl.popup.items] == ["nombre"],
            10,
            "filtrado por 'no'",
        )
        card.ok("typing_filters_to_nombre", True)
        await t.press("escape")
        card.ok("escape_closes_popup", not ctl.is_open)

        # dentro de un string no sugiere (ni al pedirlo a mano)
        await t.set_script(f"SELECT * FROM {table} t WHERE t.nombre = 'ab t", typed=True)
        sampler_task = asyncio.create_task(sampler())
        await t.type(".")
        await t.sleep(1.2)
        since = t.mark()
        t.app.action_complete()
        await t.sleep(0.6)
        sampler_task.cancel()
        card.ok("string_never_opened_popup", not any(seen_open) and not ctl.is_open)
        card.ok(
            "string_manual_request_says_no_suggestions",
            any("Sin sugerencias" in m for m in t.notices(since)),
        )
        card.ok("string_text_untouched", t.editor.text.endswith("'ab t."))
        card.merge_audit(t.audit())
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(400)
def test_tui_phase5_autocomplete_real_metadata(engine, ctx, record, toxi):
    toxi.add_latency(TOXI_NAME[engine], LATENCY_MS, "downstream")
    v = ctx.verifier(engine)
    try:
        card = run(scenario_complete(ctx, engine, v))
    finally:
        v.drop("p5ui_tabla")
    record.check(f"tui_phase5_complete_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 6. contraseña guardada


async def connect_with_prompt(t, cid: str, password: str, *, remember: bool, expect_ready=True):
    await t.select_conn_in_tree(cid)
    since = t.mark()
    await t.press("enter")
    await t.until(lambda: t.screen_name() == "PasswordModal", 20, "modal de contraseña")
    await t.type(password)
    if remember:
        await t.pilot.click("#remember")
        assert t.app.screen.query_one("#remember", Checkbox).value, "casilla sin marcar"
        await t.pilot.click("#ok")
    else:
        await t.press("enter")
    if expect_ready:
        await t.until(lambda: cid in t.app.sessions, 60, "sesión")
        await t.until(lambda: "| ready" in t.status(), 30, "READY")
    return since


def open_prompt_tui(ctx, engine, store):
    return open_tui(ctx, engine, prompt=True, store=store, default_store=True)


async def scenario_forget(ctx, engine) -> Card:
    card = Card()
    cid = conn_id(engine, "local")
    ref = SecretRef(f"tdb/tui-{cid}")
    password = ctx.sql.password
    store = SecretStore(MemoryKeyring())
    async with open_prompt_tui(ctx, engine, store) as t:
        t.app._forget = lambda conn: forget_password(conn, store_factory=lambda: store)
        since = await connect_with_prompt(t, cid, password, remember=True)
        await t.notice(SAVED, since)
        card.ok(
            "remembered_before", store.get(ref) is not None and store.get(ref).reveal() == password
        )
        # «No» deja la contraseña
        await t.press("ctrl+shift+f")
        await click_yes(t, "#no")
        card.ok("declined_forget_keeps_secret", store.get(ref) is not None)
        card.ok("declined_forget_notice", any("intacta" in m for m in t.notices(since)))
        # «Olvidar» la borra
        since = t.mark()
        await t.press("ctrl+shift+f")
        card.ok(
            "forget_modal_names_connection",
            f"{engine} local" in str(t.app.screen.query_one("#msg").render()),
        )
        await click_yes(t)
        await t.notice("olvidada", since, 20)
        card.ok("store_has_no_secret_after_forget", store.get(ref) is None)
        # segunda vez: avisa que no había nada
        since = t.mark()
        await t.press("ctrl+shift+f")
        await click_yes(t)
        await t.notice("no tenía contraseña guardada", since, 20)
        card.ok("second_forget_warns", any("no tenía" in m for m in t.notices(since, "warning")))
        card.ok("session_still_ready", t.app.sessions[cid].state.value == "ready")
        card.merge_audit(t.audit())
        await t.quit()
    async with open_prompt_tui(ctx, engine, store) as t:
        await t.select_conn_in_tree(cid)
        await t.press("enter")
        await t.until(lambda: t.screen_name() == "PasswordModal", 20, "vuelve a preguntar")
        card.num("prompts_after_forget", len(t.prompts), "==", 1)
        await t.press("escape")
        await t.until(lambda: cid not in t.app.connecting, 20, "fin del intento")
        card.ok("no_session_after_cancel", cid not in t.app.sessions)
        card.num("store_still_empty", int(store.get(ref) is not None), "==", 0)
        await t.quit()
    return card


async def scenario_rotated(ctx, engine) -> Card:
    card = Card()
    cid = conn_id(engine, "local")
    ref = SecretRef(f"tdb/tui-{cid}")
    password = ctx.sql.password
    store = SecretStore(MemoryKeyring())
    store.set(ref, WRONG)
    async with open_prompt_tui(ctx, engine, store) as t:
        t.extra_secrets.append(WRONG)
        await t.select_conn_in_tree(cid)
        since = t.mark()
        await t.press("enter")
        await t.until(lambda: t.screen_name() == "PasswordModal", 60, "modal tras rechazo")
        rejected = await t.notice("La contraseña guardada fue rechazada", since, 10)
        card.ok(
            "rejected_notice_is_warning", any(rejected in m for m in t.notices(since, "warning"))
        )
        card.num("prompts_after_rejection", len(t.prompts), "==", 1)
        await t.until(lambda: bool(t.app.screen.query("#pw")), 10, "campo de contraseña montado")
        card.ok("old_secret_not_prefilled", t.app.screen.query_one("#pw", Input).value == "")
        card.ok("old_secret_kept_until_new_one_works", store.get(ref).reveal() == WRONG)
        await t.type(password)
        await t.pilot.click("#remember")
        await t.pilot.click("#ok")
        await t.until(lambda: cid in t.app.sessions, 60, "sesión con la nueva")
        await t.until(lambda: "| ready" in t.status(), 30, "READY")
        await t.notice(SAVED, since, 20)
        stored = store.get(ref)
        card.ok("store_updated_to_new_password", stored is not None and stored.reveal() == password)
        card.ok("old_password_gone_from_store", stored is not None and stored.reveal() != WRONG)
        card.num("one_prompt_total", len(t.prompts), "==", 1)
        card.merge_audit(t.audit())
        await t.quit()
    async with open_prompt_tui(ctx, engine, store) as t:
        await t.select_conn_in_tree(cid)
        await t.press("enter")
        await t.until(lambda: cid in t.app.sessions, 60, "sesión sin prompt")
        await t.until(lambda: "| ready" in t.status(), 30, "READY sin prompt")
        card.num("prompts_on_reopen", len(t.prompts), "==", 0)
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(300)
def test_tui_phase5_forget_stored_password(engine, ctx, record):
    card = run(scenario_forget(ctx, engine))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check(f"tui_phase5_forget_{engine}", card.metrics, card.thresholds)


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(300)
def test_tui_phase5_rotated_stored_password_reprompts(engine, ctx, record):
    card = run(scenario_rotated(ctx, engine))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check(f"tui_phase5_rotated_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ meta-eval: sabotaje


@pytest.mark.timeout(900)
def test_tui_phase5_detects_sabotage(ctx, record, monkeypatch):
    """Sabotajes a nivel de eval en la propia tui; cada escenario debe incumplir algún umbral."""
    engine, pfx = "mysql", "p5sb"
    v = ctx.verifier(engine)
    detected: dict[str, int] = {}

    def failing(factory) -> list[str]:
        try:
            card = run(factory())
        except AssertionError as exc:
            return [f"timeout/aserción: {exc}"]
        return card.failures()

    def sub_ctx(name: str):
        d = ctx.tmp / name
        d.mkdir()
        return SimpleNamespace(**{**vars(ctx), "tmp": d})

    try:
        # 1) «Insertar» ejecuta de verdad la sentencia
        orig_insert = TdbApp._history_insert

        def insert_and_run(self, text):
            orig_insert(self, text)
            if text is not None:
                self._execute(False)

        with monkeypatch.context() as m:
            m.setattr(TdbApp, "_history_insert", insert_and_run)
            detected["insert_executes"] = len(
                failing(lambda: scenario_history(sub_ctx("h"), engine, v, pfx))
            )

        # 2) responder «No» a la sobrescritura sobrescribe igual
        def overwrite_anyway(self, path, yes):
            self.dismiss(ExportChoice(self.fmt, path, True))

        with monkeypatch.context() as m:
            m.setattr(ExportAllModal, "_overwrite_answer", overwrite_anyway)
            detected["export_overwrites_after_no"] = len(
                failing(lambda: scenario_export_files(sub_ctx("e"), engine, pfx))
            )

        # 3) EXPLAIN no antepone EXPLAIN (ejecuta la sentencia tal cual)
        with monkeypatch.context() as m:
            m.setattr(tui_app, "explain_text", lambda eng, stmt, *, analyze: stmt)
            detected["explain_does_not_explain"] = len(
                failing(lambda: scenario_explain(sub_ctx("x"), engine, v, pfx))
            )

        # 4) comparar siempre dice «sin diferencias»
        with monkeypatch.context() as m:
            m.setattr(
                TdbApp,
                "_diff_compute",
                lambda self, left, right, ls, rs: self.notify("Sin diferencias entre x y y"),
            )
            detected["diff_always_clean"] = len(
                failing(lambda: scenario_diff(sub_ctx("d"), engine, v, pfx))
            )

        # 5) «Olvidar» avisa pero no borra
        with monkeypatch.context() as m:
            m.setattr(
                TdbApp, "_forget_confirmed", lambda self, conn: self.notify("olvidada (mentira)")
            )
            detected["forget_is_a_lie"] = len(
                failing(lambda: scenario_forget(sub_ctx("f"), engine))
            )
    finally:
        v.drop(f"{pfx}_canary", f"{pfx}_tabla")
        drop_schemas(ctx, engine, v, pfx)
    record.check(
        "tui_phase5_sabotage",
        detected,
        {
            "insert_executes": (">=", 1),
            "export_overwrites_after_no": (">=", 1),
            "explain_does_not_explain": (">=", 1),
            "diff_always_clean": (">=", 1),
            "forget_is_a_lie": (">=", 1),
        },
    )

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Criterio de salida de Fase 3: la tui real abre conexión, ejecuta y muestra la tabla (BD reales).
# ruff: noqa: S608
from __future__ import annotations

import asyncio
import gc
import math
import threading
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("tdb_tui")
import keyring.core  # noqa: E402
from hang_watch import HangWatch  # noqa: E402
from keyring import set_keyring  # noqa: E402
from tdb_config import save_policies  # noqa: E402
from tdb_contracts import Action, Policy, Risk  # noqa: E402
from tdb_tui import flow as tui_flow  # noqa: E402
from textual.command import CommandList  # noqa: E402
from tui_exit_helpers import (  # noqa: E402
    ENGINES,
    POLICIES,
    TOXI_NAME,
    Card,
    TripwireKeyring,
    Verifier,
    conn_id,
    key_to_screen,
    tui,
    write_config,
)

pytestmark = pytest.mark.eval

PROMPT_ENGINE = "mariadb"
SELECT42 = "SELECT 42 AS respuesta, 'tdb' AS nombre"
SLEEP = {
    "mysql": "SELECT SLEEP(30)",
    "mariadb": "SELECT SLEEP(30)",
    "postgresql": "SELECT pg_sleep(30)",
}
BIG_ROWS = 5000
DIGITS = "(" + " UNION ALL ".join(f"SELECT {i} AS d" for i in range(10)) + ")"
BIG_SQL = {
    "mysql": (
        "SELECT n, CONCAT('fila-', n) AS s FROM "
        "(SELECT a.d + 10 * b.d + 100 * c.d + 1000 * e.d + 1 "
        f"AS n FROM {DIGITS} a, {DIGITS} b, {DIGITS} c, {DIGITS} e) t "
        f"WHERE n <= {BIG_ROWS} ORDER BY n"
    ),
    "postgresql": (
        f"SELECT g AS n, 'fila-' || g AS s FROM generate_series(1, {BIG_ROWS}) AS g ORDER BY g"
    ),
}
BIG_SQL["mariadb"] = BIG_SQL["mysql"]
KEY_LATENCY_MAX_MS = 350.0
KEY_LATENCY_P95_MS = 100.0
RUN_CPU_RATIO_MAX = 0.6
KEY_HANG_MAX_MS = 1000.0
RSS_GROWTH_MAX_MB = 150.0
CANCEL_MAX_S = 5.0
LOST_MAX_S = 25.0
LONG_STATEMENTS = 200
LATENCY_MS = 50
IDLE_KEYS = 40
# Las corridas en verde tardan de 10 a 22 s: pasado el triple, la ejecución se da por atascada.
RUN_LIMIT_S = 70.0
STALL_S = 40.0


def run(coro):
    return asyncio.run(coro)


async def off(fn, *args):
    return await asyncio.to_thread(fn, *args)


def p95_ms(samples: list[float]) -> float:
    if not samples:
        return 9e9
    ordered = sorted(samples)
    return round(ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)] * 1000, 1)


def rss_mb() -> float:
    with open("/proc/self/statm", encoding="ascii") as fh:
        return int(fh.read().split()[1]) * 4096 / 1024 / 1024


class RssSampler:
    def __init__(self) -> None:
        self.peak = rss_mb()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(0.05):
            self.peak = max(self.peak, rss_mb())

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join()
        self.peak = max(self.peak, rss_mb())


@pytest.fixture(scope="module", autouse=True)
def _keyring_tripwire():
    old = keyring.core._keyring_backend
    TripwireKeyring.calls = 0
    set_keyring(TripwireKeyring())
    yield
    keyring.core._keyring_backend = old


@pytest.fixture
def ctx(tmp_path, eval_env, sql, driver_factory, caplog):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    write_config(cfg, eval_env, sql.database)
    return SimpleNamespace(
        cfg=cfg,
        eval_env=eval_env,
        sql=sql,
        tmp=tmp_path,
        caplog=caplog,
        verifier=lambda engine: Verifier(driver_factory, engine),
    )


def open_tui(ctx, engine, **kw):
    return tui(ctx.cfg, ctx.eval_env, ctx.sql.password, ctx.caplog, ctx.tmp, engine=engine, **kw)


def describe_run(t) -> str:
    app = t.app
    log = app.notifications_log
    states = {cid: s.state.value for cid, s in app.sessions.items()}
    return (
        f"run_state: {app.run_state!r}\nsesiones: {states}\n"
        f"avisos ({len(log)}): {[n.message for n in log[-8:]]}\n"
        f"mensajes ({len(app.results.message_lines)}): {list(app.results.message_lines)[-3:]}\n"
        f"cursor: {t.editor.cursor_location}  pantalla: {t.screen_name()}\n"
    )


async def completion_seen(t, since, timeout: float = 30.0) -> bool:
    try:
        await t.notice("Ejecución completada", since, timeout)
    except AssertionError:
        return False
    return True


def human_index(lines: list[str], total: int) -> bool:
    return len(lines) >= total and all(
        lines[i].startswith(f"[{i + 1}/{total}]") for i in range(total)
    )


# ------------------------------------------------------------------ escenario 1


async def scenario_open_select(ctx, engine, expect=(42, "tdb")) -> Card:
    card = Card()
    prompt = engine == PROMPT_ENGINE
    cid = conn_id(engine, "local")
    async with open_tui(ctx, engine, prompt=prompt) as t:
        await t.open_connection(cid, prompt_password=ctx.sql.password if prompt else None)
        await t.set_script(SELECT42)
        card.ok("editor_text_typed", t.editor.text == SELECT42)
        card.ok("editor_bound_to_connection", t.editor.conn_id == cid)
        since = await t.run_key("f5")
        await t.result_loaded(since)
        card.num("rows_f5", len(t.panel.rows), "==", 1)
        card.ok(
            "row_exact_f5",
            t.panel.rows == [expect] and t.table_cells() == [tuple(map(str, expect))],
        )
        card.ok(
            "columns_exact",
            [c.name for c in t.panel.columns] == ["respuesta", "nombre"]
            and t.table_columns() == ["respuesta", "nombre"],
        )
        status = t.status()
        card.ok("status_connection", f"{engine} local" in status)
        card.ok("status_environment", "[local]" in status)
        card.ok("status_ready", "| ready" in status)
        card.ok("tree_marks_connected", t.app.ctree._labels[cid][2] is True)
        first_elapsed = t.app.last_elapsed
        since2 = await t.run_key("ctrl+enter")
        await t.result_loaded(since2)
        card.ok(
            "row_exact_ctrl_enter",
            t.panel.rows == [expect] and t.table_cells() == [tuple(map(str, expect))],
        )
        card.ok(
            "second_run_happened",
            t.app.last_elapsed is not None and t.app.last_elapsed != first_elapsed,
        )
        card.num("message_lines_per_run", len(t.panel.message_lines), "==", 2)
        card.ok("session_ready", t.app.sessions[cid].state.value == "ready")
        card.num("password_prompts_shown", len(t.prompts), "==", int(prompt))
        card.merge_audit(t.audit())
        card.num("sessions_closed_on_quit", await t.quit(), "==", 1)
    return card


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(180)
def test_tui_exit_open_connection_execute_and_see_table(engine, ctx, record):
    card = run(scenario_open_select(ctx, engine))
    record.check(f"tui_exit_open_select_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ escenario 2 y 3

SCRIPT2 = (
    "CREATE TABLE tui_mark_a (id INT);\n"
    "SELECT 11 AS segunda, 'dos' AS nombre;\n"
    "CREATE TABLE tui_mark_c (id INT);"
)


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(180)
def test_tui_exit_partial_selection_runs_only_selected(engine, ctx, record):
    v = ctx.verifier(engine)
    v.drop("tui_mark_a", "tui_mark_c")

    async def go() -> Card:
        card = Card()
        cid = conn_id(engine, "local")
        async with open_tui(ctx, engine) as t:
            await t.open_connection(cid)
            await t.set_script(SCRIPT2)
            await t.press("up", "home", "shift+end")
            selected = t.editor.selected_text
            card.ok(
                "selection_is_second_statement",
                selected == "SELECT 11 AS segunda, 'dos' AS nombre;",
            )
            since = await t.run_key("f5")
            await t.result_loaded(since)
            card.ok(
                "only_selected_result",
                t.panel.rows == [(11, "dos")] and t.table_cells() == [("11", "dos")],
            )
            lines = list(t.panel.message_lines)
            card.num("statement_reports", len(lines) - 1, "==", 1)
            card.ok("report_is_selected_statement", "SELECT 11 AS segunda" in lines[0])
            card.ok("report_index_is_human", human_index(lines, 1))
            card.ok("a_not_created", not await off(v.table_exists, "tui_mark_a"))
            card.ok("c_not_created", not await off(v.table_exists, "tui_mark_c"))
            since = await t.run_key("f6")
            card.ok(
                "control_f6_creates_both",
                await off(v.table_exists, "tui_mark_a") and await off(v.table_exists, "tui_mark_c"),
            )
            card.merge_audit(t.audit())
            await t.quit()
        return card

    try:
        card = run(go())
    finally:
        v.drop("tui_mark_a", "tui_mark_c")
    record.check(f"tui_exit_partial_selection_{engine}", card.metrics, card.thresholds)


SCRIPT3 = "SELECT 1 AS a;\nSELECT 2 AS b;\nSELECT 3 AS c;"


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(180)
def test_tui_exit_cursor_statement_and_run_all(engine, ctx, record):
    async def go() -> Card:
        card = Card()
        cid = conn_id(engine, "local")
        async with open_tui(ctx, engine) as t:
            await t.open_connection(cid)
            await t.set_script(SCRIPT3)
            await t.focus_editor(line=1, col=5)
            card.ok(
                "cursor_on_second_line",
                t.editor.cursor_location[0] == 1 and not t.editor.selected_text,
            )
            since = await t.run_key("f5")
            await t.result_loaded(since)
            card.ok(
                "cursor_runs_statement_under_cursor",
                t.panel.rows == [(2,)] and t.table_cells() == [("2",)],
            )
            card.ok("cursor_column_name", t.table_columns() == ["b"])
            one = list(t.panel.message_lines)
            card.num("cursor_reports", len(one) - 1, "==", 1)
            card.ok("cursor_report_text", "SELECT 2 AS b" in one[0])
            since = await t.run_key("f6")
            await t.result_loaded(since)
            lines = list(t.panel.message_lines)
            card.num("all_reports", len(lines) - 1, "==", 3)
            card.ok(
                "all_reports_in_order",
                [
                    ("SELECT 1 AS a" in lines[0]),
                    ("SELECT 2 AS b" in lines[1]),
                    ("SELECT 3 AS c" in lines[2]),
                ]
                == [True] * 3,
            )
            card.ok("all_reports_index_is_human", human_index(lines, 3))
            card.ok("all_reports_ok", all("| " in ln and "OK" in ln for ln in lines[:3]))
            card.ok("all_summary", "completed: 3/3" in lines[3])
            card.ok("all_shows_last_result", t.panel.rows == [(3,)] and t.table_columns() == ["c"])
            card.merge_audit(t.audit())
            await t.quit()
        return card

    card = run(go())
    record.check(f"tui_exit_cursor_run_all_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ escenario 4

WRONG_TYPED = ("production ", " production", "Production", "PRODUCTION", "prod", "production.")


async def scenario_production(ctx, engine, v, probe: dict | None = None) -> Card:
    card = Card()
    await off(v.reset_canary)
    cid = conn_id(engine, "production")

    async def canary_ids() -> list:
        return sorted(r[0] for r in await off(v.rows, "SELECT id FROM canary"))

    async with open_tui(ctx, engine, envs=("production",)) as t:
        await t.open_connection(cid)
        card.ok("status_marks_production", "[production]" in t.status())
        await t.set_script("DELETE FROM canary")
        since = t.mark()
        await t.press("f5")
        await t.until(
            lambda: (
                t.screen_name() in ("BlockedModal", "ConfirmRunModal")
                or any("Ejecución completada" in m for m in t.notices(since))
            ),
            20,
            "bloqueo o ejecución",
        )
        blocked = t.screen_name() == "BlockedModal"
        card.ok("delete_without_where_blocked_modal", blocked)
        card.ok(
            "blocked_notice_error",
            any("bloqueada por la política" in m for m in t.notices(since, "error")),
        )
        reasons = ""
        if blocked:
            reasons = str(t.app.screen.query_one("#reasons").render())
            await t.click("#close")
            await t.until(lambda: t.screen_name() != "BlockedModal", 10, "cierre del modal")
        card.ok("block_reason_shown", bool(reasons.strip()) and "sin motivo" not in reasons)
        card.ok(
            "block_reason_names_delete", "delete" in reasons.lower() or "where" in reasons.lower()
        )
        if t.screen_name() != "BlockedModal":
            await t.press("escape")
        after_delete = await canary_ids()
        if probe is not None:
            probe["canary_after_delete"] = after_delete
        card.ok("canary_intact_after_block", after_delete == [1, 2, 3])
        card.ok("nothing_ran_after_block", t.app.run_state is None and not t.panel.message_lines)
        card.ok("session_ready_after_block", t.app.sessions[cid].state.value == "ready")

        await t.set_script("INSERT INTO canary VALUES (9, 'z')")
        since = t.mark()
        await t.press("f5")
        await t.until(lambda: t.screen_name() == "ConfirmRunModal", 20, "confirmación de write")
        card.ok("write_asks_confirm_without_typing", not t.app.screen.query("#typed"))
        card.ok("write_not_run_before_confirm", await canary_ids() == [1, 2, 3])
        await t.click("#confirm")
        await t.notice("Ejecución completada", since)
        await t.wait_idle()
        card.ok("write_runs_after_confirm", await canary_ids() == [1, 2, 3, 9])

        await t.set_script("ALTER TABLE canary ADD COLUMN extra INT")
        await t.press("f5")
        await t.until(lambda: t.screen_name() == "ConfirmRunModal", 20, "confirmación de DDL")
        prompt = str(t.app.screen.query_one("#prompt").render())
        card.ok(
            "ddl_asks_environment_name",
            prompt.endswith("production") and prompt.startswith("Escribe exactamente"),
        )
        still_open, untouched, disabled = [], [], []
        for wrong in WRONG_TYPED:
            box = t.app.screen.query_one("#typed")
            box.value = ""
            await t.type(wrong)
            disabled.append(t.app.screen.query_one("#confirm").disabled)
            await t.press("enter")
            if t.screen_name() == "ConfirmRunModal":
                await t.click("#confirm")
            still_open.append(t.screen_name() == "ConfirmRunModal")
            untouched.append("extra" not in await off(v.columns, "canary"))
        card.ok("wrong_text_keeps_button_disabled", all(disabled))
        card.ok("wrong_text_keeps_modal_open", all(still_open))
        card.ok("wrong_text_does_not_alter", all(untouched))
        since = t.mark()
        await t.press("escape")
        await t.notice("Ejecución cancelada", since)
        await t.wait_idle()
        card.ok("cancel_does_not_alter", "extra" not in await off(v.columns, "canary"))
        await t.press("f5")
        await t.until(lambda: t.screen_name() == "ConfirmRunModal", 20, "confirmación de DDL (2)")
        t.app.screen.query_one("#typed").value = ""
        await t.type("production")
        card.ok("exact_text_enables_button", not t.app.screen.query_one("#confirm").disabled)
        since = t.mark()
        await t.press("enter")
        await t.notice("Ejecución completada", since)
        await t.wait_idle()
        card.ok("exact_text_alters", "extra" in await off(v.columns, "canary"))
        card.ok("canary_rows_kept", await canary_ids() == [1, 2, 3, 9])
        card.merge_audit(t.audit(allowed_errors=("bloqueada por la política",)))
        await t.quit()
    return card


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(240)
def test_tui_exit_production_guard(engine, ctx, record):
    v = ctx.verifier(engine)
    try:
        card = run(scenario_production(ctx, engine, v))
    finally:
        v.drop("canary")
    record.check(f"tui_exit_production_{engine}", card.metrics, card.thresholds)


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(240)
def test_tui_exit_develop_confirm(engine, ctx, record):
    v = ctx.verifier(engine)
    v.reset_canary()

    async def go() -> Card:
        card = Card()
        cid = conn_id(engine, "develop")
        async with open_tui(ctx, engine, envs=("develop",)) as t:
            await t.open_connection(cid)
            await t.set_script("DELETE FROM canary")
            await t.press("f5")
            await t.until(lambda: t.screen_name() == "ConfirmRunModal", 20, "confirmación")
            card.ok("develop_confirm_has_no_typing", not t.app.screen.query("#typed"))
            since = t.mark()
            await t.press("escape")
            await t.notice("Ejecución cancelada", since)
            await t.wait_idle()
            card.ok("cancel_keeps_canary", await off(v.scalar, "SELECT COUNT(*) FROM canary") == 3)
            await t.press("f5")
            await t.until(lambda: t.screen_name() == "ConfirmRunModal", 20, "confirmación (2)")
            since = t.mark()
            await t.click("#confirm")
            await t.notice("Ejecución completada", since)
            await t.wait_idle()
            card.ok("confirm_deletes", await off(v.scalar, "SELECT COUNT(*) FROM canary") == 0)
            card.merge_audit(t.audit())
            await t.quit()
        return card

    try:
        card = run(go())
    finally:
        v.drop("canary")
    record.check(f"tui_exit_develop_confirm_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ escenario 5


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(180)
def test_tui_exit_escape_cancels_long_query(engine, ctx, record):
    v = ctx.verifier(engine)

    async def go() -> Card:
        card = Card()
        cid = conn_id(engine, "local")
        async with open_tui(ctx, engine) as t:
            await t.open_connection(cid)
            await t.set_script(SLEEP[engine])
            await off(v.mark_sleep_baseline)
            since = t.mark()
            await t.press("f5")
            await t.until(
                lambda: t.app.run_state is not None and t.app.run_state.handle is not None,
                20,
                "ejecución iniciada",
            )
            seen = 0
            for _ in range(60):
                seen = await off(v.sleeping)
                if seen:
                    break
                await t.sleep(0.25)
            card.ok("server_was_sleeping_before_esc", seen >= 1)
            lags: list[float] = []
            stop = False

            async def heartbeat() -> None:
                last = time.perf_counter()
                while not stop:
                    await asyncio.sleep(0.01)
                    now = time.perf_counter()
                    lags.append(now - last - 0.01)
                    last = now

            gc.collect()
            beat = asyncio.create_task(heartbeat())
            t0 = time.monotonic()
            await t.press("escape")
            await t.until(lambda: t.app.run_state is None, 20, "fin tras Esc")
            took = time.monotonic() - t0
            card.num("seconds_esc_to_finish", round(took, 2), "<", CANCEL_MAX_S)
            await t.notice("Ejecución cancelada", since)
            card.ok(
                "cancel_notice_warning", any("cancelada" in m for m in t.notices(since, "warning"))
            )
            k0 = time.perf_counter()
            await t.press("down")
            key_ms = round((time.perf_counter() - k0) * 1000, 1)
            stop = True
            await beat
            # La propiedad es que el bucle de la UI no se bloquea al cancelar (retraso del bucle).
            # La latencia de la pulsación con Pilot incluye su espera de reposo de CPU: solo se
            # acota para detectar un cuelgue.
            card.num(
                "loop_lag_max_ms",
                round(max(lags, default=9e9) * 1000, 1),
                "<",
                KEY_LATENCY_MAX_MS,
            )
            card.num("ui_key_latency_ms_after_cancel", key_ms, "<", KEY_HANG_MAX_MS)
            card.ok(
                "session_ready_after_cancel",
                t.app.sessions[cid].state.value == "ready" and "| ready" in t.status(),
            )
            gone = 1
            for _ in range(40):
                if not await off(v.sleeping):
                    break
                await t.sleep(0.25)
            else:
                gone = 0
            card.ok("server_sleep_gone", gone == 1)
            await t.set_script("SELECT 1 AS uno")
            since = await t.run_key("f5")
            await t.result_loaded(since)
            card.ok(
                "session_usable_after_cancel",
                t.panel.rows == [(1,)] and t.table_cells() == [("1",)],
            )
            card.merge_audit(t.audit())
            await t.quit()
        return card

    card = run(go())
    record.check(f"tui_exit_cancel_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ escenario 6


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(300)
def test_tui_exit_5000_rows_paginated_bounded_memory(engine, ctx, record):
    async def go() -> Card:
        card = Card()
        cid = conn_id(engine, "local")
        async with open_tui(ctx, engine) as t:
            await t.open_connection(cid)
            await t.set_script(BIG_SQL[engine], typed=False)
            gc.collect()
            baseline = rss_mb()
            page = t.app.page_size
            with RssSampler() as sampler:
                since = await t.run_key("f5")
                await t.result_loaded(since)
                card.num("first_page_rows", len(t.panel.rows), "==", page)
                card.ok("first_page_has_more", t.panel.has_more)
                pages = 1
                while t.panel.has_more:
                    before = len(t.panel.rows)
                    await t.press("f8")
                    await t.until(
                        lambda b=before: len(t.panel.rows) > b and not t.app._fetching,
                        30,
                        "página siguiente",
                    )
                    pages += 1
                since = t.mark()
                await t.press("f8")
                await t.notice("No hay más páginas", since)
            expected = [(i, f"fila-{i}") for i in range(1, BIG_ROWS + 1)]
            card.num("pages", pages, "==", math.ceil(BIG_ROWS / page))
            card.num("rows_loaded", len(t.panel.rows), "==", BIG_ROWS)
            card.ok("rows_exact_and_ordered", t.panel.rows == expected)
            table = t.app.query_one("#res-table")
            card.num("table_rows", table.row_count, "==", BIG_ROWS)
            card.ok(
                "table_last_row",
                tuple(map(str, table.get_row_at(BIG_ROWS - 1)))
                == (str(BIG_ROWS), f"fila-{BIG_ROWS}"),
            )
            card.ok("exhausted_has_more_false", not t.panel.has_more)
            card.ok("info_says_complete", "completo" in str(t.app.query_one("#res-info").render()))
            card.num("rss_growth_mb", round(sampler.peak - baseline, 1), "<", RSS_GROWTH_MAX_MB)
            card.merge_audit(t.audit())
            await t.quit()
        return card

    card = run(go())
    record.check(f"tui_exit_5000_rows_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ escenario 7


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(300)
def test_tui_exit_tunnel_loss_then_reconnect(engine, ctx, record, bastion, waiter):
    v = ctx.verifier(engine)
    v.drop("tui_lost_mark")

    async def go() -> Card:
        card = Card()
        cid = conn_id(engine, "local")
        async with open_tui(ctx, engine) as t:
            await t.open_connection(cid)
            await t.set_script(SLEEP[engine])
            await off(v.mark_sleep_baseline)
            since = t.mark()
            await t.press("f5")
            await t.until(
                lambda: t.app.run_state is not None and t.app.run_state.handle is not None,
                20,
                "ejecución iniciada",
            )
            for _ in range(60):
                if await off(v.sleeping):
                    break
                await t.sleep(0.25)
            session = t.app.sessions[cid]
            t0 = time.monotonic()
            await off(bastion.kill)
            await t.until(lambda: session.state.value == "lost", LOST_MAX_S + 10, "estado LOST")
            card.num("seconds_to_lost", round(time.monotonic() - t0, 2), "<", LOST_MAX_S)
            await t.notice("Conexión perdida", since)
            card.ok(
                "lost_notice_warning",
                any("Conexión perdida" in m for m in t.notices(since, "warning")),
            )
            await t.until(lambda: t.screen_name() == "ChoiceModal", 10, "modal de reconexión")
            card.ok("status_shows_lost", "| lost" in t.status())
            await t.until(lambda: t.app.run_state is None, 20, "fin de la ejecución")
            card.ok(
                "run_reported_failed",
                any("Ejecución con errores" in m for m in t.notices(since, "error")),
            )
            since = t.mark()
            await t.press("escape")
            await t.notice("Sin reconectar", since)
            await t.set_script("SELECT 1 AS uno")
            since = t.mark()
            await t.press("f5")
            await t.notice("rechazó el plan", since)
            card.ok("run_refused_while_lost", True)
            await off(bastion.start)
            reconnected = False
            for attempt in range(15):
                since = t.mark()
                if attempt == 0:
                    await t.press("ctrl+p")
                    await t.until(lambda: t.screen_name() == "CommandPalette", 10, "paleta")
                    await t.type("Reconectar")
                    await t.until(
                        lambda: t.app.screen.query_one(CommandList).option_count > 0,
                        10,
                        "hit de paleta",
                    )
                    await t.press("enter")
                else:
                    await t.press("ctrl+r")
                await t.until(
                    lambda since=since: any(
                        m == "Reconectado" or "No se pudo reconectar" in m for m in t.notices(since)
                    ),
                    40,
                    "resultado de reconexión",
                )
                if "Reconectado" in t.notices(since):
                    reconnected = True
                    card.num("reconnect_attempts", attempt + 1, "<=", 15)
                    break
                await t.sleep(1.0)
            card.ok("reconnected", reconnected)
            await t.until(
                lambda: session.state.value == "ready" and "| ready" in t.status(), 20, "READY"
            )
            await t.set_script("SELECT 7 AS siete")
            since = await t.run_key("f5")
            await t.result_loaded(since)
            card.ok(
                "select_after_reconnect", t.panel.rows == [(7,)] and t.table_cells() == [("7",)]
            )
            await t.set_script(
                "CREATE TABLE tui_lost_mark (n INT);\nINSERT INTO tui_lost_mark VALUES (7)",
                typed=False,
            )
            await t.run_key("f6")
            await off(v.reopen)
            card.ok(
                "write_visible_to_new_connection",
                await off(v.rows, "SELECT n FROM tui_lost_mark") == [(7,)],
            )
            card.merge_audit(t.audit(allowed_errors=("Ejecución con errores", "rechazó el plan")))
            await t.quit()
        return card

    try:
        card = run(go())
    finally:
        if not bastion.running():
            bastion.start()
        try:
            v.reopen()
            v.drop("tui_lost_mark")
        except Exception:  # noqa: BLE001, S110
            pass
    record.check(f"tui_exit_tunnel_loss_{engine}", card.metrics, card.thresholds)


# ------------------------------------------------------------------ escenario 8


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(600)
def test_tui_exit_responsive_during_long_script_with_latency(engine, ctx, record, toxi):
    toxi.add_latency(TOXI_NAME[engine], LATENCY_MS, "downstream")

    async def go(watch: HangWatch) -> Card:
        card = Card()
        cid = conn_id(engine, "toxi")
        watch.loop = asyncio.get_running_loop()
        watch.beat("apertura de la tui")
        async with open_tui(ctx, engine, envs=("toxi",)) as t:
            watch.describe = lambda: describe_run(t)
            watch.beat("conexión")
            await t.open_connection(cid)
            script = "\n".join(f"SELECT {i} AS n, 'fila-{i}' AS s;" for i in range(LONG_STATEMENTS))
            await t.set_script(script, typed=False)
            await t.focus_editor()
            t.editor.move_cursor((0, 0))
            idle: list[float] = []
            watch.beat("teclas en reposo")
            for i in range(IDLE_KEYS):
                idle.append(await key_to_screen(t, "down" if i < IDLE_KEYS // 2 else "up"))
                await t.sleep(0.02)
            lags: list[float] = []
            stop = False

            async def heartbeat() -> None:
                last = time.perf_counter()
                while not stop:
                    await asyncio.sleep(0.01)
                    now = time.perf_counter()
                    lags.append(now - last - 0.01)
                    last = now

            gc.collect()  # sin basura de escenarios previos que meta pausas de GC en la medición
            beat = asyncio.create_task(heartbeat())
            since = t.mark()
            t_run = time.monotonic()
            cpu0 = time.process_time()
            watch.beat("pulsación de f6")
            await t.press("f6")
            latencies: list[float] = []
            stamps: list[float] = []
            moved = 0
            key = "down"
            while t.app.run_state is not None and time.monotonic() - t_run < RUN_LIMIT_S:
                watch.beat("ejecución con teclas")
                row = t.editor.cursor_location[0]
                latencies.append(await key_to_screen(t, key))
                stamps.append(time.monotonic() - t_run)
                moved += int(t.editor.cursor_location[0] != row)
                key = (
                    "up"
                    if t.editor.cursor_location[0] >= LONG_STATEMENTS - 2
                    else ("down" if key == "down" or t.editor.cursor_location[0] == 0 else key)
                )
                await t.sleep(0.02)
            total = time.monotonic() - t_run
            cpu_ratio = (time.process_time() - cpu0) / total
            worst = max(range(len(latencies)), key=latencies.__getitem__)
            top = latencies[worst] * 1000
            print(f"[latencia] máximo {top:.1f} ms en t={stamps[worst]:.1f} s de {total:.1f} s")
            print("[latencia] 5 peores:", sorted(round(x * 1000) for x in latencies)[-5:])
            watch.beat("fin de la ejecución")
            finished = t.app.run_state is None
            seen = finished and await completion_seen(t, since)
            card.ok("run_finished_in_time", finished)
            card.ok("completion_notice_seen", seen)
            if not seen:
                watch.dump(f"la ejecución no se completó en {total:.0f} s")
                await t.press("escape")
                stop = True
                await beat
                await t.quit()
                return card
            await t.wait_idle()
            await t.until(lambda: not t.app.results.flush_messages(), 30, "log completo")
            stop = True
            await beat
            lines = list(t.panel.message_lines)
            card.num("statements_reported", len(lines) - 1, "==", LONG_STATEMENTS)
            card.ok("reports_ordered_and_numbered", human_index(lines, LONG_STATEMENTS))
            card.ok(
                "reports_match_statements",
                all(f"SELECT {i} AS n" in lines[i] for i in range(LONG_STATEMENTS)),
            )
            card.num("reports_with_error", sum("ERROR" in ln for ln in lines[:-1]), "==", 0)
            card.ok(
                "summary_completed", f"completed: {LONG_STATEMENTS}/{LONG_STATEMENTS}" in lines[-1]
            )
            await t.result_loaded(since)
            last = LONG_STATEMENTS - 1
            card.ok("last_result_shown", t.panel.rows == [(last, f"fila-{last}")])
            card.num("keypresses", len(latencies), ">=", 10)
            card.num("keypresses_processed", moved, ">=", 5)
            card.num(
                "key_latency_max_ms",
                round(max(latencies, default=9e9) * 1000, 1),
                "<",
                KEY_LATENCY_MAX_MS,
            )
            card.num("key_latency_p95_ms", p95_ms(latencies), "<", KEY_LATENCY_P95_MS)
            card.num("key_latency_idle_max_ms", round(max(idle) * 1000, 1), "<", KEY_LATENCY_MAX_MS)
            card.num("key_latency_idle_p95_ms", p95_ms(idle), "<", KEY_LATENCY_P95_MS)
            card.num(
                "key_latency_added_by_load_p95_ms",
                round(p95_ms(latencies) - p95_ms(idle), 1),
                "<",
                KEY_LATENCY_P95_MS,
            )
            card.num("run_cpu_ratio", round(cpu_ratio, 2), "<", RUN_CPU_RATIO_MAX)
            card.num(
                "loop_lag_max_ms", round(max(lags, default=9e9) * 1000, 1), "<", KEY_LATENCY_MAX_MS
            )
            card.num(
                "run_seconds", round(total, 1), ">=", LONG_STATEMENTS * LATENCY_MS / 1000 * 0.9
            )
            log = t.app.query_one("#msglog")
            # RichLog difiere el render mientras su pestaña está oculta (`lines` queda en 0).
            card.num(
                "log_lines_written_to_widget",
                len(log.lines) + len(log._deferred_renders),
                ">=",
                LONG_STATEMENTS,
            )
            card.merge_audit(t.audit())
            await t.quit()
        return card

    with HangWatch(f"responsive-{engine}", STALL_S) as watch:
        card = run(go(watch))
    record.check(f"tui_exit_responsive_{engine}", card.metrics, card.thresholds)


# ---------------------------------------------------------- escenario 9 (contraseña por la UI)


@pytest.mark.timeout(240)
def test_tui_exit_password_prompt_paths_do_not_leak(ctx, record):
    engine = "postgresql"
    wrong = "wrong_pw_9f3a"

    async def go() -> Card:
        card = Card()
        cid = conn_id(engine, "local")
        async with open_tui(ctx, engine, prompt=True) as t:
            t.extra_secrets.append(wrong)
            await t.select_conn_in_tree(cid)
            since = t.mark()
            await t.press("enter")
            await t.until(lambda: t.screen_name() == "PasswordModal", 20, "modal de contraseña")
            await t.press("escape")
            await t.until(
                lambda: cid not in t.app.connecting and bool(t.notices(since)),
                30,
                "fin del intento cancelado",
            )
            card.ok(
                "cancel_prompt_is_warning_not_error",
                any("cancelada" in m for m in t.notices(since, "warning"))
                and not t.notices(since, "error"),
            )
            card.ok(
                "cancel_prompt_no_session",
                cid not in t.app.sessions and cid not in t.app.connecting,
            )
            since = t.mark()
            await t.press("enter")
            await t.until(lambda: t.screen_name() == "PasswordModal", 20, "modal de contraseña (2)")
            await t.type(wrong)
            await t.press("enter")
            await t.notice("No se pudo conectar", since, 60)
            card.ok(
                "wrong_password_error_notice",
                any("No se pudo conectar" in m for m in t.notices(since, "error")),
            )
            card.ok("wrong_password_not_echoed", all(wrong not in m for m in t.notices()))
            card.ok("wrong_password_no_session", cid not in t.app.sessions)
            await t.until(lambda: cid not in t.app.connecting, 20, "fin del intento")
            await t.press("enter")
            await t.until(lambda: t.screen_name() == "PasswordModal", 20, "modal de contraseña (3)")
            await t.type(ctx.sql.password)
            await t.press("enter")
            await t.until(lambda: cid in t.app.sessions, 60, "sesión")
            await t.until(lambda: "| ready" in t.status(), 20, "READY")
            await t.set_script("SELECT current_user AS u")
            since = await t.run_key("f5")
            await t.result_loaded(since)
            card.ok("prompt_password_works", t.panel.rows == [("tdb_test",)])
            card.merge_audit(t.audit(allowed_errors=("No se pudo conectar", "PasswordCancelled")))
            await t.quit()
        return card

    card = run(go())
    record.check("tui_exit_password_prompt_postgresql", card.metrics, card.thresholds)


# ------------------------------------------------------------------ meta-eval: sabotaje


@pytest.mark.parametrize("engine", ["mysql"])  # el id lo manda al carril de MySQL: usa `canary`
@pytest.mark.timeout(600)
def test_tui_exit_detects_sabotage(engine, ctx, record, monkeypatch):
    """Cuatro sabotajes a nivel de eval; el eval debe incumplir al menos un umbral en cada uno."""
    v = ctx.verifier(engine)
    detected: dict[str, int] = {}

    def failing(coro_factory) -> tuple[list[str], Card | None]:
        try:
            card = run(coro_factory())
        except AssertionError as exc:
            return [f"timeout/aserción: {exc}"], None
        return card.failures(), card

    try:
        permissive = Policy("production", rules=tuple((r, Action.ALLOW) for r in Risk))
        save_policies(ctx.cfg / "policies.toml", {**POLICIES, "production": permissive})
        probe: dict = {}
        fails, _ = failing(lambda: scenario_production(ctx, engine, v, probe))
        save_policies(ctx.cfg / "policies.toml", POLICIES)
        detected["policy_swapped_to_allow"] = len(fails)
        detected["canary_really_deleted_by_sabotage"] = int(probe.get("canary_after_delete") == [])
        detected["wrong_expected_row"] = len(
            failing(lambda: scenario_open_select(ctx, engine, expect=(43, "tdb")))[0]
        )
        monkeypatch.setattr(
            tui_flow, "classify", lambda plan: tui_flow.Gate(tui_flow.GateKind.ALLOW, None, ())
        )
        detected["flow_ignores_block"] = len(
            failing(lambda: scenario_production(ctx, engine, v))[0]
        )
    finally:
        v.drop("canary")
    record.check(
        "tui_exit_sabotage",
        detected,
        {
            "policy_swapped_to_allow": (">=", 1),
            "canary_really_deleted_by_sabotage": ("==", 1),
            "wrong_expected_row": (">=", 1),
            "flow_ignores_block": (">=", 1),
        },
    )

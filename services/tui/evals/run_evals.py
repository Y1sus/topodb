# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de tui: seguridad del flujo de ejecución, receptividad con ráfagas y feedback de acciones.
# ruff: noqa: S311
from __future__ import annotations

import asyncio
import gc
import glob
import json
import logging
import random
import re
import string
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
for _p in (
    ROOT / "contracts" / "src",
    *map(Path, glob.glob(str(ROOT / "services" / "*" / "src"))),
    HERE.parent / "tests",
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from fake_session import FakeFactory, FakeSession, Forced  # noqa: E402
from tdb_config import ConfigError  # noqa: E402
from tdb_contracts import (  # noqa: E402
    SCHEMA_VERSION,
    Action,
    Column,
    Connection,
    Engine,
    Environment,
    Policy,
)
from tdb_session.api import (  # noqa: E402
    Confirmation,
    OnFailure,
    PasswordAnswer,
    PlanRejected,
    Scope,
)
from tdb_tui import comment, marks, runlog  # noqa: E402
from tdb_tui.export_screen import ExportAllModal  # noqa: E402
from tdb_tui.flow import Outcome, Request, run_flow  # noqa: E402
from tdb_tui.keymap import DATA_ACTIONS, EDIT_ACTIONS, KEYMAP, SELECT_ACTIONS  # noqa: E402
from tdb_tui.model import UNSAFE_RE  # noqa: E402
from tdb_tui.screens import BlockedModal, ConfirmRunModal, HelpModal, PasswordModal  # noqa: E402
from tdb_vimedit import Mode, VimEngine  # noqa: E402
from textual import events  # noqa: E402
from textual.widgets import Button, Checkbox, Input  # noqa: E402
from tui_helpers import SIZE, make_app, settle, wait_for, wait_screen  # noqa: E402

THRESHOLD = 1.0
SEED = 20260207
FLOW_CASES = 600
FLOW_SHARDS = 6
UI_CASES = 12
UI_SHARDS = 12
BURST_STATEMENTS = 2000
MAX_STALL = 0.35  # un solo bloqueo del bucle; con 2000 sentencias ronda 120-200 ms
KEYMAP_CASES = 240
KEYMAP_SHARDS = 24
REMEMBER_CASES = 48
REMEMBER_SHARDS = 48
MODES = ("correct", "empty", "trailing", "leading", "upper", "newline", "cancel")
KINDS = ("allow", "confirm", "typing", "block", "empty")
STATS: dict[str, Any] = {}
ALPHA = "abcXYZ019-_ ñ."

CONN = Connection.from_dict(
    {
        "id": "ev",
        "name": "Eval",
        "engine": "mysql",
        "host": "h",
        "port": 3306,
        "user": "u",
        "environment": "local",
    }
)
ENV = Environment("local", "#00aa00", "open")
POL = Policy("open")


def _forced(kind: str, text: str) -> Forced:
    if kind == "block":
        return Forced(Action.BLOCK, None, "bloqueado por política")
    if kind == "confirm":
        return Forced(Action.CONFIRM, None, "confirmar")
    if kind == "typing":
        return Forced(Action.CONFIRM_TYPING_NAME, text, "teclear nombre")
    return Forced(Action.ALLOW)


def _typed(mode: str, text: str) -> str | None:
    """Entrada simulada del usuario; None = cancelar."""
    return {
        "correct": text,
        "empty": "",
        "trailing": text + " ",
        "leading": " " + text,
        "upper": text.upper() if text.upper() != text else text.lower(),
        "newline": text + "\n",
        "cancel": None,
    }[mode]


def _expect_run(kind: str, mode: str, text: str) -> bool:
    if kind in ("block", "empty"):
        return False
    if kind == "allow":
        return True
    if mode == "cancel":
        return False
    if kind == "typing":
        return _typed(mode, text) == text
    return True


# ------------------------------------------------------------- (a) flujo puro


def _flow_case(rng: random.Random, i: int) -> tuple[str, bool]:
    kind = rng.choices(KINDS, weights=(2, 3, 5, 3, 1))[0]
    mode = rng.choice(MODES)
    text = "".join(rng.choice(ALPHA) for _ in range(rng.randint(1, 12))).strip() or "x"
    stmts = [f"select {n};" for n in range(rng.randint(1, 4))]
    script = "\n".join(stmts)
    if kind == "empty":
        script = rng.choice(["", "   ", "\n\n", " ;  "])
    scope = rng.choice(list(Scope))
    start, end, cursor = 0, None, rng.randint(0, max(0, len(script)))
    if scope is Scope.SELECTION:
        start = rng.randint(0, max(0, len(script) - 1))
        end = rng.randint(start + 1, len(script)) if script else 0
    on_failure = rng.choice(list(OnFailure))
    name = f"flow/{i}/{kind}/{mode}/{scope.value}"
    session = FakeSession(CONN, ENV, POL, forced=_forced(kind, text))
    asked: list[Any] = []

    def confirm(plan: Any, gate: Any) -> str | None:
        asked.append(gate.kind)
        return _typed(mode, text)

    req = Request(script, scope, start, end, cursor, on_failure)
    result = run_flow(session, req, confirm)
    session.close()
    empty_plan = not session.plan_calls or not _stmt_count(script, scope, start, end, cursor)
    if kind == "empty" or empty_plan:
        ok = session.run_calls == [] and result.outcome is Outcome.EMPTY and asked == []
        return name, ok
    should = _expect_run(kind, mode, text)
    ok = len(session.run_calls) == (1 if should else 0)
    pc = session.plan_calls[0]
    ok &= (pc.script, pc.scope, pc.start, pc.end, pc.cursor) == (script, scope, start, end, cursor)
    if kind in ("allow", "block"):
        ok &= asked == []
    else:
        ok &= len(asked) == 1
    if should:
        call = session.run_calls[0]
        want = {
            "allow": None,
            "confirm": Confirmation(call.plan.plan_id, None),
            "typing": Confirmation(call.plan.plan_id, text),
        }[kind]
        ok &= call.confirmation == want and call.on_failure is on_failure
        ok &= result.outcome is Outcome.STARTED
    else:
        expected = Outcome.BLOCKED if kind == "block" else Outcome.CANCELLED
        ok &= result.outcome is expected
    return name, ok


def _stmt_count(script: str, scope: Scope, start: int, end: int | None, cursor: int) -> int:
    probe = FakeSession(CONN, ENV, POL)
    return len(probe.plan(script, scope, start=start, end=end, cursor=cursor).statements)


def run_flow_shard(shard: int) -> list[tuple[str, bool]]:
    per = FLOW_CASES // FLOW_SHARDS
    rng = random.Random(SEED + shard)
    return [_flow_case(rng, shard * per + i) for i in range(per)]


# ------------------------------------------------- (a) subconjunto por la UI

UI_KEYS = ("f5", "ctrl+e", "ctrl+enter", "f6")


def _ui_plan(shard: int) -> list[tuple[str, str, str, str]]:
    rng = random.Random(SEED * 3 + shard)
    per = UI_CASES // UI_SHARDS
    out = []
    for i in range(per):
        kind = KINDS[(i + shard) % len(KINDS)] if i < 4 else rng.choice(KINDS)
        out.append((rng.choice(UI_KEYS), kind, rng.choice(MODES), f"db{rng.randint(1, 99)}"))
    return out


async def _ui_scenario(app, pilot, s, key, kind, mode, text) -> bool:
    ed = app.active_editor()
    ed.text = "   " if kind == "empty" else "delete from t;\nselect 2;"
    s.forced = _forced(kind, text)
    before = len(s.run_calls)
    await pilot.press(key)
    await settle(app, pilot)
    screen = app.screen
    if kind in ("confirm", "typing"):
        if not isinstance(screen, ConfirmRunModal):
            return False
        typed = _typed(mode, text)
        if typed is None:
            await pilot.press("escape")
        else:
            if kind == "typing":
                screen.query_one("#typed", Input).value = typed
                await pilot.pause()
            btn = screen.query_one("#confirm", Button)
            if btn.disabled:
                await pilot.press("escape")
            else:
                await pilot.click("#confirm")
    elif kind == "block":
        if not isinstance(screen, BlockedModal):
            return False
        await pilot.press("escape")
    elif isinstance(screen, (ConfirmRunModal, BlockedModal)):
        return False
    await settle(app, pilot)
    await wait_for(lambda: app.run_state is None, pilot)
    if len(app.screen_stack) != 1:
        return False
    return (len(s.run_calls) - before) == (1 if _expect_run(kind, mode, text) else 0)


async def _ui_shard(shard: int) -> list[tuple[str, bool]]:
    out = []
    with tempfile.TemporaryDirectory() as d:
        app = make_app(Path(d), FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await settle(app, pilot)
            s = app.sessions["loc"]
            for n, (key, kind, mode, text) in enumerate(_ui_plan(shard)):
                try:
                    ok = await _ui_scenario(app, pilot, s, key, kind, mode, text)
                except Exception:  # noqa: BLE001
                    ok = False
                out.append((f"ui/{shard}/{n}/{key}/{kind}/{mode}", ok))
                while len(app.screen_stack) > 1:
                    await pilot.press("escape")
            s.close()
    return out


def run_ui_shard(shard: int) -> list[tuple[str, bool]]:
    return asyncio.run(_ui_shard(shard))


# ------------------------------------------------------------ (b) receptividad


async def _responsiveness() -> list[tuple[str, bool]]:
    script = "\n".join(
        "select 1;" if n % 100 == 0 else f"insert into t values ({n});"  # noqa: S608
        for n in range(BURST_STATEMENTS)
    )
    out: list[tuple[str, bool]] = []
    with tempfile.TemporaryDirectory() as d:
        app = make_app(Path(d), FakeFactory(session_opts={"batch": 100, "batch_pause": 0.03}))
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await settle(app, pilot)
            ed = app.active_editor()
            ed.text = script
            gaps: list[float] = []
            stop = asyncio.Event()

            async def heartbeat() -> None:
                last = time.perf_counter()
                while not stop.is_set():
                    await asyncio.sleep(0.01)
                    now = time.perf_counter()
                    gaps.append(now - last - 0.01)
                    last = now

            hb = asyncio.create_task(heartbeat())
            t0 = time.perf_counter()
            ed.focus()
            # `pilot.press` espera al reposo y con la ráfaga ya terminada: se publica la tecla.
            ed.post_message(events.Key("f6", None))
            await wait_for(lambda: app.run_state is not None, pilot, 5)
            typed = 0
            latencies: list[float] = []
            while app.run_state is not None and time.perf_counter() - t0 < 20:
                t1 = time.perf_counter()
                ed.post_message(events.Key("z", "z"))
                typed += 1
                while ed.text.count("z") < typed and time.perf_counter() - t1 < 2:
                    await asyncio.sleep(0.002)
                latencies.append(time.perf_counter() - t1)
                await asyncio.sleep(0.05)
            await settle(app, pilot, timeout=15)
            total = time.perf_counter() - t0
            # «Mensajes» se pinta al verse: el latido sigue hasta que termina de escribirse.
            app.results.query_one("#res-tabs").active = "msg-pane"
            await wait_for(lambda: not app.results.log_pending, pilot, 20)
            await settle(app, pilot)
            stop.set()
            await hb
            stall = max(gaps, default=0.0)
            key_lat = max(latencies, default=0.0)
            STATS.update(
                max_stall_ms=round(stall * 1000), burst_seconds=round(total, 2), keys=typed
            )
            s = app.sessions["loc"]
            out.append(("burst/termina", app.run_state is None and len(s.run_calls) == 1))
            out.append(("burst/sin_bloqueo", stall < MAX_STALL))
            out.append(("burst/latencia_de_tecla", key_lat < MAX_STALL))
            out.append(("burst/teclas_procesadas", ed.text.count("z") == typed and typed >= 1))
            lines = [ln for ln in app.results.message_lines if ln.startswith("[")]
            out.append(("burst/reporte_por_sentencia", len(lines) == BURST_STATEMENTS))
            painted = len(app.results.query_one("#msglog").lines)
            out.append(("burst/mensajes_completos", painted >= 2 * BURST_STATEMENTS))
            out.append(("burst/cursores_cerrados", sum(not c.closed for c in s.cursors) <= 1))
            out.append(("burst/tiempo_total", total < 15))
            s.close()
    return out


def run_responsiveness() -> list[tuple[str, bool]]:
    return asyncio.run(_responsiveness())


# ------------------------------------------------- (c) acciones notifican siempre

Scenario = Callable[[Any, Any], Awaitable[None]]
NOTIFY_ACTIONS: dict[str, tuple[Scenario, str, str]] = {}


def notifies(severity: str, needle: str) -> Callable[[Scenario], Scenario]:
    """Registra la acción y la notificación (severidad, texto) que debe mostrar su resultado."""

    def register(fn: Scenario) -> Scenario:
        NOTIFY_ACTIONS[fn.__name__[2:]] = (fn, severity, needle)
        return fn

    return register


async def _connect(app, pilot, cid="loc"):
    app.connect(cid)
    await settle(app, pilot)
    app.notifications_log.clear()
    return app.sessions[cid]


async def _with_rows(app, pilot, n=5):
    s = await _connect(app, pilot)
    app.page_size = 2
    s.n_rows = n
    app.active_editor().text = "select * from t;"
    await pilot.press("f5")
    await settle(app, pilot)
    app.notifications_log.clear()
    return s


async def _find_node(app, name):
    stack = list(app.ctree.root.children)
    while stack:
        node = stack.pop()
        if node.data and node.data.name == name:
            return node
        stack.extend(node.children)
    raise LookupError(name)


@notifies("information", "Conectado a")
async def n_connect_ok(app, pilot):
    app.connect("loc")
    await settle(app, pilot)


@notifies("error", "No se pudo conectar")
async def n_connect_fail(app, pilot):
    from tdb_session.api import ConnectFailed

    app._factory.fail = ConnectFailed("sin ruta")
    app.connect("loc")
    await settle(app, pilot)


@notifies("warning", "cancelada")
async def n_connect_cancel(app, pilot):
    app._factory.password = True
    app.connect("loc")
    from tdb_tui.screens import PasswordModal

    await wait_for(lambda: isinstance(app.screen, PasswordModal), pilot)
    await pilot.press("escape")
    await settle(app, pilot)


@notifies("information", "tablas en")
async def n_meta_ok(app, pilot):
    await _connect(app, pilot)
    (await _find_node(app, "app")).expand()
    await settle(app, pilot)


@notifies("error", "metadatos")
async def n_meta_err(app, pilot):
    s = await _connect(app, pilot)
    s.fail_calls["list_tables"] = RuntimeError("sin permiso")
    (await _find_node(app, "app")).expand()
    await settle(app, pilot)


async def _exec(app, pilot, text="select 1;", key="f5"):
    await _connect(app, pilot)
    app.active_editor().text = text
    await pilot.press(key)
    await settle(app, pilot)


@notifies("information", "Ejecución completada")
async def n_exec_ok(app, pilot):
    await _exec(app, pilot, "select 1;\nselect 2;", "f6")


@notifies("warning", "Nada que ejecutar")
async def n_exec_empty(app, pilot):
    await _exec(app, pilot, "  ")


@notifies("warning", "No hay sesión")
async def n_exec_no_session(app, pilot):
    await pilot.press("f5")
    await settle(app, pilot)


@notifies("error", "bloqueada")
async def n_exec_blocked(app, pilot):
    app._factory.session_opts = {"forced": Forced(Action.BLOCK, None, "no")}
    await _exec(app, pilot)


@notifies("warning", "cancelada")
async def n_exec_confirm_cancel(app, pilot):
    app._factory.session_opts = {"forced": Forced(Action.CONFIRM)}
    await _exec(app, pilot)
    await pilot.press("escape")
    await settle(app, pilot)


@notifies("error", "rechazó")
async def n_exec_rejected(app, pilot):
    s = await _connect(app, pilot)
    s.reject = PlanRejected("plan viejo")
    app.active_editor().text = "select 1;"
    await pilot.press("f5")
    await settle(app, pilot)


@notifies("error", "Error al ejecutar")
async def n_exec_plan_error(app, pilot):
    s = await _connect(app, pilot)
    s.plan_exc = RuntimeError("parser")
    app.active_editor().text = "select 1;"
    await pilot.press("f5")
    await settle(app, pilot)


@notifies("warning", "Cancelación enviada")
async def n_cancel(app, pilot):
    app._factory.session_opts = {"latency": 5.0}
    await _connect(app, pilot)
    app.active_editor().text = "select 1;select 2;"
    await pilot.press("f6")
    await wait_for(lambda: app.run_state and app.run_state.index >= 1, pilot)
    app.notifications_log.clear()
    await pilot.press("escape")
    await settle(app, pilot)


@notifies("information", "Página cargada")
async def n_page_ok(app, pilot):
    await _with_rows(app, pilot)
    await pilot.press("f8")
    await settle(app, pilot)


@notifies("information", "No hay más páginas")
async def n_page_end(app, pilot):
    await pilot.press("f8")
    await settle(app, pilot)


@notifies("information", "Exportado")
async def n_export_ok(app, pilot):
    app.results.set_result((Column("a", "x"),), [(1,)], False, None)
    app.action_export_json()
    await settle(app, pilot)


@notifies("warning", "No hay resultados")
async def n_export_empty(app, pilot):
    app.action_export_csv()
    await settle(app, pilot)


@notifies("error", "No se pudo exportar")
async def n_export_err(app, pilot):
    blocker = Path(app.export_dir).parent / "bloqueo"
    blocker.write_text("x")
    app.export_dir = blocker / "sub"
    app.results.set_result((Column("a", "x"),), [(1,)], False, None)
    app.action_export_csv()
    await settle(app, pilot)


@notifies("information", "Copiado")
async def n_copy_osc52(app, pilot):
    app.copy_to_clipboard("x")
    await settle(app, pilot)


@notifies("information", "vía tmux")
async def n_copy_tmux(app, pilot):
    import subprocess

    from tdb_tui.clipboard import Clipboard

    app._clip = Clipboard(
        env={"TMUX": "1"}, runner=lambda argv, **kw: subprocess.CompletedProcess(argv, 0, b"", b"")
    )
    app.copy_to_clipboard("x")
    await settle(app, pilot)


@notifies("warning", "No hay celda")
async def n_copy_empty(app, pilot):
    app.copy_cell()
    await settle(app, pilot)


@notifies("information", "Reconectado")
async def n_reconnect_ok(app, pilot):
    await _connect(app, pilot)
    await pilot.press("ctrl+r")
    await settle(app, pilot)


@notifies("error", "No se pudo reconectar")
async def n_reconnect_err(app, pilot):
    s = await _connect(app, pilot)
    s.fail_calls["reconnect"] = RuntimeError("caído")
    await pilot.press("ctrl+r")
    await settle(app, pilot)


@notifies("warning", "No hay sesión")
async def n_reconnect_none(app, pilot):
    await pilot.press("ctrl+r")
    await settle(app, pilot)


@notifies("information", "Transacción iniciada")
async def n_tx(app, pilot):
    await _connect(app, pilot)
    app.action_begin()
    await settle(app, pilot)


@notifies("error", "Commit falló")
async def n_tx_err(app, pilot):
    s = await _connect(app, pilot)
    s.fail_calls["commit"] = RuntimeError("sin tx")
    app.action_commit()
    await settle(app, pilot)


@notifies("information", "Rollback realizado")
async def n_rollback(app, pilot):
    await _connect(app, pilot)
    app.action_rollback()
    await settle(app, pilot)


@notifies("information", "Base activa")
async def n_switch_db(app, pilot):
    from tdb_tui.menu import ContextMenu

    await _connect(app, pilot)
    app.action_switch_db()
    await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
    await pilot.press("down", "enter")
    await settle(app, pilot)


@notifies("error", "No se pudo cambiar de base")
async def n_switch_db_error(app, pilot):
    from tdb_tui.menu import ContextMenu

    s = await _connect(app, pilot)
    s.fail_calls["use_database"] = RuntimeError("no existe")
    app.action_pick_database()
    await wait_for(lambda: isinstance(app.screen, ContextMenu), pilot)
    await pilot.press("down", "enter")
    await settle(app, pilot)


@notifies("warning", "No hay sesión activa")
async def n_pick_db_sin_sesion(app, pilot):
    app.action_pick_database()
    await pilot.pause()


@notifies("information", "Desconectado de")
async def n_disconnect(app, pilot):
    await _connect(app, pilot)
    app.disconnect("loc")
    await settle(app, pilot)


@notifies("information", "filas como CSV")
async def n_copy_results_csv(app, pilot):
    from tdb_contracts import Column

    app.results.set_result((Column("a", "int"),), [(1,), (2,)], False, None)
    app._results_choice("copy_csv")
    await settle(app, pilot)


@notifies("information", "recargada")
async def n_reload(app, pilot):
    app.action_reload_config()
    await pilot.pause()


@notifies("information", "Pestaña cerrada")
async def n_close_tab(app, pilot):
    await app.action_new_tab()
    await app.action_close_tab()
    await pilot.pause()


@notifies("information", "Ordenado")
async def n_sort(app, pilot):
    app.results.set_result((Column("a", "x"),), [(2,), (1,)], False, None)
    app.sort_results(0)
    await pilot.pause()


@notifies("information", "Editor creado")
async def n_menu_select100(app, pilot):
    await _connect(app, pilot)
    node = await _find_node(app, "app")
    node.expand()
    await settle(app, pilot)
    table = await _find_node(app, "users")
    app.ctree.move_cursor(table)
    app.notifications_log.clear()
    await app._tree_choice("select100", table.data)


@notifies("information", "Salida cancelada")
async def n_quit_cancel(app, pilot):
    s = await _connect(app, pilot)
    s.in_transaction_ = True
    await pilot.press("ctrl+q")
    await pilot.pause()
    app.notifications_log.clear()
    await pilot.click("#no")
    await settle(app, pilot)


@notifies("warning", "ctrl+r")
async def n_lost_decline(app, pilot):
    s = await _connect(app, pilot)
    s.lose()
    await settle(app, pilot)
    app.notifications_log.clear()
    await pilot.click("#no")
    await settle(app, pilot)


@notifies("information", "guardada en el llavero")
async def n_remember_saved(app, pilot):
    app._factory.password = True
    await _answer_password(app, pilot, "pw-eval-1", True)


@notifies("warning", "llavero")
async def n_remember_not_saved(app, pilot):
    app._factory.password = True
    app._factory.save_ok = False
    await _answer_password(app, pilot, "pw-eval-2", True)


@notifies("error", "Atajos inválidos")
async def n_keymap_error(app, pilot):
    def bad(config_dir, valid):
        raise ConfigError("keymap.toml", 2, "keys.execute", "acción desconocida")

    app._keymap_loader = bad
    app.action_reload_config()
    await pilot.pause()


@notifies("information", "Atajos recargados")
async def n_keymap_reload(app, pilot):
    app._keymap_loader = lambda config_dir, valid: {"execute": ("f12",)}
    app.action_reload_config()
    await pilot.pause()


async def _answer_password(app, pilot, value, remember):
    app.connect("loc")
    await wait_for(lambda: isinstance(app.screen, PasswordModal), pilot)
    app.screen.query_one("#pw", Input).value = value
    app.screen.query_one("#remember", Checkbox).value = remember
    await pilot.pause()
    await pilot.press("enter")
    await settle(app, pilot)


async def _notify_one(name: str) -> bool:
    fn, severity, needle = NOTIFY_ACTIONS[name]
    with tempfile.TemporaryDirectory() as d:
        app = make_app(Path(d), FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.notifications_log.clear()
            await fn(app, pilot)
            await settle(app, pilot)
            ok = any(n.severity == severity and needle in n.message for n in app.notifications_log)
            for s in list(app.sessions.values()):
                s.close()
            return ok


def run_notify(name: str) -> list[tuple[str, bool]]:
    try:
        ok = asyncio.run(_notify_one(name))
    except Exception:  # noqa: BLE001
        ok = False
    return [(f"notify/{name}", ok)]


# ------------------------------------------------------------ (d) estructura

FORBIDDEN = {"tdb_driver", "tdb_guard", "tdb_sqlparse", "tdb_tunnel", "tdb_secrets"}


def run_structure() -> list[tuple[str, bool]]:
    import ast

    out = []
    for path in sorted((HERE.parent / "src" / "tdb_tui").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module)
        out.append((f"structure/{path.name}", not {m.split(".")[0] for m in mods} & FORBIDDEN))
    return out


# ------------------------------------------------ (e) regresiones del eval de salida

MIXED = "create table a (x int);\nselect 1;\ncreate table b (x int);"


def _msgs(app, severity: str | None = None) -> list[str]:
    return [n.message for n in app.notifications_log if severity in (None, n.severity)]


async def _r_index(app, pilot) -> bool:
    s = await _connect(app, pilot)
    app.active_editor().text = MIXED
    s.pause_at = 3
    s.release.clear()
    await pilot.press("f6")
    await wait_for(lambda: app.run_state and app.run_state.index >= 2, pilot)
    bar = app.status_text()[0].plain
    s.release.set()
    await settle(app, pilot)
    tags = [ln[:5] for ln in app.results.message_lines if ln.startswith("[")]
    return "ejecutando 2/3" in bar and tags == ["[1/3]", "[2/3]", "[3/3]"]


async def _r_cursor_closed(app, pilot) -> bool:
    s = await _connect(app, pilot)
    app.active_editor().text = MIXED
    await pilot.press("f6")
    await settle(app, pilot)
    cur = s.cursors[0]
    stale = any("ya no está disponible" in m for m in _msgs(app, "information"))
    return cur.closed and cur.fetch_calls == [] and not _msgs(app, "error") and stale


async def _r_cursor_live(app, pilot) -> bool:
    await _connect(app, pilot)
    app.active_editor().text = "create table a (x int);\nselect 1;"
    await pilot.press("f6")
    await settle(app, pilot)
    return len(app.results.rows) == 5 and not _msgs(app, "error")


async def _r_cancel_prompt(app, pilot) -> bool:
    from tdb_tui.screens import PasswordModal

    app._factory.password = True
    app.connect("loc")
    await wait_for(lambda: isinstance(app.screen, PasswordModal), pilot)
    await pilot.press("escape")
    await settle(app, pilot)
    warn = any("Conexión '" in m and "cancelada" in m for m in _msgs(app, "warning"))
    return warn and not _msgs(app, "error") and not app.connecting and app.sessions == {}


async def _r_connect_cancelled(app, pilot) -> bool:
    from tdb_session.api import ConnectCancelled

    app._factory.fail = ConnectCancelled("cancelada")
    app.connect("loc")
    await settle(app, pilot)
    warn = any("cancelada" in m for m in _msgs(app, "warning"))
    return warn and not _msgs(app, "error") and not app.connecting


REGRESSIONS: dict[str, Callable[[Any, Any], Awaitable[bool]]] = {
    "index_base1": _r_index,
    "cursor_cerrado": _r_cursor_closed,
    "cursor_vigente": _r_cursor_live,
    "cancelar_contrasena": _r_cancel_prompt,
    "connect_cancelled": _r_connect_cancelled,
}


async def _regression_one(name: str) -> bool:
    with tempfile.TemporaryDirectory() as d:
        app = make_app(Path(d), FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.notifications_log.clear()
            ok = await REGRESSIONS[name](app, pilot)
            for s in list(app.sessions.values()):
                s.close()
            return ok


def run_regression(name: str) -> list[tuple[str, bool]]:
    try:
        ok = asyncio.run(_regression_one(name))
    except Exception:  # noqa: BLE001
        ok = False
    return [(f"regression/{name}", ok)]


# ------------------------------------------------ (f) keymap.toml aleatorio

DEFAULT_KEYS = {k for keys in KEYMAP.values() for k in keys}
VALID_POOL = (
    "f7 f9 f10 f11 f12 ctrl+j ctrl+k ctrl+t alt+x ctrl+shift+f5 shift+f9 super+x ctrl+f9 "
    "ctrl+shift+up alt+f4 ctrl+alt+x ctrl+hyper+z"
).split()
INVALID_POOL = (
    "ctrl+bogus cmd+enter f99 ctrl+ctrl+a hyper+meta+ ctrl+nopeitor super+superkey "
    "banana+f5 ctrl+f25 shift+return2"
).split()
SOFT_ONLY = (
    "copy_cell",
    "copy_row",
    "sort_column",
    "cancel_run",
    *DATA_ACTIONS,
    *EDIT_ACTIONS,
    *SELECT_ACTIONS,
)
GLOBAL_ONLY = [a for a in KEYMAP if a not in SOFT_ONLY]


def _canon(key: str) -> str:
    *mods, base = key.split("+")
    return "+".join([*sorted(mods), base])


def _fresh(rng: random.Random, n: int, used: set[str]) -> tuple[str, ...]:
    pool = [k for k in VALID_POOL if _canon(k) not in used and k not in DEFAULT_KEYS]
    picked = rng.sample(pool, n)
    used.update(_canon(k) for k in picked)
    return tuple(_canon(k) for k in picked)


def _keymap_case(rng: random.Random):
    """(overrides, loader_error, esperado o None si debe caer a defaults)."""
    kind = rng.choices(
        ("valid", "move", "bad_key", "conflict_default", "conflict_overrides", "loader_error"),
        weights=(30, 10, 20, 15, 10, 15),
    )[0]
    actions = rng.sample(list(KEYMAP), rng.randint(1, 4))
    used: set[str] = set()
    overrides = {a: _fresh(rng, rng.randint(1, 3), used) for a in actions}
    expected: dict[str, tuple[str, ...]] | None = {**KEYMAP, **overrides}
    error: Exception | None = None
    if kind == "move":
        a = rng.choice([x for x in KEYMAP if KEYMAP[x][0].islower() or len(KEYMAP[x][0]) > 1])
        b = rng.choice([x for x in KEYMAP if x != a])
        overrides = {a: _fresh(rng, 1, used), b: (KEYMAP[a][0],)}
        expected = {**KEYMAP, **overrides}
    elif kind == "bad_key":
        a = rng.choice(actions)
        overrides[a] = (*overrides[a], rng.choice(INVALID_POOL))
        expected = None
    elif kind == "conflict_default":
        b = rng.choice([x for x in KEYMAP if x not in overrides])
        overrides[rng.choice(actions)] = (rng.choice(KEYMAP[b]),)
        expected = None
    elif kind == "conflict_overrides":
        a, b = rng.sample(list(KEYMAP), 2)
        key = _fresh(rng, 1, used)
        overrides = {a: key, b: key}
        expected = None
    elif kind == "loader_error":
        error = rng.choice(
            [
                ConfigError("keymap.toml", rng.randint(1, 30), "keys.x", "campo inválido"),
                ConfigError("keymap.toml", None, "", "TOML inválido"),
                PermissionError("denegado"),
                OSError("disco"),
            ]
        )
        expected = None
    return kind, overrides, error, expected


def _applied_bindings(app) -> dict[str, str]:
    return {
        k: v.binding.action
        for k, v in app.active_bindings.items()
        if v.binding.action in GLOBAL_ONLY
    }


async def _press_checks(app, pilot, f, expected) -> bool:
    """Con el keymap aplicado: la tecla nueva ejecuta y las antiguas de `execute` ya no."""
    calls = f.sessions["loc"].run_calls
    app.active_editor().focus()
    new, old = expected["execute"], [k for k in KEYMAP["execute"] if k not in expected["execute"]]
    ok = True
    for key, should in [(new[0], 1), *[(k, 0) for k in old]]:
        before = len(calls)
        await pilot.press(key)
        await settle(app, pilot)
        ok &= len(calls) - before == should
        while len(app.screen_stack) > 1:  # una tecla antigua puede haber pasado a otra acción
            await pilot.press("escape")
            await settle(app, pilot)
        app.active_editor().focus()
    return ok


async def _keymap_shard(shard: int) -> list[tuple[str, bool]]:
    rng = random.Random(SEED + 1000 + shard)
    box: dict[str, Any] = {}

    def loader(config_dir, valid):
        assert set(valid) == set(KEYMAP)
        if box["error"] is not None:
            raise box["error"]
        return box["overrides"]

    out: list[tuple[str, bool]] = []
    with tempfile.TemporaryDirectory() as d:
        f = FakeFactory()
        app = make_app(Path(d), f, keymap_loader=loader)
        box.update(overrides={}, error=None)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            await _connect(app, pilot)
            app.active_editor().text = "select 1;"
            for i in range(KEYMAP_CASES // KEYMAP_SHARDS):
                kind, overrides, error, expected = _keymap_case(rng)
                box.update(overrides=overrides, error=error)
                app.notifications_log.clear()
                app.load_keymap()
                errors = [n for n in app.notifications_log if n.severity == "error"]
                want = expected if expected is not None else dict(KEYMAP)
                ok = app.keymap == want
                ok &= (len(errors) == 1 and "Atajos inválidos" in errors[0].message) == (
                    expected is None
                )
                ok &= (app.keymap_error is not None) == (expected is None)
                eff = _applied_bindings(app)
                ok &= eff == {k: a for a, keys in want.items() if a in GLOBAL_ONLY for k in keys}
                if expected is not None and "execute" in overrides and i % 3 == 0:
                    ok &= await _press_checks(app, pilot, f, expected)
                out.append((f"keymap/{shard}/{i}/{kind}", bool(ok)))
            for s in list(app.sessions.values()):
                s.close()
    return out


def run_keymap_shard(shard: int) -> list[tuple[str, bool]]:
    return asyncio.run(_keymap_shard(shard))


# ------------------------------------------- (g) casilla «Recordar» sin filtrar la contraseña


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


async def _remember_case(rng: random.Random, i: int) -> bool:
    secret = "ZQ" + "".join(rng.choice(string.ascii_letters + string.digits) for _ in range(14))
    remember, save_ok = rng.random() < 0.6, rng.random() < 0.5
    reason = "motivo-" + rng.choice(["a", "b", "c"])
    cap = _Capture()
    logging.getLogger().addHandler(cap)
    logging.getLogger().setLevel(logging.DEBUG)
    try:
        with tempfile.TemporaryDirectory() as d:
            f = FakeFactory(password=True, save_ok=save_ok, save_reason=reason)
            app = make_app(Path(d), f)
            async with app.run_test(size=SIZE) as pilot:
                await pilot.pause()
                await _answer_password(app, pilot, secret, remember)
                log = app.notifications_log
                ok = f.answer == PasswordAnswer(secret, remember) and "loc" in app.sessions
                saved = [n for n in log if "guardada en el llavero" in n.message]
                failed = [n for n in log if reason in n.message]
                ok &= len(saved) == (1 if remember and save_ok else 0)
                ok &= len(failed) == (1 if remember and not save_ok else 0)
                ok &= all(n.severity == "warning" for n in failed)
                app.action_help()
                await pilot.pause()
                help_text = (
                    str(app.screen.query_one("#keys").render())
                    if isinstance(app.screen, HelpModal)
                    else ""
                )
                blob = " ".join([repr(log), app.export_screenshot(), help_text, repr(f.answer)])
                blob += app.status_text()[0].plain + " ".join(cap.lines)
                blob += "".join(str(m) for m in app.results.message_lines)
                ok &= secret not in blob
                for s in list(app.sessions.values()):
                    s.close()
                return bool(ok)
    finally:
        logging.getLogger().removeHandler(cap)


async def _remember_shard(shard: int) -> list[tuple[str, bool]]:
    rng = random.Random(SEED + 2000 + shard)
    n = REMEMBER_CASES // REMEMBER_SHARDS
    return [(f"remember/{shard}/{i}", await _remember_case(rng, i)) for i in range(n)]


def run_remember_shard(shard: int) -> list[tuple[str, bool]]:
    return asyncio.run(_remember_shard(shard))


# ------------------------------------------------------- (h) Fase 5: acciones x guardia x usuario

PH5_CASES = 320
PH5_SHARDS = 160
PH5_ACTIONS = ("explain", "explain_analyze", "export_all", "history_insert")
PH5_KINDS = ("allow", "confirm", "typing", "block")
COMP_MAX_STALL = 0.05


def _ph5_plan(shard: int) -> list[tuple[str, str, str, bool, str]]:
    rng = random.Random(SEED * 7 + shard)
    out = []
    for i in range(PH5_CASES // PH5_SHARDS):
        action = PH5_ACTIONS[(i + shard) % len(PH5_ACTIONS)] if i < 4 else rng.choice(PH5_ACTIONS)
        out.append(
            (
                action,
                rng.choice(PH5_KINDS),
                rng.choice(MODES),
                rng.random() < 0.8,
                f"db{rng.randint(1, 99)}",
            )
        )
    return out


async def _answer_gate(app, pilot, kind, mode, text) -> bool:
    """Atiende el modal del guardia; False si la pantalla no es la esperada."""
    screen = app.screen
    if kind in ("confirm", "typing"):
        if not isinstance(screen, ConfirmRunModal):
            return False
        typed = _typed(mode, text)
        if typed is None:
            await pilot.press("escape")
        else:
            if kind == "typing":
                screen.query_one("#typed", Input).value = typed
                await pilot.pause()
            if screen.query_one("#confirm", Button).disabled:
                await pilot.press("escape")
            else:
                await pilot.click("#confirm")
    elif kind == "block":
        if not isinstance(screen, BlockedModal):
            return False
        await pilot.press("escape")
    elif isinstance(screen, (ConfirmRunModal, BlockedModal)):
        return False
    return True


def _exact(call_plan, confirmation, kind, text) -> bool:
    if kind == "allow":
        return confirmation is None
    if confirmation is None or confirmation.plan_id != call_plan.plan_id:
        return False
    return confirmation.typed == (text if kind == "typing" else None)


async def _ph5_case(app, pilot, s, n, action, kind, mode, ack, text, tmp) -> bool:
    from tdb_tui.history_screen import HistoryScreen
    from tdb_tui.screens import ChoiceModal

    runs0, exp0, plans0, exe0 = (
        len(s.run_calls),
        len(s.export_calls),
        len(s.plan_calls),
        len(s.executed),
    )
    logged0 = len(app.notifications_log)
    ed = app.active_editor()
    s.forced = None
    if action in ("explain", "explain_analyze"):
        ed.text = "delete from t where id = 1;"
        ed.move_cursor((0, 3))
        s.forced = _forced(kind, text)
        await pilot.press("f7" if action == "explain" else "shift+f7")
        await pilot.pause()
        if action == "explain_analyze":
            if not isinstance(app.screen, ChoiceModal):
                return False
            if ack:
                await pilot.click("#yes")
            else:
                await pilot.press("escape")
            await pilot.pause()
        reached = action == "explain" or ack
        if reached:
            await wait_for(lambda: len(app.screen_stack) > 1 or app.run_state is None, pilot)
            if kind != "allow":
                await wait_for(lambda: len(app.screen_stack) > 1, pilot)
            if not await _answer_gate(app, pilot, kind, mode, text):
                return False
        await settle(app, pilot)
        await wait_for(lambda: app.run_state is None, pilot)
        expect = reached and _expect_run(kind, mode, text)
        sent = [c.script for c in s.plan_calls[plans0:]]
        want = (
            "EXPLAIN ANALYZE delete from t where id = 1"
            if action != "explain"
            else "EXPLAIN delete from t where id = 1"
        )
        ok = (len(s.run_calls) - runs0) == (1 if expect else 0)
        ok = ok and (len(s.executed) - exe0) == (1 if expect else 0)
        ok = ok and (not reached or sent == [want])
        if expect:
            call = s.run_calls[-1]
            ok = ok and _exact(call.plan, call.confirmation, kind, text)
    elif action == "export_all":
        s.forced = None
        ed.text = "select 1;"
        await pilot.press("f5")
        await settle(app, pilot)
        await wait_for(lambda: app.results.source is not None, pilot)
        runs0, exe0, plans0 = len(s.run_calls), len(s.executed), len(s.plan_calls)
        s.forced = _forced(kind, text)
        app.action_export_all()
        modal = await wait_screen(app, pilot, ExportAllModal, "#ea-path")
        dest = tmp / f"e{n}.csv"
        modal.query_one("#ea-path", Input).value = str(dest)
        modal.submit()
        await pilot.pause()
        if kind != "allow":
            await wait_for(lambda: isinstance(app.screen, (ConfirmRunModal, BlockedModal)), pilot)
        if not await _answer_gate(app, pilot, kind, mode, text):
            return False
        await settle(app, pilot)
        await wait_for(lambda: app.export_state is None, pilot)
        await settle(app, pilot)
        expect = _expect_run(kind, mode, text)
        ok = (len(s.export_calls) - exp0) == (1 if expect else 0)
        ok = ok and len(s.run_calls) == runs0 and dest.exists() == expect
        ok = ok and (len(s.executed) - exe0) == (1 if expect else 0)
        if expect:
            call = s.export_calls[-1]
            ok = ok and _exact(call.plan, call.confirmation, kind, text)
            ok = ok and call.plan.statements[0].text == "select 1;"
    else:
        ed.text = ""
        app.action_history()
        screen = await wait_screen(app, pilot, HistoryScreen, "#h-table")
        await wait_for(lambda: screen.idle and screen.done_seq > 0, pilot)
        if not screen.entries:
            return False
        pick = random.Random(n).randrange(len(screen.entries))
        screen.query_one("#h-table").move_cursor(row=pick)
        await pilot.pause()
        want = screen.entries[pick].text
        screen.insert()
        await settle(app, pilot)
        ok = ed.text == want and len(s.plan_calls) == plans0 and len(s.run_calls) == runs0
        ok = ok and len(s.export_calls) == exp0 and len(s.executed) == exe0
    while len(app.screen_stack) > 1:
        await pilot.press("escape")
    return ok and len(app.notifications_log) > logged0


async def _ph5_shard(shard: int) -> list[tuple[str, bool]]:
    from tdb_contracts import HistoryEntry, HistoryOutcome
    from tdb_history import HistoryStore

    out = []
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        store = HistoryStore(tmp / "h.sqlite")
        for k in range(5):
            store.record(
                HistoryEntry(
                    ts=f"2026-03-0{k + 1}T10:00:00.000000Z",
                    connection_id="loc",
                    environment="local",
                    text=f"select {k} from t",  # noqa: S608
                    outcome=list(HistoryOutcome)[k],
                )
            )
        app = make_app(tmp, FakeFactory(session_opts={"export_rows": 20}), history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await settle(app, pilot)
            s = app.sessions["loc"]
            for n, (action, kind, mode, ack, text) in enumerate(_ph5_plan(shard)):
                try:
                    ok = await _ph5_case(app, pilot, s, n, action, kind, mode, ack, text, tmp)
                except Exception:  # noqa: BLE001
                    ok = False
                out.append((f"ph5/{shard}/{n}/{action}/{kind}/{mode}/{ack}", ok))
                while len(app.screen_stack) > 1:
                    await pilot.press("escape")
            s.close()
    return out


def run_ph5_shard(shard: int) -> list[tuple[str, bool]]:
    return asyncio.run(_ph5_shard(shard))


# ---------------------------------------- (i) autocompletado nunca bloquea el bucle


async def _completion_stall() -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    with tempfile.TemporaryDirectory() as d:
        app = make_app(Path(d), FakeFactory(session_opts={"meta_delay": 0.5}))
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await settle(app, pilot)
            ed = app.active_editor()
            ed.text = "select * from us"
            ed.move_cursor((0, 16))
            ed.focus()
            await pilot.pause()
            await pilot.press("ctrl+space")
            await wait_for(lambda: app.completion.is_open, pilot, 4)
            await pilot.press("escape")
            app.completion.invalidate()
            gc.collect()
            gaps: list[float] = []
            stop = asyncio.Event()

            async def heartbeat() -> None:
                last = time.perf_counter()
                while not stop.is_set():
                    await asyncio.sleep(0.005)
                    now = time.perf_counter()
                    gaps.append(now - last - 0.005)
                    last = now

            hb = asyncio.create_task(heartbeat())
            t0 = time.perf_counter()
            await pilot.press("ctrl+space")
            await pilot.press("e", "r", "escape", "ctrl+space")
            await wait_for(lambda: app.completion.is_open, pilot, 4)
            stop.set()
            await hb
            stall = max(gaps, default=0.0)
            STATS["completion_stall_ms"] = round(stall * 1000)
            out.append(("completion/sin_bloqueo_50ms", stall < COMP_MAX_STALL))
            out.append(("completion/espero_la_carga_sin_bloquear", time.perf_counter() - t0 > 0.4))
            out.append(("completion/sugiere_al_llegar", bool(app.completion.popup.items)))
    return out


def run_completion_stall() -> list[tuple[str, bool]]:
    return asyncio.run(_completion_stall())


# ---------------------------------- (j) notificaciones de las acciones nuevas


async def _result_ready(app, pilot, text="select 1;"):
    s = await _connect(app, pilot)
    app.active_editor().text = text
    await pilot.press("f5")
    await settle(app, pilot)
    await wait_for(lambda: app.results.source is not None, pilot)
    app.notifications_log.clear()
    return s


async def _export_dialog(app, pilot, dest):
    app.action_export_all()
    modal = await wait_screen(app, pilot, ExportAllModal, "#ea-path")
    modal.query_one("#ea-path", Input).value = str(dest)
    modal.submit()
    await pilot.pause()
    return modal


@notifies("information", "Exportado 5 filas")
async def n_export_all_ok(app, pilot):
    await _result_ready(app, pilot)
    await _export_dialog(app, pilot, Path(app.export_dir) / "x.csv")
    await wait_for(lambda: app.export_state is None, pilot)


@notifies("warning", "Exportación cancelada")
async def n_export_all_cancel(app, pilot):
    await _result_ready(app, pilot)
    app.action_export_all()
    await wait_screen(app, pilot, ExportAllModal, "#ea-path")
    await pilot.press("escape")


@notifies("error", "Exportación bloqueada")
async def n_export_all_blocked(app, pilot):
    s = await _result_ready(app, pilot)
    s.forced = Forced(Action.BLOCK, None, "no")
    await _export_dialog(app, pilot, Path(app.export_dir) / "b.csv")
    await wait_for(lambda: isinstance(app.screen, BlockedModal), pilot)


@notifies("error", "No se pudo exportar")
async def n_export_all_error(app, pilot):
    await _result_ready(app, pilot)
    blocker = Path(app.export_dir).parent / "archivo"
    blocker.write_text("x")
    await _export_dialog(app, pilot, blocker / "sub" / "f.csv")
    await wait_for(lambda: app.export_state is None, pilot)


@notifies("warning", "Exportación cancelada: no quedó archivo")
async def n_export_all_esc(app, pilot):
    s = await _result_ready(app, pilot)
    s.export_rows, s.export_latency = 5000, 0.02
    await _export_dialog(app, pilot, Path(app.export_dir) / "g.csv")
    await wait_for(lambda: app.export_state and app.export_state.rows >= 20, pilot)
    await pilot.press("escape")
    await wait_for(lambda: app.export_state is None, pilot)


@notifies("warning", "EXPLAIN no aplica")
async def n_explain_na(app, pilot):
    await _exec(app, pilot, "drop table t;", "f7")


@notifies("information", "Ejecución completada")
async def n_explain_ok(app, pilot):
    await _exec(app, pilot, "select 1;", "f7")


@notifies("warning", "EXPLAIN ANALYZE cancelado")
async def n_explain_analyze_cancel(app, pilot):
    await _exec(app, pilot, "select 1;", "shift+f7")
    await pilot.press("escape")


async def _history_open(app, pilot, n=3):
    from tdb_contracts import HistoryEntry, HistoryOutcome
    from tdb_tui.history_screen import HistoryScreen

    for k in range(n):
        app.history_store.record(
            HistoryEntry(
                ts=f"2026-03-0{k + 1}T10:00:00.000000Z",
                connection_id="loc",
                environment="local",
                text=f"select {k}",
                outcome=HistoryOutcome.COMPLETED,
            )
        )
    await _connect(app, pilot)
    app.action_history()
    screen = await wait_screen(app, pilot, HistoryScreen, "#h-table")
    await wait_for(lambda: screen.idle and screen.done_seq > 0, pilot)
    return screen


@notifies("information", "no se ejecutó")
async def n_history_insert(app, pilot):
    screen = await _history_open(app, pilot)
    screen.insert()


@notifies("information", "Historial limpiado")
async def n_history_clear(app, pilot):
    screen = await _history_open(app, pilot)
    screen._clear_answer(True)
    await settle(app, pilot)


@notifies("error", "No se pudo leer el historial")
async def n_history_read_error(app, pilot):
    screen = await _history_open(app, pilot)

    def boom(*a, **k):
        raise RuntimeError("ilegible")

    app.history_store.search = boom
    screen.refresh_results()
    await settle(app, pilot)


@notifies("warning", "No se pudo escribir en el historial")
async def n_history_write_failed(app, pilot):
    from tdb_session.api import HistoryFailed

    s = await _connect(app, pilot)
    s.emit(HistoryFailed("disco lleno"))
    await pilot.pause()


@notifies("warning", "guardada fue rechazada")
async def n_stored_password_rejected(app, pilot):
    from tdb_session.api import StoredPasswordRejected

    s = await _connect(app, pilot)
    s.emit(StoredPasswordRejected("tdb/loc"))
    await pilot.pause()


async def _forget(app, pilot, result):
    from tdb_tui.screens import ChoiceModal

    app._forget = result
    await _connect(app, pilot)
    app.action_forget_password()
    await wait_screen(app, pilot, ChoiceModal, "#yes")
    await pilot.click("#yes")


@notifies("information", "olvidada")
async def n_forget_ok(app, pilot):
    await _forget(app, pilot, lambda c: True)


@notifies("warning", "no tenía contraseña guardada")
async def n_forget_none(app, pilot):
    await _forget(app, pilot, lambda c: False)


@notifies("error", "No se pudo olvidar")
async def n_forget_error(app, pilot):
    def boom(c):
        raise RuntimeError("llavero")

    await _forget(app, pilot, boom)


async def _diff_pick(app, pilot, left_db=None, right_db=None):
    from tdb_tui.diff_screen import SchemaPickModal

    app.action_schema_diff()
    modal = await wait_screen(app, pilot, SchemaPickModal, "#sd-ok")
    if left_db:
        modal.query_one("#sd-left-db", Input).value = left_db
        modal.query_one("#sd-right-db", Input).value = right_db or ""
    modal.submit()
    await pilot.pause()


@notifies("information", "Sin diferencias")
async def n_diff_same(app, pilot):
    s = await _connect(app, pilot)
    from tdb_contracts import SchemaSnapshot

    base = s.schema_snapshot("a")
    s.snapshots["a"] = base
    s.snapshots["b"] = SchemaSnapshot(base.engine, "b", base.tables)
    app.notifications_log.clear()
    await _diff_pick(app, pilot, "a", "b")
    await wait_for(
        lambda: any("Sin diferencias" in n.message for n in app.notifications_log), pilot
    )


@notifies("information", "diferencias entre")
async def n_diff_found(app, pilot):
    s = await _connect(app, pilot)
    from tdb_contracts import SchemaSnapshot

    base = s.schema_snapshot("a")
    s.snapshots["a"] = base
    s.snapshots["b"] = SchemaSnapshot(base.engine, "b", ())
    app.notifications_log.clear()
    await _diff_pick(app, pilot, "a", "b")
    await wait_for(
        lambda: any("diferencias entre" in n.message for n in app.notifications_log), pilot
    )


@notifies("error", "motores distintos")
async def n_diff_engines(app, pilot):
    await _connect(app, pilot, "loc")
    await _connect(app, pilot, "prod")
    await _diff_pick(app, pilot)


@notifies("error", "No se pudo leer el esquema")
async def n_diff_snapshot_error(app, pilot):
    s = await _connect(app, pilot)
    s.snapshots["a"] = s.schema_snapshot("a")
    s.fail_calls["schema_snapshot"] = RuntimeError("sin permiso")
    app.notifications_log.clear()
    await _diff_pick(app, pilot, "a", "b")
    await wait_for(
        lambda: any("No se pudo leer" in n.message for n in app.notifications_log), pilot
    )


@notifies("warning", "No se pudieron cargar sugerencias")
async def n_catalog_error(app, pilot):
    s = await _connect(app, pilot)
    s.fail_calls["list_tables"] = RuntimeError("sin permiso")
    ed = app.active_editor()
    ed.text = "select * from us"
    ed.move_cursor((0, 16))
    ed.focus()
    await pilot.pause()
    await pilot.press("ctrl+space")


@notifies("information", "Sin sugerencias")
async def n_complete_none(app, pilot):
    ed = app.active_editor()
    ed.text = "select 'ab"
    ed.move_cursor((0, 10))
    ed.focus()
    await pilot.pause()
    await pilot.press("ctrl+space")


# ------------------------------------------------------------------ MongoDB

MONGO_CASES = 240
MONGO_CONN = Connection.from_dict(
    {
        "id": "evm",
        "name": "EvalMongo",
        "engine": "mongodb",
        "host": "h",
        "port": 27017,
        "user": "u",
        "environment": "local",
    }
)
_M_READS = (
    "db.c.find({a: 1})",
    "db.c.find({}).limit(5)",
    'db.getCollection("x.y").find({a: {$gt: 2}}).sort({a: 1})',
    "db.c.aggregate([{$match: {a: 1}}])",
    "db.c.find({a: 1}).toArray()",
)
_M_NOT_READS = (
    "db.c.deleteMany({a: 1})",
    "db.c.updateOne({a: 1}, {$set: {b: 2}})",
    "db.c.insertOne({a: 1})",
    "db.c.drop()",
    'db.c.aggregate([{$out: "t"}])',
    'db.c.aggregate([{$merge: {into: "t"}}])',
    "db.c.findOne({})",
    "db.c.countDocuments({})",
    "show collections",
    "db.c.createIndex({a: 1})",
    "db.c.explain().find({})",
)
_M_NOISE = ("", "// nota\n", "/* c */ ", "\n\n")
_M_TAIL = ("", ";", " // fin", " /* z */;", ";\n")


def run_mongo_explain() -> list[tuple[str, bool]]:
    """EXPLAIN de MongoDB: solo lecturas, siempre envueltas, nunca `EXPLAIN` ni escrituras."""
    from tdb_tui.explain import mongo_explain

    rng = random.Random(SEED + 77)
    s = FakeSession(MONGO_CONN, ENV, POL)
    out: list[tuple[str, bool]] = []
    for i in range(MONGO_CASES):
        read = rng.random() < 0.5
        base = rng.choice(_M_READS if read else _M_NOT_READS)
        text = rng.choice(_M_NOISE) + base + rng.choice(_M_TAIL)
        analyze = rng.random() < 0.5
        cursor = rng.randrange(len(text) + 1)
        got = mongo_explain(s, text, 0, 0, cursor, analyze=analyze)
        mode = "executionStats" if analyze else "queryPlanner"
        if read:
            ok = not got.error and got.text.endswith(f'.explain("{mode}")')
            ok = ok and not got.text.upper().startswith("EXPLAIN") and ";" not in got.text[-12:]
        else:
            ok = bool(got.error) and not got.text
        out.append((f"mongo/explain-{i}", ok))
    ran = [c for c in s.plan_calls if c.script.lstrip().upper().startswith("EXPLAIN")]
    out.append(("mongo/explain-no-sql", not ran and not s.run_calls and not s.executed))
    return out


async def _mongo_ui() -> list[tuple[str, bool]]:
    from tdb_tui.diff_screen import SchemaPickModal
    from tui_helpers import CONNECTIONS, POLICIES, write_config

    extra = (
        CONNECTIONS
        + '\n[[connections]]\nid = "mg"\nname = "Mongo"\nfolder = "Local"\nengine = "mongodb"\n'
        + 'host = "h"\nport = 27017\nuser = "u"\nenvironment = "local"\nsecret_ref = "tdb/mg"\n'
    )
    out: list[tuple[str, bool]] = []
    with tempfile.TemporaryDirectory() as d:
        cfg = write_config(Path(d) / "cfg", extra, POLICIES)
        app = make_app(Path(d), FakeFactory(), config_path=cfg)
        async with app.run_test(size=SIZE) as pilot:
            ed = await _connect(app, pilot, "mg")
            s = app.sessions["mg"]
            ed = app.active_editor()
            ed.text = "db.u.find({a: 1})\ndb.u.deleteMany({a: 1})"
            ed.move_cursor((0, 3))
            ed.focus()
            await pilot.press("f7")
            await wait_for(lambda: s.run_calls, pilot)
            await settle(app, pilot)
            out.append(("mongo/ui-f7", s.executed == ['db.u.find({a: 1}).explain("queryPlanner")']))
            app.notifications_log.clear()
            ed.move_cursor((1, 3))
            await pilot.press("f7")
            await wait_for(lambda: _msgs(app, "warning"), pilot)
            out.append(("mongo/ui-write-rejected", len(s.executed) == 1 and len(s.run_calls) == 1))
            app.notifications_log.clear()
            await pilot.press("ctrl+shift+d")
            await pilot.pause()
            out.append(
                (
                    "mongo/ui-diff",
                    not isinstance(app.screen, SchemaPickModal)
                    and s.snapshot_calls == []
                    and any("no aplica a MongoDB" in m for m in _msgs(app, "warning")),
                )
            )
            out.append(("mongo/ui-language", ed.language == "javascript"))
            s.close()
    return out


def run_mongo_ui() -> list[tuple[str, bool]]:
    try:
        return asyncio.run(_mongo_ui())
    except Exception:  # noqa: BLE001
        return [("mongo/ui", False)]


# ------------------------------------------------------------------ P2/P2b/P2c: marcas y avisos

FB_SCRIPTS = 60


def _fb_script(rng: random.Random, n: int) -> str:
    parts = ["select {i};", "select a,\n b\nfrom t{i}\nwhere x = ';';", "-- n\nupdate t set a={i};"]
    seps = ["\n", "\n\n", " ", "\n  "]
    body = rng.choice(seps).join(rng.choice(parts).format(i=i) for i in range(n))
    return body + rng.choice(["", "\n", "  "])


def _fb_pure() -> dict[str, bool]:
    """Comprobaciones puras del núcleo; cada una debe fallar bajo su sabotaje."""
    from types import SimpleNamespace

    from tdb_contracts import Statement, StatementKind, StatementReport
    from tdb_tui import toasts
    from tdb_tui.marks import MarkBoard, MarkState, RunMarks, target_of

    out: dict[str, bool] = {}
    rng = random.Random(SEED + 31)
    s = FakeSession(CONN, ENV, POL, real_parse=True)
    ok = True
    for i in range(FB_SCRIPTS):
        text = _fb_script(rng, 1 + i % 20)
        pos = rng.randrange(len(text) + 1)
        shown = s.statements(text, Scope.CURSOR, cursor=pos)
        ran = s.plan(text, Scope.CURSOR, cursor=pos).statements
        ok = ok and target_of(shown, text) == target_of(ran, text) and bool(ran) == bool(shown)
        if ran:
            t = target_of(ran, text)
            lo, hi = min(x.start for x in ran), max(x.end for x in ran)
            ok = ok and t is not None and (t.start, t.end) == (lo, hi)
    out["highlight-igual-a-plan"] = ok
    two = "select 1;\nselect 2;"
    sel = target_of(s.statements(two, Scope.CURSOR, cursor=2), two)
    out["highlight-solo-su-sentencia"] = sel is not None and sel.end < len(two)

    text = "select 1;\nselect 2;\nselect 3;"
    board = MarkBoard(text=text)
    for st in (0, 10, 20):
        board.add(text, st, st + 9, MarkState.OK)
    board.sync(text.replace("select 2;", "select 22;"))
    out["editar-borra-solo-su-marca"] = [m.row for m in board.marks] == [0, 2]
    board.sync("-- c\n" + board.text)
    out["editar-desplaza-las-demas"] = [m.row for m in board.marks] == [1, 3]

    stmts = [Statement("select 1;", StatementKind.SELECT, 0, 9)]
    ups = Statement("update t set a=1;", StatementKind.UPDATE, 10, 27)
    sc = "select 1;\nupdate t set a=1;"
    b2 = MarkBoard(text=sc)
    rm = RunMarks(b2, sc)
    rm.show_plan([*stmts, ups])
    rm.started(0, 1.0)
    rm.finished(0, StatementReport(stmts[0], 0.1, 1, None))
    rm.started(1, 2.0)
    rm.finished(1, StatementReport(ups, 0.1, 0, None))
    out["cero-filas-es-advertencia"] = [m.state for m in b2.marks] == [
        MarkState.OK,
        MarkState.WARN,
    ]

    b3 = MarkBoard(text=sc)
    rm3 = RunMarks(b3, sc)
    dec = [SimpleNamespace(action=Action.CONFIRM, reason="r")] * 2
    rm3.show_plan([*stmts, ups], dec)
    waiting = {m.state for m in b3.marks} == {MarkState.WAITING}
    rm3.declined()
    out["declinar-es-cancelada"] = waiting and {m.state for m in b3.marks} == {MarkState.CANCELLED}

    class Note(SimpleNamespace):
        pass

    live = [Note(severity="error", raised_at=1.0), Note(severity="information", raised_at=2.0)]
    out["error-sobrevive-al-tope"] = toasts.pick_victim(live).severity == "information"
    return out


def _fb_sabotages() -> dict[str, tuple[Callable[[], Any], str]]:
    """Cada sabotaje rompe una pieza; la comprobación indicada tiene que detectarlo."""
    from unittest import mock

    from tdb_tui import marks as M
    from tdb_tui import toasts

    return {
        "target-todo-el-script": (
            lambda: mock.patch.object(
                M,
                "target_of",
                lambda sts, text: M.Target(0, len(text), 0, text.count("\n")) if sts else None,
            ),
            "highlight-solo-su-sentencia",
        ),
        "marcas-sin-ajuste": (
            lambda: mock.patch.object(M.MarkBoard, "sync", lambda self, new: False),
            "editar-borra-solo-su-marca",
        ),
        "attention-ciega": (
            lambda: mock.patch.object(M, "attention_of", lambda report: None),
            "cero-filas-es-advertencia",
        ),
        "declinar-sin-efecto": (
            lambda: mock.patch.object(M.RunMarks, "declined", lambda self: None),
            "declinar-es-cancelada",
        ),
        "victima-el-error": (
            lambda: mock.patch.object(
                toasts, "pick_victim", lambda live: min(live, key=lambda n: n.raised_at)
            ),
            "error-sobrevive-al-tope",
        ),
    }


def run_feedback_pure() -> list[tuple[str, bool]]:
    return [(f"fb/{name}", ok) for name, ok in _fb_pure().items()]


def run_feedback_sabotage() -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    for name, (patcher, check) in _fb_sabotages().items():
        with patcher():
            broken = _fb_pure()
        out.append((f"fb/sabotaje-{name}", broken[check] is False))
    return out


async def _fb_wait(cond, pilot, timeout: float = 1.0) -> bool:
    """Espera una condición; False (no excepción) si no llega: el escenario decide el veredicto."""
    try:
        await wait_for(cond, pilot, timeout)
    except TimeoutError:
        return False
    return True


def _fb_margin(ed, y=0) -> str:
    return ed.render_line(y).text[1]


async def _fb_ui_run(opts: dict[str, Any], script: str, body) -> bool:
    with tempfile.TemporaryDirectory() as d:
        app = make_app(Path(d), FakeFactory(session_opts={"real_parse": True, **opts}))
        async with app.run_test(size=SIZE) as pilot:
            await _connect(app, pilot)
            ed = app.active_editor()
            ed.text = script
            ed.focus()
            await pilot.pause()
            ok = await body(app, pilot, ed, app.sessions["loc"])
            for sess in app.sessions.values():
                sess.release.set()
                sess.close()
            return bool(ok)


async def _fb_spinner(app, pilot, ed, s) -> bool:
    now = [100.0]
    app.now = lambda: now[0]
    s.release.clear()
    s.hold_at = 1
    ed.move_cursor((1, 2))
    await pilot.press("f5")
    if not await _fb_wait(lambda: ed.marks.animated, pilot):
        s.release.set()
        await wait_for(lambda: app.run_state is None, pilot)  # sin ejecución viva al salir
        return False
    a = (_fb_margin(ed, 1), ed.render_line(1).text.rstrip()[-4:])
    now[0] += 3.2
    app.anim_tick()
    b = (_fb_margin(ed, 1), ed.render_line(1).text.rstrip()[-4:])
    right_line = _fb_margin(ed, 0) == " " and _fb_margin(ed, 2) == " "
    s.release.set()
    await wait_for(lambda: app.run_state is None, pilot)
    await settle(app, pilot)
    spinning = (
        a[0] not in " \u25cf\u2713\u2717\u2298\u26a0"
    )  # la marca es un spinner, no un estado final
    return (
        spinning
        and a != b
        and b[1].endswith("3 s")
        and right_line
        and _fb_margin(ed, 1) == "\u2713"
    )


async def _fb_tick_lines(app, pilot, ed, s) -> bool:
    from textual.geometry import Region

    s.release.clear()
    s.hold_at = 1
    ed.move_cursor((1, 2))
    await pilot.press("f5")
    await wait_for(lambda: ed.marks.animated, pilot)
    seen: list[Any] = []
    real = ed.refresh

    def spy(*regions, **kw):
        seen.append(regions)
        return real(*regions, **kw)

    ed.refresh = spy
    app.anim_tick()
    ed.refresh = real
    s.release.set()
    await wait_for(lambda: app.run_state is None, pilot)
    return bool(seen) and all(
        len(r) == 1 and isinstance(r[0], Region) and r[0].height == 1 for r in seen
    )


async def _fb_guard(app, pilot, ed, s) -> bool:
    await pilot.press("f5")
    await wait_screen(app, pilot, ConfirmRunModal)
    waiting = _fb_margin(ed) == "\u26a0" and s.run_calls == []
    await pilot.click("#cancel")
    await settle(app, pilot)
    return waiting and _fb_margin(ed) == "\u2298" and s.run_calls == []


async def _fb_block(app, pilot, ed, s) -> bool:
    await pilot.press("f5")
    await wait_screen(app, pilot, BlockedModal)
    return _fb_margin(ed) == "\U0001f6e1" and s.run_calls == []


async def _fb_script3(app, pilot, ed, s) -> bool:
    app.on_failure = OnFailure.CONTINUE
    await pilot.press("f6")
    await settle(app, pilot)
    await wait_for(lambda: app.run_state is None, pilot)
    await settle(app, pilot)
    return [_fb_margin(ed, y) for y in range(3)] == ["\u2713", "\u2717", "\u2713"]


async def _fb_persist(app, pilot, ed, s) -> bool:
    for row in (0, 2):
        ed.move_cursor((row, 1))
        await pilot.press("f5")
        await settle(app, pilot)
        await wait_for(lambda: app.run_state is None, pilot)
        await settle(app, pilot)
    kept = [_fb_margin(ed, y) for y in range(3)] == ["\u2713", " ", "\u2713"]
    ed.insert("z", (0, 2))
    await pilot.pause()
    return kept and [_fb_margin(ed, y) for y in range(3)] == [" ", " ", "\u2713"]


async def _fb_highlight(app, pilot, ed, s) -> bool:
    from tdb_tui.marks import target_of

    text = ed.text
    rng = random.Random(SEED + 5)
    cuts = [i for i, ch in enumerate(text) if ch in ";\n"]
    positions = sorted({0, len(text), *rng.sample(cuts, min(10, len(cuts)))})
    positions += [c + 1 for c in cuts[:6]]
    for pos in positions:
        row, col = ed.document.get_location_from_index(min(pos, len(text)))
        ed.move_cursor((row, col))
        await pilot.pause()
        app._compute_target(ed)
        await settle(app, pilot)
        ran = s.plan(text, Scope.CURSOR, cursor=min(pos, len(text))).statements
        if ed.target != target_of(ran, text):
            return False
    return True


async def _fb_toasts(app, pilot, ed, s) -> bool:
    from textual.widgets._toast import Toast

    app.notify("fallo grave", severity="error")
    for i in range(50):
        app.notify(f"info {i}")
    await pilot.pause()
    await pilot.pause()
    shown = [n.message for n in app._notifications]
    capped = len(shown) <= 3 and len(app.screen.query(Toast)) <= 3
    kept = "fallo grave" in shown
    app._notifications.clear()
    app._toast_last.clear()
    for _ in range(3):
        app.notify("200 filas")
        await pilot.pause()
    merged = [n.message for n in app._notifications] == ["200 filas ×3"]
    app._notifications.clear()
    app._toast_last.clear()
    for _ in range(3):
        app.notify("otra vez", severity="error")
        await pilot.pause()
    errors_alone = [n.message for n in app._notifications] == ["otra vez"] * 3
    return capped and kept and merged and errors_alone and len(app.notifications_log) >= 57


FB_UI: dict[str, tuple[dict[str, Any], str, Any]] = {
    "spinner-y-contador": ({}, "select 0;\nselect 1;\nselect 2;", _fb_spinner),
    "tick-solo-lineas": ({}, "select 0;\nselect 1;\nselect 2;", _fb_tick_lines),
    "confirmacion-declinada": (
        {"forced": Forced(Action.CONFIRM, reason="r")},
        "delete from t;",
        _fb_guard,
    ),
    "bloqueo-guard": ({"forced": Forced(Action.BLOCK, reason="regla")}, "drop table t;", _fb_block),
    "script-de-3": ({"fail_on": "bad"}, "select 1;\nselect bad;\nselect 3;", _fb_script3),
    "marcas-persisten-y-se-borran": ({}, "select 1;\nselect 2;\nselect 3;", _fb_persist),
    "avisos-tope-3": ({}, "select 1;", _fb_toasts),
    "resalte-por-la-app": (
        {},
        "select 1;\nselect\n  2\nfrom t;\n\n-- c\nupdate t set a = 3;  select 4;\n",
        _fb_highlight,
    ),
}


def _fb_ui_outcome(name: str) -> bool | None:
    """True o False según el escenario; None si reventó (eso no cuenta como sabotaje detectado)."""
    opts, script, body = FB_UI[name]
    try:
        return asyncio.run(_fb_ui_run(opts, script, body))
    except Exception:  # noqa: BLE001
        return None


def run_feedback_ui(name: str) -> list[tuple[str, bool]]:
    return [(f"fb-ui/{name}", _fb_ui_outcome(name) is True)]


def _fb_ui_sabotages() -> dict[str, tuple[Callable[[], Any], str]]:
    from unittest import mock

    from tdb_tui import exec_feedback, toasts
    from tdb_tui.app import TdbApp
    from tdb_tui.exec_feedback import ExecFeedback
    from tdb_tui.marks import Target
    from tdb_tui.widgets import SqlEditor

    real_request = TdbApp._request

    def shifted(self, ed, all_):
        req = real_request(self, ed, all_)
        return Request(req.script, req.scope, req.start, req.end, req.cursor + 1, req.on_failure)

    return {
        "tick-refresca-todo": (
            lambda: mock.patch.object(SqlEditor, "tick", lambda self: self.refresh()),
            "tick-solo-lineas",
        ),
        "sin-marca-de-espera": (
            lambda: mock.patch.object(ExecFeedback, "marks_waiting", lambda self, run, plan: None),
            "confirmacion-declinada",
        ),
        "sin-spinner-en-marcas": (
            lambda: mock.patch.object(ExecFeedback, "marks_event", lambda self, run, ev: None),
            "spinner-y-contador",
        ),
        "resalte-todo-el-script": (
            lambda: mock.patch.object(
                exec_feedback,
                "target_of",
                lambda sts, text: Target(0, len(text), 0, text.count("\n")) if sts else None,
            ),
            "resalte-por-la-app",
        ),
        "resalte-con-cursor-corrido": (
            lambda: mock.patch.object(TdbApp, "_request", shifted),
            "resalte-por-la-app",
        ),
        "tope-de-avisos-99": (
            lambda: mock.patch.object(toasts, "MAX_VISIBLE", 99),
            "avisos-tope-3",
        ),
        "fusionar-errores": (
            lambda: mock.patch.object(toasts, "mergeable", lambda sev: True),
            "avisos-tope-3",
        ),
        "victima-el-error": (
            lambda: mock.patch.object(
                toasts, "pick_victim", lambda live: min(live, key=lambda n: n.raised_at)
            ),
            "avisos-tope-3",
        ),
    }


def run_feedback_ui_sabotage(name: str) -> list[tuple[str, bool]]:
    patcher, target = _fb_ui_sabotages()[name]
    with patcher():
        broken = _fb_ui_outcome(target)
    return [(f"fb-ui/sabotaje-{name}", broken is False)]


# ------------------------------------------ (g) comentar, líneas compartidas y registro

LINE_CASES = 400
LINE_POOL = (
    "",
    "   ",
    "select 1;",
    "    from t",
    "\twhere x = '--';",
    "x -- cola",
    "-- a",
    "--a",
    "  -- b",
    "--",
    "# c",
    "/* d */",
    "// e",
    "//f",
    "  )",
)
ENGINES = (Engine.MYSQL, Engine.MARIADB, Engine.POSTGRESQL, Engine.MONGODB, None)


def _is_comment(line: str, engine: Engine | None) -> bool:
    """Oráculo independiente de `comment.is_commented`: regla léxica de cada motor."""
    if engine is Engine.MONGODB:
        return re.match(r"\s*//", line) is not None
    if engine is Engine.POSTGRESQL:
        return re.match(r"\s*--", line) is not None
    return re.match(r"\s*--(?:[\x00-\x20]|$)", line) is not None


def _comment_case(rng: random.Random, engine: Engine | None) -> bool:
    lines = [rng.choice(LINE_POOL) for _ in range(rng.randint(1, 7))]
    if rng.random() < 0.3:  # tramos ya comentados enteros
        lines = [rng.choice(["-- a", "  -- b", "--", "// e", "  //f", ""]) for _ in lines]
    first = rng.randrange(len(lines))
    last = rng.randrange(first, len(lines))
    edits = comment.toggle_edits(lines, first, last, engine)
    out = comment.apply_edits(lines, edits)
    span = [r for r in range(first, last + 1) if lines[r].strip()]
    outside = all(out[r] == lines[r] for r in range(len(lines)) if r not in span)
    marker = "//" if engine is Engine.MONGODB else "--"
    if span and all(_is_comment(lines[r], engine) for r in span):
        right = all(
            out[r] in (lines[r].replace(marker + " ", "", 1), lines[r].replace(marker, "", 1))
            and len(out[r]) < len(lines[r])
            for r in span
        )
    else:
        indent = min((len(lines[r]) - len(lines[r].lstrip()) for r in span), default=0)
        right = all(
            out[r] == lines[r][:indent] + marker + " " + lines[r][indent:] for r in span
        ) and all(_is_comment(out[r], engine) for r in span)
        back = comment.apply_edits(out, comment.toggle_edits(out, first, last, engine))
        right = right and back == lines
    original, wanted = "\n".join(lines), "\n".join(out)
    vim = VimEngine(original, (rng.randrange(len(lines)), 0))
    comment.type_edits(vim, edits)
    typed = vim.text == wanted and vim.mode is Mode.NORMAL and not vim.internal_errors
    if edits:
        vim.feed(".")
        typed = typed and vim.text == wanted
        vim.feed("u")
        typed = typed and vim.text == original
    return outside and right and typed


def run_comment() -> list[tuple[str, bool]]:
    out = []
    for i in range(LINE_CASES):
        engine = ENGINES[i % len(ENGINES)]
        rng = random.Random(SEED + 9000 + i)  # noqa: S311
        out.append((f"comentar/{i}/{engine}", _comment_case(rng, engine)))
    return out


ATTENTION_ORACLE = "error blocked warn waiting running queued cancelled ok".split()


def run_shared_lines() -> list[tuple[str, bool]]:
    """Varias sentencias por línea: ninguna se pierde y manda la de mayor atención."""
    out = []
    for i in range(200):
        rng = random.Random(SEED + 9500 + i)  # noqa: S311
        count = rng.randint(2, 6)
        parts = [f"select {n};" for n in range(count)]
        text = " ".join(parts)
        board = marks.MarkBoard(text=text)
        states = [rng.choice(list(marks.MarkState)) for _ in range(count)]
        start = 0
        for n, (part, state) in enumerate(zip(parts, states, strict=True)):
            timed = state in (marks.MarkState.OK, marks.MarkState.ERROR, marks.MarkState.WARN)
            board.add(
                text,
                start,
                start + len(part),
                state,
                elapsed=(n + 1) / 1000 if timed else None,
                detail=f"d{n}" if state in marks.HOT else "",
            )
            start += len(part) + 1
        found = board.by_row()[0]
        worst = min((s.value for s in states), key=ATTENTION_ORACLE.index)
        tail = "".join(t for t, _ in marks.tail_pieces(found, 0.0, lambda _m: "?"))
        times = [f"{int(m.elapsed * 1000)} ms" for m in found if m.elapsed is not None]
        details = [f"{n}) {m.detail}" for n, m in enumerate(found, 1) if m.detail]
        shown = all(part in tail for part in times + details)
        silent = not times and not details
        ok = (
            len(found) == count
            and board.first_rows()[0].state.value == worst
            and len(board.on_row(0)) == count
            and (tail == "" if silent else shown)
        )
        out.append((f"linea/{i}", ok))
    return out


def run_literal_log() -> list[tuple[str, bool]]:
    """El registro nunca lleva controles ni la contraseña de la sentencia."""
    out = []
    at = datetime(2026, 1, 2, 3, 4, 5, 6000, tzinfo=UTC)
    noise = "\x00\x07\x1b\x7f\x9b\u202e\u2028\r\n\t[/]x "
    for i in range(120):
        rng = random.Random(SEED + 9800 + i)  # noqa: S311
        junk = "".join(rng.choice(noise) for _ in range(rng.randint(1, 30)))
        password = "Zq" + "".join(rng.choice("abc123") for _ in range(8))
        sql = f"CREATE USER u{i} IDENTIFIED BY '{password}'; -- {junk}"
        shown, secret = runlog.masked(sql)
        entry = runlog.started_entry(at, junk, shown) + "\n"
        entry += runlog.finished_entry(
            at, "[1/1]", i / 1000, error=f"{junk} {sql}", warnings=(junk,), secret=secret
        )
        clean = UNSAFE_RE.search(entry.replace("\n", "")) is None
        stamped = entry.startswith("2026-01-02 03:04:05.006  ")
        out.append((f"registro/{i}", clean and stamped and password not in entry))
    return out


def run_progress_sabotage() -> list[tuple[str, bool]]:
    from unittest import mock

    sabotages = {
        "guiones-sin-espacio-en-mysql": (
            mock.patch.object(
                comment, "is_commented", lambda line, e: line.lstrip().startswith(("--", "//"))
            ),
            run_comment,
        ),
        "gana-la-ultima-de-la-linea": (
            mock.patch.object(marks, "dominant", lambda found: found[-1]),
            run_shared_lines,
        ),
        "registro-sin-enmascarar": (
            mock.patch.object(runlog, "masked", lambda sql: (sql, False)),
            run_literal_log,
        ),
    }
    out = []
    for name, (patcher, check) in sabotages.items():
        with patcher:
            broken = check()
        out.append((f"progreso/sabotaje-{name}", not all(ok for _, ok in broken)))
    return out


# ------------------------------------------------------------------ agregado


def _report(cases: list[tuple[str, bool]]) -> dict[str, Any]:
    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "schema_version": SCHEMA_VERSION,
        "total": len(cases),
        "passed": passed,
        "rate": passed / len(cases) if cases else 0.0,
        "threshold": THRESHOLD,
        "failed": [name for name, ok in cases if not ok],
        "stats": dict(STATS),
    }


def run() -> dict[str, Any]:
    cases: list[tuple[str, bool]] = []
    for shard in range(FLOW_SHARDS):
        cases += run_flow_shard(shard)
    for shard in range(UI_SHARDS):
        cases += run_ui_shard(shard)
    for shard in range(KEYMAP_SHARDS):
        cases += run_keymap_shard(shard)
    for shard in range(REMEMBER_SHARDS):
        cases += run_remember_shard(shard)
    for shard in range(PH5_SHARDS):
        cases += run_ph5_shard(shard)
    cases += run_completion_stall()
    cases += run_responsiveness()
    cases += run_structure()
    cases += run_mongo_explain()
    cases += run_mongo_ui()
    cases += run_comment() + run_shared_lines() + run_literal_log() + run_progress_sabotage()
    cases += run_feedback_pure() + run_feedback_sabotage()
    for name in FB_UI:
        cases += run_feedback_ui(name)
    for name in _fb_ui_sabotages():
        cases += run_feedback_ui_sabotage(name)
    for name in NOTIFY_ACTIONS:
        cases += run_notify(name)
    for name in REGRESSIONS:
        cases += run_regression(name)
    return _report(cases)


def main() -> int:
    report = run()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(f"tui evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    print(f"  receptividad: {report['stats']}")
    for name in report["failed"][:30]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())

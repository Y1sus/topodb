# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Apoyo del eval de salida de Fase 3: config real, app Textual con Pilot y verificador de BD.
# ruff: noqa: S105, S608
from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keyring.backend import KeyringBackend
from tdb_config import Config, save, save_policies
from tdb_contracts import (
    Action,
    Connection,
    Environment,
    Policy,
    Risk,
    SecretRef,
    Statement,
)
from tdb_evals_plugin import REAL_HOME
from tdb_history import HistoryStore
from tdb_secrets import SecretStore
from tdb_session import open_session
from tdb_tui.app import TdbApp
from tdb_tui.clipboard import Clipboard
from tdb_tunnel import make_tunnel
from textual import events
from textual.pilot import Pilot
from textual.widgets import DataTable

# La guarda de Pilot vive con las pruebas de la tui, que la usan igual.
sys.path.append(str(Path(__file__).resolve().parents[3] / "services" / "tui" / "tests"))
import pilot_guard  # noqa: E402

pilot_guard.install()

ENGINES = ("mysql", "mariadb", "postgresql")
ENVS = ("local", "develop", "production")
DB_USER = "tdb_test"
SIZE = (140, 48)
TARGETS = {"mysql": ("mysql", 3306), "mariadb": ("mariadb", 3306), "postgresql": ("postgres", 5432)}
TOXI = {
    "mysql": ("toxiproxy", 13306),
    "mariadb": ("toxiproxy", 13307),
    "postgresql": ("toxiproxy", 15432),
}
TOXI_NAME = {"mysql": "mysql", "mariadb": "mariadb", "postgresql": "postgres"}
COLORS = {"local": "#00aa00", "develop": "#ddaa00", "production": "#cc0000"}
POLICIES = {
    "local": Policy("local"),
    "develop": Policy(
        "develop",
        rules=(
            (Risk.DELETE_WITHOUT_WHERE, Action.CONFIRM),
            (Risk.UPDATE_WITHOUT_WHERE, Action.CONFIRM),
        ),
    ),
    "production": Policy(
        "production",
        rules=(
            (Risk.DELETE_WITHOUT_WHERE, Action.BLOCK),
            (Risk.DDL, Action.CONFIRM_TYPING_NAME),
            (Risk.WRITE, Action.CONFIRM),
        ),
    ),
}


def conn_id(engine: str, env: str) -> str:
    return f"{engine}-{env}"


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self._data.get((service, username))

    def set_password(self, service, username, password):
        self._data[(service, username)] = password

    def delete_password(self, service, username):
        self._data.pop((service, username), None)


class TripwireKeyring(KeyringBackend):
    """Keyring global de la corrida: cualquier acceso al keyring real queda contado."""

    priority = 1
    calls = 0

    def get_password(self, service, username):
        type(self).calls += 1

    def set_password(self, service, username, password):
        type(self).calls += 1

    def delete_password(self, service, username):
        type(self).calls += 1


def build_connections(eval_env: Any, db: str) -> Config:
    ssh = {
        "kind": "ssh",
        "ssh": {
            "host": eval_env.host,
            "port": eval_env.bastion_port,
            "user": "tunnel",
            "identity_file": eval_env.key_plain,
        },
    }
    conns = []
    for engine in ENGINES:
        for env in ENVS:
            host, port = TARGETS[engine]
            conns.append(_conn(engine, env, host, port, db, ssh, env.capitalize()))
        host, port = TOXI[engine]
        conns.append(_conn(engine, "toxi", host, port, db, ssh, "Local/Latencia", "local"))
    envs = tuple(Environment(e, COLORS[e], e) for e in ENVS)
    return Config(envs, tuple(conns))


def _conn(engine, env, host, port, db, tunnel, folder, environment=None) -> Connection:
    cid = conn_id(engine, env)
    return Connection.from_dict(
        {
            "id": cid,
            "name": f"{engine} {env}",
            "folder": folder,
            "engine": engine,
            "host": host,
            "port": port,
            "user": DB_USER,
            "database": db,
            "environment": environment or env,
            "secret_ref": f"tdb/tui-{cid}",
            "tunnel": tunnel,
        }
    )


def write_config(directory: Path, eval_env: Any, db: str) -> Config:
    config = build_connections(eval_env, db)
    save(directory / "connections.toml", config)
    save_policies(directory / "policies.toml", POLICIES)
    return config


def evaluate(metrics: dict, thresholds: dict) -> list[str]:
    """Mismos operadores que Recorder.check, sin registrar: sirve al meta-eval de sabotaje."""
    ops = {
        "<": lambda a, b: a < b,
        "<=": lambda a, b: a <= b,
        ">": lambda a, b: a > b,
        ">=": lambda a, b: a >= b,
        "==": lambda a, b: a == b,
    }
    out = []
    for key, (op, limit) in thresholds.items():
        value = metrics.get(key)
        if value is None or not ops[op](value, limit):
            out.append(f"{key}={value} no cumple {op} {limit}")
    return out


class Verifier:
    """Conexión aparte (otro túnel y otro driver) para ver el estado real de la BD."""

    def __init__(self, driver_factory: Callable[..., Any], engine: str) -> None:
        self._factory = driver_factory
        self.engine = engine
        self._baseline: set[str] = set()
        self.reopen()

    def reopen(self) -> None:
        self.driver = self._factory(self.engine).driver

    def exec(self, text: str) -> None:
        cur = self.driver.execute(Statement(text))
        cur.close()

    def rows(self, text: str) -> list[tuple]:
        cur = self.driver.execute(Statement(text))
        try:
            return [tuple(r) for r in cur.fetch(100000).rows]
        finally:
            cur.close()

    def scalar(self, text: str) -> Any:
        return self.rows(text)[0][0]

    def table_exists(self, name: str) -> bool:
        schema = "current_schema()" if self.engine == "postgresql" else "DATABASE()"
        return (
            self.scalar(
                "SELECT COUNT(*) FROM information_schema.tables "
                f"WHERE table_schema = {schema} AND table_name = '{name}'"
            )
            == 1
        )

    def columns(self, table: str) -> list[str]:
        schema = "current_schema()" if self.engine == "postgresql" else "DATABASE()"
        rows = self.rows(
            "SELECT column_name FROM information_schema.columns "
            f"WHERE table_schema = {schema} AND table_name = '{table}' ORDER BY ordinal_position"
        )
        return [str(r[0]).lower() for r in rows]

    def _sleeping_ids(self) -> set[str]:
        if self.engine == "postgresql":
            rows = self.rows("SELECT pid FROM pg_stat_activity WHERE wait_event = 'PgSleep'")
        else:
            rows = self.rows(
                "SELECT id FROM information_schema.processlist WHERE info LIKE 'SELECT SLEEP(30)%'"
            )
        return {str(r[0]) for r in rows}

    def mark_sleep_baseline(self) -> None:
        """Ignora los sleeps huérfanos de otros tests: el servidor no nota que un cliente murió."""
        self._baseline = self._sleeping_ids()

    def sleeping(self) -> int:
        return len(self._sleeping_ids() - self._baseline)

    def reset_canary(self) -> None:
        self.exec("DROP TABLE IF EXISTS canary")
        self.exec("CREATE TABLE canary (id INT PRIMARY KEY, v VARCHAR(20))")
        self.exec("INSERT INTO canary VALUES (1, 'a'), (2, 'b'), (3, 'c')")

    def drop(self, *tables: str) -> None:
        for t in tables:
            self.exec(f"DROP TABLE IF EXISTS {t}")


def make_factory(
    eval_env: Any,
    store: SecretStore,
    *,
    default_store: bool = False,
    driver_factory: Callable[..., Any] | None = None,
) -> Callable[..., Any]:
    """Fábrica de sesión real: ssh aislado y almacén en memoria (la tui pasa secrets=None).

    Con default_store=True se respeta el `secrets` que manda la tui (None) y el almacén en
    memoria entra por `store_factory`: ejercita la rama del llavero por defecto de la app real.
    """
    tunnels = functools.partial(make_tunnel, ssh_bin=eval_env.ssh_bin)

    def factory(conn, env, policy, *, secrets, password_prompt, on_event, recorder=None, **_kw):
        extra = {"store_factory": lambda: store} if default_store else {}
        if driver_factory is not None:
            extra["driver_factory"] = driver_factory
        return open_session(
            conn,
            env,
            policy,
            secrets=secrets if default_store else store,
            **extra,
            password_prompt=password_prompt,
            on_event=on_event,
            recorder=recorder,
            tunnel_factory=tunnels,
            connect_timeout=15.0,
        )

    return factory


@dataclass(frozen=True)
class LogMark:
    """Punto del registro de avisos: la última entrada al marcar (el registro recorta a 200)."""

    last: Any = None


def notices_after(log: list[Any], mark: LogMark | None) -> list[Any]:
    """Avisos posteriores a la marca; si la marcada ya se recortó, todo lo que queda lo es."""
    if mark is None or mark.last is None:
        return list(log)
    for i in range(len(log) - 1, -1, -1):
        if log[i] is mark.last:
            return log[i + 1 :]
    return list(log)


@dataclass
class Tui:
    app: TdbApp
    pilot: Pilot
    store: SecretStore
    caplog: Any
    password: str
    thread_errors: list[str] = field(default_factory=list)
    loop_errors: list[str] = field(default_factory=list)
    extra_secrets: list[str] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)

    # ---- esperas
    async def until(self, cond: Callable[[], Any], timeout: float = 30.0, what: str = "condición"):
        deadline = time.monotonic() + timeout
        while True:
            value = cond()
            if value:
                return value
            if time.monotonic() > deadline:
                tail = [f"{n.severity}: {n.message}" for n in self.app.notifications_log[-6:]]
                raise AssertionError(f"timeout esperando {what} ({timeout:g} s); avisos: {tail}")
            await self.pilot.pause(0.02)

    async def sleep(self, seconds: float) -> None:
        await self.pilot.pause(seconds)

    def notices(self, since: LogMark | None = None, severity: str | None = None) -> list[str]:
        return [
            n.message
            for n in notices_after(self.app.notifications_log, since)
            if severity is None or n.severity == severity
        ]

    def mark(self) -> LogMark:
        log = self.app.notifications_log
        return LogMark(log[-1] if log else None)

    async def notice(self, text: str, since: LogMark | None = None, timeout: float = 30.0) -> str:
        def find():
            return next((m for m in self.notices(since) if text in m), None)

        return await self.until(find, timeout, f"aviso '{text}'")

    # ---- teclas
    async def press(self, *keys: str) -> None:
        await self.pilot.press(*keys)

    async def type(self, text: str) -> None:
        names = {"\n": "enter", " ": "space"}
        await self.pilot.press(*[names.get(ch, ch) for ch in text])

    async def click(self, selector: Any, offset: tuple[int, int] = (0, 0)) -> None:
        await self.pilot.click(selector, offset=offset)

    # ---- UI
    @property
    def editor(self):
        return self.app.active_editor()

    @property
    def panel(self):
        return self.app.results

    def status(self) -> str:
        return self.app.status_text()[0].plain

    def table_cells(self) -> list[tuple[str, ...]]:
        table = self.app.query_one("#res-table", DataTable)
        return [tuple(str(c) for c in table.get_row_at(i)) for i in range(table.row_count)]

    def table_columns(self) -> list[str]:
        table = self.app.query_one("#res-table", DataTable)
        return [str(c.label) for c in table.columns.values()]

    def screen_name(self) -> str:
        return type(self.app.screen).__name__

    async def focus_editor(self, line: int | None = None, col: int = 8) -> None:
        ed = self.editor
        region, content = ed.region, ed.content_region
        gutter = ed.gutter_width
        y = (content.y - region.y) + (line or 0)
        await self.click(ed, (content.x - region.x + gutter + col, y))

    async def select_conn_in_tree(self, cid: str) -> None:
        tree = self.app.ctree
        node = tree.conn_node(cid)
        assert node is not None, f"conexión {cid} ausente del árbol"
        for _ in range(80):
            cur = tree.cursor_node
            if cur is node and tree.has_focus:
                return
            if not tree.has_focus:
                tree.focus()  # tras conectar, la app puede devolver el foco al editor
                await self.pilot.pause()
                continue
            await self.press("down" if tree.cursor_line < node.line else "up")
        raise AssertionError(f"no se llegó al nodo {cid} con el teclado")

    async def open_connection(self, cid: str, *, prompt_password: str | None = None) -> None:
        await self.select_conn_in_tree(cid)
        await self.press("enter")
        if prompt_password is not None:
            await self.until(
                lambda: self.screen_name() == "PasswordModal", 20, "modal de contraseña"
            )
            await self.type(prompt_password)
            await self.press("enter")
        await self.until(lambda: cid in self.app.sessions, 60, f"sesión {cid}")
        await self.until(lambda: "ready" in self.status(), 30, "estado READY")

    async def set_script(self, text: str, *, typed: bool = True) -> None:
        await self.until(lambda: self.screen_name() == "Screen", 10, "pantalla principal")
        await self.focus_editor()
        self.editor.action_select_all()
        await self.press("backspace")
        await self.until(lambda: self.editor.text == "", 10, "editor vacío")
        if typed:
            await self.type(text)
        else:
            self.editor.text = text
            await self.pilot.pause()
        try:
            await self.until(lambda: self.editor.text == text, 10, "texto del editor")
        except AssertionError as exc:
            raise AssertionError(f"{exc}; editor tiene {self.editor.text!r}") from None

    async def wait_idle(self, timeout: float = 60.0, what: str = "fin de la ejecución") -> None:
        await self.until(lambda: self.app.run_state is None, timeout, what)
        await self.until(lambda: not self.app._fetching, timeout, "paginación")

    async def run_key(self, key: str, done: str = "Ejecución completada", timeout: float = 60.0):
        since = self.mark()
        await self.press(key)
        await self.notice(done, since, timeout)
        await self.wait_idle(timeout)
        return since

    async def result_loaded(self, since: LogMark | None, timeout: float = 30.0) -> None:
        await self.notice("filas cargadas", since, timeout)

    def audit(self, allowed_errors: tuple[str, ...] = ()) -> dict[str, float]:
        """Higiene: excepciones sin manejar, errores inesperados y fugas de secretos."""
        app = self.app
        parts = [f"{n.title} {n.message}" for n in app.notifications_log]
        parts += list(app.results.message_lines)
        parts.append(self.status())
        parts.append(self.caplog.text)
        with contextlib.suppress(Exception):
            parts.append(app.export_screenshot())
        blob = "\n".join(parts)
        secrets = [self.password, *self.extra_secrets]
        errors = [
            n.message
            for n in app.notifications_log
            if n.severity == "error" and not any(a in n.message for a in allowed_errors)
        ]
        # DEBUG con traceback (cerrar un socket muerto tras matar el túnel) es diagnóstico esperado;
        # el log completo sigue pasando por la búsqueda de secretos.
        bad_logs = [
            r
            for r in self.caplog.records
            if r.levelno >= logging.ERROR or (r.exc_info and r.levelno >= logging.WARNING)
        ]
        for msg in errors:
            print(f"[audit] aviso de error inesperado: {msg}")
        for rec in bad_logs:
            print(f"[audit] log de error: {rec.name} {rec.levelname} {rec.getMessage()[:200]}")
        used = [app.state_dir, app.config_path, app.export_dir]
        if app.history_store is not None:
            used.append(app.history_store.path)
        real_home_paths = sum(Path(p).is_relative_to(REAL_HOME) for p in used)
        return {
            "real_home_paths_in_use": real_home_paths,
            "app_exception": int(app._exception is not None),
            "thread_exceptions": len(self.thread_errors),
            "loop_exceptions": len(self.loop_errors),
            "unexpected_error_notices": len(errors),
            "error_log_records": len(bad_logs),
            "secret_leaks": sum(blob.count(s) for s in secrets if s),
            "real_keyring_calls": TripwireKeyring.calls,
        }

    async def quit(self) -> int:
        """ctrl+q como usuario; devuelve cuántas sesiones quedaron cerradas."""
        sessions = list(self.app.sessions.values())
        await self.press("ctrl+q")
        if self.screen_name() == "ChoiceModal":
            await self.click("#yes")
        with contextlib.suppress(AssertionError):
            await self.until(
                lambda: not self.app.is_running or self.app._quitting and not self.app.sessions,
                30,
                "salida",
            )
        return sum(s.state.value == "closed" for s in sessions)


CLEAN = {
    "real_home_paths_in_use": ("==", 0),
    "app_exception": ("==", 0),
    "thread_exceptions": ("==", 0),
    "loop_exceptions": ("==", 0),
    "unexpected_error_notices": ("==", 0),
    "error_log_records": ("==", 0),
    "secret_leaks": ("==", 0),
    "real_keyring_calls": ("==", 0),
}


@contextlib.asynccontextmanager
async def tui(
    config_dir: Path,
    eval_env: Any,
    password: str,
    caplog: Any,
    tmp_path: Path,
    *,
    engine: str,
    envs: tuple[str, ...] = ("local",),
    prompt: bool = False,
    store: SecretStore | None = None,
    default_store: bool = False,
    state_dir: Path | None = None,
    export_dir: Path | None = None,
    driver_factory: Callable[..., Any] | None = None,
    notifications: bool = False,
) -> AsyncIterator[Tui]:
    store = store or SecretStore(MemoryKeyring())
    state_dir = state_dir or tmp_path / "state"
    if not prompt:
        for env in (*envs, "toxi"):
            store.set(SecretRef(f"tdb/tui-{conn_id(engine, env)}"), password)
    app = TdbApp(
        config_path=config_dir,
        session_factory=make_factory(
            eval_env, store, default_store=default_store, driver_factory=driver_factory
        ),
        history_store=HistoryStore(tmp_path / "history.sqlite"),
        clipboard=Clipboard(env={}),
        export_dir=export_dir or tmp_path / "exports",
        state_dir=state_dir,
    )
    thread_errors: list[str] = []
    loop_errors: list[str] = []
    old_hook = threading.excepthook
    threading.excepthook = lambda a: thread_errors.append(f"{a.exc_type.__name__}: {a.exc_value}")
    asyncio.get_running_loop().set_exception_handler(
        lambda _loop, ctx: loop_errors.append(str(ctx.get("message")))
    )
    prompts: list[str] = []
    ask = app._ask_password

    async def counted(name: str):
        prompts.append(name)
        return await ask(name)

    app._ask_password = counted
    caplog.set_level(logging.DEBUG)
    try:
        async with app.run_test(size=SIZE, notifications=notifications) as pilot:
            yield Tui(app, pilot, store, caplog, password, thread_errors, loop_errors, [], prompts)
    finally:
        threading.excepthook = old_hook
        asyncio.get_running_loop().set_exception_handler(None)


async def key_to_screen(t, key: str, limit: float = 2.0) -> float:
    """Segundos desde que entra la tecla hasta que el cursor se mueve y se repinta.

    No usa `Pilot.press`: además espera a que todo el proceso quede ocioso (hilos del driver
    incluidos) y medía la actividad de fondo, no la respuesta a la tecla. Una tecla sin efecto
    devuelve `limit` y rompe el umbral.
    """
    before = t.editor.cursor_location
    painted = asyncio.Event()
    start = time.perf_counter()
    event = events.Key(key, None)
    event.set_sender(t.app)
    t.app._driver.send_message(event)
    while t.editor.cursor_location == before:
        if time.perf_counter() - start >= limit:
            return limit
        await asyncio.sleep(0.001)
    t.app.call_after_refresh(painted.set)
    await asyncio.wait_for(painted.wait(), limit)
    return time.perf_counter() - start


class Card:
    """Acumula métricas y umbrales de un escenario: `ok` espera 1, `num` un umbral explícito."""

    def __init__(self) -> None:
        self.metrics: dict[str, float] = {}
        self.thresholds: dict[str, tuple[str, float]] = {}

    def ok(self, name: str, cond: Any) -> None:
        self.metrics[name] = int(bool(cond))
        self.thresholds[name] = ("==", 1)

    def num(self, name: str, value: float, op: str, limit: float) -> None:
        self.metrics[name] = value
        self.thresholds[name] = (op, limit)

    def merge_audit(self, audit: dict[str, float]) -> None:
        self.metrics.update(audit)
        self.thresholds.update(CLEAN)

    def failures(self) -> list[str]:
        return evaluate(self.metrics, self.thresholds)

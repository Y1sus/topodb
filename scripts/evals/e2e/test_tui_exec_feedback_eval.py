# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval real de marcas, barra de actividad y avisos (P2, P2b, P2c) con la tui real y los 4 motores.
# ruff: noqa: S105, S106, S608
from __future__ import annotations

import asyncio
import contextlib
import math
import re
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("tdb_tui")
import keyring.core  # noqa: E402
from exec_feedback_helpers import (  # noqa: E402
    BLOCK,
    CANCEL,
    ERR,
    HL_CORE,
    HL_MONGO,
    HL_POSITIONS,
    HL_POSITIONS_MONGO,
    HL_SQL,
    OK,
    SPIN,
    WAIT_TEXT,
    WARN,
    bar_clock,
    bar_glyph,
    margin_glyph,
    span_rows,
    split_tail,
    strip_badge,
    target_lines,
)
from keyring import set_keyring  # noqa: E402
from tdb_config import save_policies  # noqa: E402
from tdb_contracts import Action, Connection, Environment, Policy, Risk  # noqa: E402
from tdb_driver import open_driver  # noqa: E402
from tdb_tui import exec_feedback as tui_feedback  # noqa: E402
from tdb_tui import toasts as tui_toasts  # noqa: E402
from tdb_tui import widgets as tui_widgets  # noqa: E402
from tdb_tui.app import TdbApp  # noqa: E402
from tdb_tui.exec_feedback import ExecFeedback  # noqa: E402
from tdb_tui.marks import MarkBoard, MarkState, RunMarks, fmt_elapsed  # noqa: E402
from textual.geometry import Offset  # noqa: E402
from textual.widgets import Input, Tabs  # noqa: E402
from textual.widgets._toast import Toast  # noqa: E402
from tui_exit_helpers import (  # noqa: E402
    COLORS,
    ENGINES,
    POLICIES,
    Card,
    TripwireKeyring,
    Verifier,
    tui,
    write_config,
)

pytestmark = pytest.mark.eval

ALL_ENGINES = (*ENGINES, "mongodb")
MARK_BEFORE_NUMBER = hasattr(tui_widgets, "MARK_COLUMNS")
PASSWORD = "tdb_test_pw"
ROOT_PASSWORD = "tdb_root_pw"
IGNORED = ("Ejecución con errores", "bloqueada por la política")
SLOW_TARGET_S = 4.5
BURST = 20
BURST_ERRORS = (3, 6, 9, 12, 15, 18)
REGION_NAMES = ["#status", "#ctxbar", "#res-info", "#results", "#data-panel", "#editors"]
STRICT_DEVELOP = Policy(
    "develop",
    rules=(
        (Risk.DELETE_WITHOUT_WHERE, Action.CONFIRM_TYPING_NAME),
        (Risk.UPDATE_WITHOUT_WHERE, Action.CONFIRM),
        (Risk.DROP, Action.BLOCK),
    ),
)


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


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("TDB_DATA_DIR", str(tmp_path / "data"))


# ---- servidor: un adaptador por motor


class SentLog(list):
    """Textos que la sesión envió de verdad al driver (antes de la red)."""


class CountingDriver:
    """Envoltura del driver real que anota cada `execute`; el resto se delega sin tocar."""

    def __init__(self, driver: Any, log: SentLog) -> None:
        self._driver = driver
        self._log = log

    def execute(self, stmt: Any, **kw: Any) -> Any:
        self._log.append(stmt.text)
        return self._driver.execute(stmt, **kw)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._driver, name)


def counting_factory(log: SentLog):
    def factory(*a: Any, **k: Any) -> Any:
        return CountingDriver(open_driver(*a, **k), log)

    return factory


class Backend:
    """Sentencias, sondas y estado del servidor de un motor. Sin Textual."""

    def __init__(self, engine: str, ctx: Any, prefix: str = "fb_") -> None:
        self.engine, self.ctx, self.p = engine, ctx, prefix
        self.mongo = engine == "mongodb"
        self._base: set[int] = set()
        self.t, self.audit = f"{prefix}t", f"{prefix}audit"
        self.scratch, self.missing = f"{prefix}scratch", f"{prefix}missing"
        self.v: Verifier | None = ctx.verifier(engine) if not self.mongo else None
        self.m = ctx.mdb if self.mongo else None
        self.slow_tag = f"{prefix}slow" if self.mongo else f"{prefix}slow5"
        self.long_tag = f"{prefix}long" if self.mongo else f"{prefix}long30"
        self.err_token = "Unrecognized" if self.mongo else self.missing
        if self.mongo:
            t = self.t
            self.sel = f"db.{t}.find({{}}).sort({{_id: 1}})"
            self.ins = f"db.{t}.insertOne({{_id: 4, v: 'd'}})"
            self.bad = f"db.{t}.aggregate([{{$badstage: 1}}])"
            self.upd0 = f"db.{t}.updateMany({{_id: 999}}, {{$set: {{v: 'z'}}}})"
            self.drop = f"db.{self.scratch}.drop()"
            self.del_all = f"db.{t}.deleteMany({{}})"
            self.del_one = f"db.{t}.deleteMany({{_id: 4}})"
            self.slow5 = self._lookup(self.slow_tag)
            self.long = self._lookup(self.long_tag)
        else:
            sleep = "pg_sleep" if engine == "postgresql" else "SLEEP"
            self.sel = f"SELECT id, v FROM {self.t} ORDER BY id"
            self.ins = f"INSERT INTO {self.t} VALUES (4, 'd')"
            self.bad = f"SELECT * FROM {self.missing}"
            self.upd0 = f"UPDATE {self.t} SET v = 'z' WHERE id = 999"
            self.drop = f"DROP TABLE {self.scratch}"
            self.del_all = f"DELETE FROM {self.t}"
            self.del_one = f"DELETE FROM {self.t} WHERE id = 4"
            self.slow5 = f"SELECT {sleep}(5) AS {self.slow_tag}"
            self.long = f"SELECT {sleep}(30) AS {self.long_tag}"
            self._sleep_head = f"SELECT {sleep}("

    def _lookup(self, coll: str) -> str:
        return (
            f"db.{coll}.aggregate([{{$lookup: {{from: '{coll}', let: {{n: '$n'}}, as: 'x', "
            "pipeline: [{$match: {$expr: {$ne: ['$n', '$$n']}}}, "
            "{$group: {_id: null, c: {$sum: 1}}}]}}, "
            "{$group: {_id: null, c: {$sum: {$size: '$x'}}}}])"
        )

    @property
    def conn_prefix(self) -> str:
        return self.engine

    def cid(self, env: str) -> str:
        return f"{self.engine}-{env}"

    # ---- estado
    def setup(self) -> None:
        if self.mongo:
            self.reseed()
            self.m.db[self.scratch].drop()
            self.m.db[self.scratch].insert_one({"_id": 1})
            self.m.db.command("profile", 2)
            return
        v, t = self.v, self.t
        v.drop(t, self.audit, self.scratch)
        v.exec(f"CREATE TABLE {t} (id INT PRIMARY KEY, v VARCHAR(20))")
        v.exec(f"CREATE TABLE {self.audit} (id INT)")
        v.exec(f"CREATE TABLE {self.scratch} (id INT)")
        if self.engine == "postgresql":
            fn = f"{self.p}note"
            v.exec(
                f"CREATE OR REPLACE FUNCTION {fn}() RETURNS trigger LANGUAGE plpgsql AS $$ "
                f"BEGIN INSERT INTO {self.audit} VALUES (OLD.id); RETURN OLD; END $$"
            )
            v.exec(
                f"CREATE TRIGGER {self.p}trg BEFORE DELETE ON {t} "
                f"FOR EACH ROW EXECUTE FUNCTION {fn}()"
            )
        else:
            client = "mysql" if self.engine == "mysql" else "mariadb"
            self.ctx.compose(
                "exec",
                "-T",
                self.engine,
                client,
                "-uroot",
                f"-p{ROOT_PASSWORD}",
                "tdb_eval",
                "-e",
                f"CREATE TRIGGER {self.p}trg BEFORE DELETE ON {t} "
                f"FOR EACH ROW INSERT INTO {self.audit} VALUES (OLD.id)",
            )
        self.reseed()

    def reseed(self) -> None:
        if self.mongo:
            coll = self.m.db[self.t]
            coll.delete_many({})
            coll.insert_many([{"_id": i, "v": "abc"[i - 1]} for i in (1, 2, 3)])
            return
        self.v.exec(f"DELETE FROM {self.t}")
        self.v.exec(f"INSERT INTO {self.t} VALUES (1, 'a'), (2, 'b'), (3, 'c')")
        self.v.exec(f"DELETE FROM {self.audit}")
        self.v.exec(f"DROP TABLE IF EXISTS {self.scratch}")
        self.v.exec(f"CREATE TABLE {self.scratch} (id INT)")

    def teardown(self) -> None:
        if self.mongo:
            with contextlib.suppress(Exception):
                self.m.db.command("profile", 0)
            return
        with contextlib.suppress(Exception):
            self.v.reopen()
            self.v.drop(self.t, self.audit, self.scratch)
            if self.engine == "postgresql":
                self.v.exec(f"DROP FUNCTION IF EXISTS {self.p}note()")

    def count(self) -> int:
        if self.mongo:
            return self.m.db[self.t].count_documents({})
        return int(self.v.scalar(f"SELECT COUNT(*) FROM {self.t}"))

    def deleted(self) -> int:
        """Borrados vistos por el servidor: auditoría (SQL) o contador `delete` (Mongo)."""
        if self.mongo:
            return self.m.client.admin.command("serverStatus")["opcounters"]["delete"]
        return int(self.v.scalar(f"SELECT COUNT(*) FROM {self.audit}"))

    def running(self, tag: str) -> int:
        """Consultas del servidor en vuelo que llevan la etiqueta (la sonda no se cuenta)."""
        if self.mongo:
            stages = [
                {"$currentOp": {"allUsers": True}},
                {"$match": {"ns": f"{self.m.name}.{tag}", "command.aggregate": tag}},
            ]
            return len(list(self.m.client.admin.aggregate(stages)))
        if self.engine == "postgresql":
            return len(self._sleepers() - self._base)
        return int(
            self.v.scalar(
                "SELECT COUNT(*) FROM information_schema.processlist "
                f"WHERE id <> CONNECTION_ID() AND info LIKE 'SELECT SLEEP(%{tag}%'"
            )
        )

    def _sleepers(self) -> set[int]:
        rows = self.v.rows(
            "SELECT pid FROM pg_stat_activity WHERE wait_event = 'PgSleep' "
            "AND pid <> pg_backend_pid()"
        )
        return {int(r[0]) for r in rows}

    def baseline(self) -> None:
        """PostgreSQL pinta el cursor del cliente, no su texto: se ignoran los sleeps previos."""
        if self.engine == "postgresql":
            self._base = self._sleepers()

    def server_seconds(self, tag: str) -> float | None:
        """Duración medida por el propio servidor (perfilador de Mongo); None en SQL."""
        if not self.mongo:
            return None
        doc = self.m.db["system.profile"].find_one(
            {"ns": f"{self.m.name}.{tag}", "command.aggregate": tag}, sort=[("ts", -1)]
        )
        return None if doc is None else doc["millis"] / 1000

    def sent_deletes(self, sent: list[str]) -> int:
        pat = re.compile(
            rf"^\s*DELETE\s+FROM\s+{self.t}\s*;?\s*$|deleteMany\(\{{\}}\)", re.IGNORECASE
        )
        return sum(1 for s in sent if pat.search(s) and self.t in s)

    def sent_marker(self, sent: list[str], marker: str) -> int:
        return sum(1 for s in sent if marker in s)

    def write_cfg(self, cfg: Path) -> None:
        if self.mongo:
            write_mongo_cfg(cfg, self.ctx.eval_env, self.ctx.mongo_port, self.m.name)
        else:
            write_config(cfg, self.ctx.eval_env, self.ctx.sql.database)
        save_policies(cfg / "policies.toml", {**POLICIES, "develop": STRICT_DEVELOP})

    @contextlib.asynccontextmanager
    async def open(
        self, envs: tuple[str, ...] = ("local",), sub: str = "", *, notifications: bool = False
    ) -> Any:
        log = SentLog()
        tmp = self.ctx.tmp / sub if sub else self.ctx.tmp
        tmp.mkdir(exist_ok=True)
        async with tui(
            self.ctx.cfg,
            self.ctx.eval_env,
            PASSWORD,
            self.ctx.caplog,
            tmp,
            engine=self.engine,
            envs=envs,
            driver_factory=counting_factory(log),
            notifications=notifications,
        ) as t:
            t.sent = log
            yield t


def write_mongo_cfg(directory: Path, eval_env: Any, port: int, database: str) -> None:
    from tdb_config import Config, save

    ssh = {
        "kind": "ssh",
        "ssh": {
            "host": eval_env.host,
            "port": eval_env.bastion_port,
            "user": "tunnel",
            "identity_file": eval_env.key_plain,
        },
    }

    def conn(env: str, host: str, port_: int, tunnel: dict | None) -> Connection:
        cid = f"mongodb-{env}"
        data = {
            "id": cid,
            "name": f"mongodb {env}",
            "folder": env.capitalize(),
            "engine": "mongodb",
            "host": host,
            "port": port_,
            "user": "tdb_test",
            "database": database,
            "environment": env,
            "secret_ref": f"tdb/tui-{cid}",
        }
        if tunnel is not None:
            data["tunnel"] = tunnel
        return Connection.from_dict(data)

    conns = (
        conn("local", eval_env.host, port, None),
        conn("develop", eval_env.host, port, None),
        conn("production", "mongodb", 27017, ssh),
    )
    envs = tuple(Environment(e, COLORS[e], e) for e in ("local", "develop", "production"))
    save(directory / "connections.toml", Config(envs, conns))


@pytest.fixture(scope="module")
def fbdb(mongo_client: Any):
    """Base propia de Mongo con colecciones lentas calibradas (~4,5 s y ~35 s, `$lookup` O(n²))."""
    name = f"fbm_{uuid.uuid4().hex[:4]}"
    db = mongo_client[name]

    def seed(coll: str, n: int) -> None:
        db[coll].drop()
        db[coll].insert_many([{"_id": i, "n": i} for i in range(n)], ordered=False)

    probe = 1200
    seed("fb_cal", probe)
    pipe = [
        {
            "$lookup": {
                "from": "fb_cal",
                "let": {"n": "$n"},
                "as": "x",
                "pipeline": [
                    {"$match": {"$expr": {"$ne": ["$n", "$$n"]}}},
                    {"$group": {"_id": None, "c": {"$sum": 1}}},
                ],
            }
        }
    ]
    t0 = time.perf_counter()
    list(db["fb_cal"].aggregate(pipe))
    took = max(time.perf_counter() - t0, 0.01)
    n_slow = min(max(int(probe * math.sqrt(SLOW_TARGET_S / took)), 1500), 7000)
    seed("fb_slow", n_slow)
    seed("fb_long", n_slow * 3)
    db["fb_cal"].drop()
    db["fb_hl"].insert_many([{"_id": i, "tag": f"h{i}"} for i in range(101, 106)])
    yield SimpleNamespace(name=name, db=db, client=mongo_client, n_slow=n_slow)
    mongo_client.drop_database(name)


def build_backend(engine: str, request: Any, tmp_path: Path, prefix: str = "fb_") -> Backend:
    eval_env = request.getfixturevalue("eval_env")
    sql = request.getfixturevalue("sql")
    caplog = request.getfixturevalue("caplog")
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    ctx = SimpleNamespace(
        cfg=cfg, eval_env=eval_env, sql=sql, tmp=tmp_path, caplog=caplog, mdb=None, mongo_port=0
    )
    if engine == "mongodb":
        ctx.mdb = request.getfixturevalue("fbdb")
        ctx.mongo_port = request.getfixturevalue("mongo_port")
    else:
        ctx.compose = request.getfixturevalue("compose")
        factory = request.getfixturevalue("driver_factory")
        ctx.verifier = lambda eng: Verifier(factory, eng)
    be = Backend(engine, ctx, prefix)
    be.write_cfg(cfg)
    be.setup()
    return be


@pytest.fixture
def be(engine, request, tmp_path):
    backend = build_backend(engine, request, tmp_path)
    yield backend
    backend.teardown()


# ---- lectura de lo renderizado


async def soft(t, cond, timeout: float = 10.0) -> bool:
    """Espera sin lanzar: un fallo queda como métrica en falso y los demás casos siguen."""
    try:
        await t.until(cond, timeout, "condición blanda")
    except AssertionError:
        return False
    return True


def row_y(ed, row: int) -> int:
    return ed.wrapped_document.location_to_offset((row, 0)).y - ed.scroll_offset.y


def line(t, row: int) -> str:
    ed = t.editor
    return ed.render_line(row_y(ed, row)).text


def margin(t, row: int) -> str:
    glyph = margin_glyph(line(t, row), t.editor.gutter_width, before_number=MARK_BEFORE_NUMBER)
    return " " if glyph.isdigit() else glyph


def tail(t, row: int):
    """Tiempo y detalle: la tui los pinta en la última línea visual de la sentencia ajustada."""
    ed = t.editor
    wd = ed.wrapped_document
    last = wd.location_to_offset((row, 0)).y + len(wd.get_offsets(row)) - ed.scroll_offset.y
    return split_tail(ed.render_line(last).text, ed.gutter_width)


def mark_at(t, row: int):
    return t.editor.marks.first_rows().get(row)


def bar(t) -> str:
    return strip_badge(t.app.query_one("#status").render_line(0).text)


def info(t) -> str:
    return t.app.query_one("#res-info").render_line(0).text


def tab_label(t) -> str:
    return str(t.app.editors.query_one(Tabs).query("Tab").first().label)


def regions(t) -> dict:
    out = {n: t.app.query_one(n).region for n in REGION_NAMES}
    out["editor"] = t.editor.region
    out["tabs"] = t.app.editors.query_one(Tabs).region
    return out


def tinted_rows(t) -> set[int]:
    """Filas del documento cuyo cuerpo lleva el fondo de «sentencia a ejecutar» (lo renderizado)."""
    ed = t.editor
    tint, mid, _line = (c.lower() for c in t.app.statement_colors())
    wd = ed.wrapped_document
    top = ed.scroll_offset.y
    gw = ed.gutter_width
    rows = set()
    for y in range(min(wd.height - top, ed.size.height)):
        strip = ed.render_line(y).crop(gw)
        hexes = {
            seg.style.bgcolor.get_truecolor().hex.lower()
            for seg in strip
            if seg.style is not None and seg.style.bgcolor is not None
        }
        if tint in hexes or mid in hexes:
            rows.add(wd.offset_to_location(Offset(0, top + y))[0])
    return rows


def spinner_anywhere(t) -> list[str]:
    """Dónde queda un spinner pintado: barra, línea de resultados, pestañas, margen del editor."""
    found = []
    if any(g in bar(t) for g in SPIN):
        found.append("barra de actividad")
    if any(g in info(t) for g in SPIN):
        found.append("línea de resultados")
    if any(g in tab_label(t) for g in SPIN):
        found.append("pestaña del editor")
    ed = t.editor
    for row in range(ed.document.line_count):
        if margin(t, row) in SPIN:
            found.append(f"margen fila {row}")
    return found


async def quiet(t, seconds: float = 1.2) -> dict[str, bool]:
    """La interfaz quedó en reposo: sin temporizador, sin cuadros nuevos y sin texto cambiante."""
    frame, text, status = t.app.frame, line(t, 0), bar(t)
    await t.sleep(seconds)
    return {
        "timer_stopped": t.app._anim is None,
        "no_new_frames": t.app.frame == frame,
        "editor_line_static": line(t, 0) == text,
        "bar_static": bar(t) == status,
        "no_spinner": not spinner_anywhere(t),
        "no_clock": bar_clock(bar(t)) is None and "Ejecutando" not in info(t),
    }


def card_quiet(card: Card, prefix: str, state: dict[str, bool]) -> None:
    for name, value in state.items():
        card.ok(f"{prefix}_{name}", value)


async def guarded(card: Card, name: str, coro) -> None:
    """Una excepción de escenario es una métrica en falso (no se pierde el resto del test)."""
    try:
        await coro
    except Exception as exc:  # noqa: BLE001
        print(f"[{name}] {type(exc).__name__}: {exc}")
        card.ok(f"{name}_scenario_error", False)


async def run_row(t, row: int, key: str = "f5") -> None:
    t.editor.move_cursor((row, 1))
    await t.pilot.pause()
    await t.press(key)


async def finish_run(t, timeout: float = 60.0) -> bool:
    ok = await soft(t, lambda: t.app.run_state is None, timeout)
    await t.sleep(0.15)
    return ok


async def script_of(t, *stmts: str) -> None:
    await t.set_script(";\n".join(stmts), typed=False)
    await t.focus_editor()


# ---- 1 y 10. spinner, reloj y alturas


async def s1_slow_run(be: Backend, t, card: Card, *, with_regions: bool = True) -> None:
    ed = t.editor
    await off(be.baseline)
    await script_of(t, be.sel, be.slow5, be.sel)
    base = regions(t)
    ed.move_cursor((1, 2))
    await t.pilot.pause()
    samples: list[dict] = []
    first = last = None
    stable = True
    await t.press("f5")
    deadline = time.monotonic() + 60
    i = 0
    focused_tree = focused_editor = False
    while time.monotonic() < deadline:
        now = time.monotonic()
        running = await off(be.running, be.slow_tag)
        if running:
            first = first or now
            last = now
        mark = mark_at(t, 1)
        samples.append(
            {
                "t": now,
                "state": mark.state if mark else None,
                "glyph": margin(t, 1),
                "tail": tail(t, 1),
                "others": (margin(t, 0), margin(t, 2)),
                "bar": bar(t),
                "info": info(t),
            }
        )
        if with_regions and i % 3 == 0:
            stable &= regions(t) == base
        if with_regions and not focused_tree and now - samples[0]["t"] > 1.0:
            t.app.query_one("#tree").focus()
            focused_tree = True
        if with_regions and not focused_editor and now - samples[0]["t"] > 2.0:
            await t.focus_editor(line=1)
            focused_editor = True
        if t.app.run_state is None and mark is not None and mark.terminal:
            break
        i += 1
        await t.sleep(0.1)
    await t.sleep(0.2)
    live = [s for s in samples if s["state"] is MarkState.RUNNING]
    t0 = live[0]["t"] if live else 0.0
    card.num("s1_running_samples", len(live), ">=", 20)
    glyphs = {s["glyph"] for s in live}
    card.ok("s1_spinner_glyphs_valid", bool(glyphs) and glyphs <= SPIN)
    card.num("s1_spinner_distinct_frames", len(glyphs & SPIN), ">=", 6)
    card.ok(
        "s1_spinner_only_on_its_own_line",
        all(g not in SPIN for s in samples for g in s["others"]),
    )
    secs = [s["tail"].seconds for s in live]
    card.ok("s1_line_time_present", all(x is not None for x in secs))
    seq = [x for x in secs if x is not None]
    card.ok("s1_line_time_monotonic", all(b >= a for a, b in zip(seq, seq[1:], strict=False)))
    card.num("s1_line_time_reaches", max(seq, default=0), ">=", 3.5)
    drift = max((abs((x or 0) - (s["t"] - t0)) for x, s in zip(secs, live, strict=True)), default=9)
    card.num("s1_line_time_tracks_wall_clock_s", round(drift, 2), "<=", 1.7)
    bars = [s["bar"] for s in live]
    clocks = [bar_clock(b) for b in bars]
    card.ok("s1_bar_clock_present", all(c is not None for c in clocks))
    cs = [c for c in clocks if c is not None]
    card.ok("s1_bar_clock_monotonic", all(b >= a for a, b in zip(cs, cs[1:], strict=False)))
    card.num("s1_bar_clock_distinct", len(set(cs)), ">=", 3)
    card.num("s1_bar_clock_reaches", max(cs, default=0), ">=", 3)
    card.ok("s1_bar_spinner_valid", all(bar_glyph(b) in SPIN for b in bars))
    card.num("s1_bar_spinner_distinct", len({bar_glyph(b) for b in bars}), ">=", 6)
    # la marca cambia con el evento y la barra en su siguiente cuadro: «preparando…» aún es válido
    settled = [b for b in bars if "preparando…" not in b]
    card.num("s1_bar_still_preparing_samples", len(bars) - len(settled), "<=", 2)
    card.ok(
        "s1_bar_names_the_statement",
        bool(settled) and all(be.slow5[:8] in b for b in settled),
    )
    card.ok("s1_bar_names_the_connection", all(f"{be.engine} local" in b for b in bars))
    late = [s["bar"] for s in live if (bar_clock(s["bar"]) or 0) >= 3]
    card.ok(
        "s1_bar_switches_to_warning_text_after_3s",
        bool(late) and all("esc para cancelar" in b for b in late),
    )
    early = [s["bar"] for s in live if (bar_clock(s["bar"]) or 9) < 3]
    card.ok(
        "s1_bar_says_esc_cancels_before_3s", bool(early) and all("esc cancela" in b for b in early)
    )
    infos = [s["info"] for s in live]
    card.ok(
        "s1_results_line_says_running", sum("Ejecutando" in x for x in infos) >= 0.9 * len(infos)
    )
    if with_regions:
        card.ok("s1_heights_and_positions_stable_with_spinner_and_focus", stable)
        card.ok("s10_focus_exercised", focused_tree and focused_editor)
    # final
    mark = mark_at(t, 1)
    card.ok("s1_final_mark_ok", mark is not None and mark.state is MarkState.OK)
    card.ok("s1_final_glyph_check", margin(t, 1) == OK)
    final = tail(t, 1)
    elapsed = mark.elapsed if mark else None
    card.ok(
        "s1_final_time_matches_mark",
        elapsed is not None and final.time == fmt_elapsed(elapsed),
    )
    server = (
        be.server_seconds(be.slow_tag)
        if be.mongo
        else ((last - first + 0.1) if first and last else None)
    )
    card.ok("s1_server_span_measured", server is not None and server > 2.0)
    if elapsed is not None and server is not None:
        card.num("s1_elapsed_vs_server_s", round(abs(elapsed - server), 2), "<=", 0.9)
    if not be.mongo:
        card.num("s1_elapsed_at_least_sleep", elapsed or 0, ">=", 4.9)
    if with_regions:
        card.ok("s10_regions_stable_after", regions(t) == base)
    card.ok(
        "s1_other_lines_without_marks",
        margin(t, 0) not in {OK, ERR} and margin(t, 2) not in {OK, ERR},
    )
    card_quiet(card, "s1_after", await quiet(t))
    await t.wait_idle()


# ---- 2. error real del servidor


async def s2_server_error(be: Backend, t, card: Card) -> None:
    await script_of(t, be.sel, be.bad)
    since = t.mark()
    await run_row(t, 1)
    card.ok("s2_run_ended", await finish_run(t, 30))
    card.ok(
        "s2_error_notice_arrived",
        await soft(t, lambda: any("Ejecución con errores" in m for m in t.notices(since)), 15),
    )
    mark = mark_at(t, 1)
    card.ok("s2_mark_error", mark is not None and mark.state is MarkState.ERROR)
    card.ok("s2_glyph_is_cross", margin(t, 1) == ERR)
    tl = tail(t, 1)
    print(f"[s2] cola={tl} marca={mark and mark.detail!r}")
    card.ok("s2_rendered_has_server_message", be.err_token in tl.detail)
    card.ok("s2_rendered_has_time", tl.time is not None and tl.seconds is not None)
    card.ok("s2_detail_matches_server_error", bool(mark) and be.err_token in mark.detail)
    card.ok(
        "s2_error_notice_is_error",
        any("Ejecución con errores" in m for m in t.notices(since, "error")),
    )
    card.ok(
        "s2_messages_panel_has_server_error",
        any(be.err_token in ln for ln in t.panel.message_lines),
    )
    card.ok("s2_first_line_untouched", margin(t, 0) not in {OK, ERR, WARN, CANCEL, BLOCK})
    card.ok("s2_timer_stops", await soft(t, lambda: t.app._anim is None, 5))
    card_quiet(card, "s2_after", await quiet(t))


# ---- 3. esc cancela y desaparece del servidor


async def s3_escape(be: Backend, t, card: Card) -> None:
    await off(be.baseline)
    await script_of(t, be.long)
    ed = t.editor
    ed.move_cursor((0, 2))
    since = t.mark()
    await t.press("f5")
    card.ok(
        "s3_started",
        await soft(
            t, lambda: (m := mark_at(t, 0)) is not None and m.state is MarkState.RUNNING, 20
        ),
    )
    seen = 0
    for _ in range(60):
        seen = await off(be.running, be.long_tag)
        if seen:
            break
        await t.sleep(0.2)
    card.ok("s3_server_was_running_before_esc", seen >= 1)
    await t.sleep(1.2)
    card.ok("s3_spinner_before_esc", margin(t, 0) in SPIN)
    t0 = time.monotonic()
    await t.press("escape")
    card.ok("s3_run_ended_after_esc", await finish_run(t, 25))
    card.num("s3_seconds_esc_to_end", round(time.monotonic() - t0, 2), "<", 20)
    mark = mark_at(t, 0)
    card.ok("s3_mark_cancelled", mark is not None and mark.state is MarkState.CANCELLED)
    card.ok("s3_glyph_is_cancelled", margin(t, 0) == CANCEL)
    card.ok("s3_detail_says_cancelled", "cancelada" in tail(t, 0).detail)
    card.ok("s3_cancel_notice_warning", any("cancelada" in m for m in t.notices(since, "warning")))
    gone = False
    for _ in range(50):
        if not await off(be.running, be.long_tag):
            gone = True
            break
        await t.sleep(0.2)
    card.ok("s3_query_gone_from_server", gone)
    card.ok("s3_timer_stops", await soft(t, lambda: t.app._anim is None, 5))
    card_quiet(card, "s3_after", await quiet(t))


# ---- 4. confirmación antes de enviar


async def s4_confirmation(be: Backend, t, card: Card) -> None:
    await off(be.reseed)
    await script_of(t, be.del_all)
    base_deleted = await off(be.deleted)
    ed = t.editor
    ed.move_cursor((0, 1))
    await t.press("f5")
    card.ok("s4_modal_opens", await soft(t, lambda: t.screen_name() == "ConfirmRunModal", 20))
    await t.sleep(0.3)
    card.ok("s4_warn_glyph_while_modal", margin(t, 0) == WARN)
    card.ok("s4_line_says_waiting", tail(t, 0).time == WAIT_TEXT)
    card.ok("s4_bar_says_waiting", WAIT_TEXT in bar(t))
    card.ok("s4_state_waiting", (m := mark_at(t, 0)) is not None and m.state is MarkState.WAITING)
    card.num("s4_rows_intact_at_modal", await off(be.count), "==", 3)
    card.num("s4_nothing_sent_at_modal", be.sent_deletes(t.sent), "==", 0)
    card.num("s4_server_saw_no_delete_at_modal", await off(be.deleted) - base_deleted, "==", 0)
    since = t.mark()
    await t.click("#cancel")
    await t.notice("Ejecución cancelada", since, 15)
    await finish_run(t, 20)
    card.ok("s4_declined_glyph", margin(t, 0) == CANCEL)
    card.ok("s4_declined_detail", "no se confirmó" in tail(t, 0).detail)
    card.num("s4_declined_rows_intact", await off(be.count), "==", 3)
    card.num("s4_declined_nothing_sent", be.sent_deletes(t.sent), "==", 0)
    card.num("s4_declined_server_saw_no_delete", await off(be.deleted) - base_deleted, "==", 0)
    # confirmación exacta: una inexacta no habilita, la exacta borra
    await run_row(t, 0)
    card.ok("s4_modal_opens_again", await soft(t, lambda: t.screen_name() == "ConfirmRunModal", 20))
    needed = str(t.app.screen.query_one("#prompt").render()).split(": ", 1)[-1].strip()
    typed = t.app.screen.query_one("#typed", Input)
    typed.value = needed[:-1] + ("x" if needed[-1:] != "x" else "y")
    await t.pilot.pause()
    card.ok("s4_inexact_text_keeps_button_disabled", t.app.screen.query_one("#confirm").disabled)
    await t.press("enter")
    await t.sleep(0.2)
    card.ok("s4_enter_with_inexact_text_keeps_modal", t.screen_name() == "ConfirmRunModal")
    card.num("s4_inexact_rows_intact", await off(be.count), "==", 3)
    typed.value = needed
    await t.pilot.pause()
    card.ok("s4_exact_text_enables_button", not t.app.screen.query_one("#confirm").disabled)
    since = t.mark()
    await t.click("#confirm")
    await t.notice("Ejecución completada", since, 30)
    await finish_run(t, 20)
    card.ok("s4_confirmed_ok_glyph", margin(t, 0) == OK)
    card.num("s4_confirmed_rows_deleted", await off(be.count), "==", 0)
    card.num("s4_confirmed_one_delete_sent", be.sent_deletes(t.sent), "==", 1)
    card.ok("s4_confirmed_server_saw_delete", await off(be.deleted) - base_deleted >= 1)
    card.ok("s4_confirmed_time_shown", tail(t, 0).time is not None)
    card_quiet(card, "s4_after", await quiet(t))


# ---- 5. producción bloquea: 🛡 sin tráfico


async def s5_blocked(be: Backend, t, card: Card) -> None:
    await off(be.reseed)
    await script_of(t, be.del_all)
    base_deleted = await off(be.deleted)
    base_sent = len(t.sent)
    t.editor.move_cursor((0, 1))
    since = t.mark()
    await t.press("f5")
    card.ok("s5_blocked_modal", await soft(t, lambda: t.screen_name() == "BlockedModal", 20))
    await t.sleep(0.3)
    card.ok("s5_shield_glyph", margin(t, 0) == BLOCK)
    card.ok("s5_state_blocked", (m := mark_at(t, 0)) is not None and m.state is MarkState.BLOCKED)
    card.ok("s5_rule_shown_on_line", bool(tail(t, 0).detail))
    card.ok("s5_no_time_on_blocked_line", tail(t, 0).time is None)
    card.num("s5_rows_intact", await off(be.count), "==", 3)
    card.num("s5_no_delete_sent", be.sent_deletes(t.sent), "==", 0)
    card.num("s5_nothing_at_all_sent_for_the_run", len(t.sent) - base_sent, "==", 0)
    card.num("s5_server_saw_no_delete", await off(be.deleted) - base_deleted, "==", 0)
    await t.click("#close")
    await soft(t, lambda: t.screen_name() == "Screen", 10)
    card.ok(
        "s5_error_notice", any("bloqueada por la política" in m for m in t.notices(since, "error"))
    )
    card.ok("s5_run_finished", await finish_run(t, 10))
    card.ok("s5_shield_survives_modal_close", margin(t, 0) == BLOCK)
    card.num("s5_still_nothing_sent", be.sent_deletes(t.sent), "==", 0)
    card_quiet(card, "s5_after", await quiet(t))


# ---- 6. script con estados mezclados


async def s6_mixed_script(be: Backend, t, card: Card) -> None:
    await off(be.baseline)
    await off(be.reseed)
    stmts = [be.sel, be.ins, be.bad, be.upd0, be.drop, be.del_all, be.long, be.del_one]
    await script_of(t, *stmts)
    expect = [OK, OK, ERR, WARN, BLOCK, CANCEL, CANCEL, OK]
    card.num("s6_statements", len(stmts), "==", 8)
    for row in (0, 1, 2, 3):
        await run_row(t, row)
        await finish_run(t, 30)
    await run_row(t, 4)
    card.ok("s6_drop_blocked_modal", await soft(t, lambda: t.screen_name() == "BlockedModal", 20))
    await t.click("#close")
    await soft(t, lambda: t.screen_name() == "Screen", 10)
    await finish_run(t, 10)
    await run_row(t, 5)
    card.ok(
        "s6_delete_confirm_modal", await soft(t, lambda: t.screen_name() == "ConfirmRunModal", 20)
    )
    await t.click("#cancel")
    await finish_run(t, 20)
    await run_row(t, 6)
    await soft(t, lambda: (m := mark_at(t, 6)) is not None and m.state is MarkState.RUNNING, 20)
    await t.sleep(1.0)
    await t.press("escape")
    card.ok("s6_cancel_run_ended", await finish_run(t, 25))
    await run_row(t, 7)
    await finish_run(t, 20)
    glyphs = [margin(t, r) for r in range(8)]
    for row, want in enumerate(expect):
        card.ok(f"s6_row{row}_glyph", glyphs[row] == want)
    card.ok("s6_all_eight_marks_coexist", glyphs == expect)
    tails = [tail(t, r) for r in range(8)]
    for row in (0, 1, 2, 3, 7):
        card.ok(
            f"s6_row{row}_has_time", tails[row].time is not None and tails[row].seconds is not None
        )
    card.ok("s6_row2_has_server_message", be.err_token in tails[2].detail)
    card.ok("s6_row3_says_zero_rows", "0 filas afectadas" in tails[3].detail)
    card.ok("s6_row4_has_rule_and_no_time", bool(tails[4].detail) and tails[4].time is None)
    card.ok("s6_row5_says_not_confirmed", "no se confirmó" in tails[5].detail)
    card.ok("s6_row6_says_cancelled", "cancelada" in tails[6].detail)
    states = [(m.state if (m := mark_at(t, r)) else None) for r in range(8)]
    want_states = [
        MarkState.OK, MarkState.OK, MarkState.ERROR, MarkState.WARN,
        MarkState.BLOCKED, MarkState.CANCELLED, MarkState.CANCELLED, MarkState.OK,
    ]  # fmt: skip
    card.ok("s6_internal_states_match_render", states == want_states)
    # sobreviven a ejecutar otra
    await run_row(t, 0)
    await finish_run(t, 20)
    card.ok("s6_marks_survive_another_run", [margin(t, r) for r in range(8)] == expect)
    # se borran al editar su sentencia (y solo esa)
    await t.focus_editor()
    ed = t.editor
    ed.move_cursor((3, 3))
    await t.press("x")
    await t.pilot.pause()
    after_edit = [margin(t, r) for r in range(8)]
    want = [*expect[:3], " ", *expect[4:]]
    card.ok("s6_edit_clears_only_its_mark", [g if g else " " for g in after_edit] == want)
    card.ok("s6_edited_line_has_no_time", tail(t, 3).time is None and not tail(t, 3).detail)
    # y se desplazan al insertar una línea arriba
    ed.move_cursor((0, 0))
    await t.press("enter")
    await t.pilot.pause()
    shifted = [margin(t, r) for r in range(9)]
    card.ok(
        "s6_marks_shift_with_inserted_line",
        [g or " " for g in shifted[1:]] == want and shifted[0] in {"", " "},
    )
    card.num("s6_marks_alive", len(ed.marks.marks), "==", 7)
    card.ok("s6_cancelled_query_not_left_running", not await off(be.running, be.long_tag))
    await t.sleep(0.6)
    card_quiet(card, "s6_after", await quiet(t))


# ---- 8. avisos


async def s8_toasts(be: Backend, t, card: Card) -> None:
    if not be.mongo:
        stmts = [
            f"SELECT * FROM {be.missing}_{i}" if i in BURST_ERRORS else f"SELECT {i} AS n"
            for i in range(BURST)
        ]
    else:
        stmts = [
            f"db.{be.t}.aggregate([{{$badstage_{i}: 1}}])" if i in BURST_ERRORS else be.sel
            for i in range(BURST)
        ]
    await script_of(t, *stmts)
    since = t.mark()
    peak = peak_notifications = 0
    error_visible_after_raise = []
    for i in range(BURST):
        before = len(t.notices(since, "error"))
        await run_row(t, i)
        while t.app.run_state is not None:
            peak_notifications = max(peak_notifications, len(t.app._notifications))
            await t.sleep(0.02)
        await t.sleep(0.15)
        peak = max(peak, len(t.app.screen.query(Toast)))
        peak_notifications = max(peak_notifications, len(t.app._notifications))
        if i in BURST_ERRORS:
            shown = [n.message for n in t.app._notifications if n.severity == "error"]
            error_visible_after_raise.append(
                len(t.notices(since, "error")) > before
                and any("Ejecución con errores" in m for m in shown)
            )
    log = t.notices(since)
    done = [m for m in log if m.startswith("Ejecución completada")]
    failed = [m for m in log if m.startswith("Ejecución con errores")]
    card.num("s8_toasts_peak_mounted_settled", peak, "<=", 3)
    card.num("s8_notifications_peak", peak_notifications, "<=", 3)
    card.ok("s8_toasts_were_really_shown", peak >= 1)
    card.num("s8_log_has_every_ok_run", len(done), "==", BURST - len(BURST_ERRORS))
    card.num("s8_log_has_every_error_run", len(failed), "==", len(BURST_ERRORS))
    card.ok("s8_errors_not_merged_in_log", all("×" not in m for m in failed))
    card.ok(
        "s8_error_visible_right_after_each_failure",
        len(error_visible_after_raise) == len(BURST_ERRORS) and all(error_visible_after_raise),
    )
    errors_in_log = t.notices(since, "error")
    card.ok(
        "s8_every_error_in_log_with_server_text",
        sum(be.err_token in m or "Ejecución con errores" in m for m in errors_in_log)
        >= len(BURST_ERRORS),
    )
    visible = [n.message for n in t.app._notifications]
    card.ok(
        "s8_routine_runs_raise_no_toast",
        not any(m.startswith(("Ejecutando", "Ejecución completada")) for m in visible),
    )
    card.ok("s8_marks_one_per_run", len(t.editor.marks.marks) == BURST)
    card_quiet(card, "s8_after", await quiet(t))


# ---- 9. resalte = sentencia que corre


async def s9_highlight(be: Backend, t, card: Card) -> None:
    ed = t.editor
    script = HL_MONGO if be.mongo else HL_SQL
    positions = HL_POSITIONS_MONGO if be.mongo else HL_POSITIONS
    # el resalte nace apagado (solo la línea del cursor): se activa como lo hace la paleta
    if not t.app.statement_highlight:
        t.app.action_toggle_statement_highlight()
    await t.set_script(script, typed=False)
    await t.focus_editor()
    wrong = []
    label_ok = tint_ok = core_ok = literal_ok = ran_ok = 0
    log = []
    for (row, col), allowed in positions:
        ed.move_cursor((row, col))
        gen = ed.target_gen
        await soft(t, lambda g=gen: ed.target_gen > g and ed.target_timer is None, 5)
        last = None
        for _ in range(60):
            now_label = (target_lines(bar(t)), frozenset(tinted_rows(t)))
            if now_label == last and now_label[0] is not None:
                break
            last = now_label
            await t.sleep(0.05)
        label, tinted = target_lines(bar(t)), tinted_rows(t)
        since = t.mark()
        await t.press("f5")
        await finish_run(t, 30)
        await soft(t, lambda s0=since: any("filas cargadas" in m for m in t.notices(s0)), 15)
        cells = t.table_cells()
        header = t.table_columns()
        literal = None
        if cells and header:
            key = "_id" if be.mongo else "hl"
            idx = next((i for i, h in enumerate(header) if h.lower() == key), 0)
            with contextlib.suppress(ValueError):
                literal = int(cells[0][idx])
        mark = next(
            (
                m
                for m in ed.marks.marks
                if m.state is not MarkState.QUEUED
                and literal
                and f"{literal}" in script[m.start : m.end]
            ),
            None,
        )
        ran = (mark.row + 1, mark.row_end + 1) if mark else None
        hl = span_rows(tinted)
        log.append(((row, col), literal, label, hl, ran))
        ran_ok += int(literal in allowed)
        label_ok += int(label is not None and ran is not None and label == ran)
        tint_ok += int(hl is not None and ran is not None and hl == ran)
        if literal in HL_CORE and ran is not None:
            lo, hi = HL_CORE[literal]
            core_ok += int(ran[0] - 1 <= lo and ran[1] - 1 >= hi and ran[0] - 1 >= lo - 1)
        literal_ok += int(literal is not None)
        if literal not in allowed:
            wrong.append(((row, col), literal, sorted(allowed)))
    n = len(positions)
    print("[resalte]", log)
    card.num("s9_positions", n, ">=", 12)
    card.num("s9_ran_the_expected_statement", ran_ok, "==", n)
    card.num("s9_bar_label_equals_ran_lines", label_ok, "==", n)
    card.num("s9_tinted_rows_equal_ran_lines", tint_ok, "==", n)
    card.num("s9_ran_lines_cover_statement_core", core_ok, "==", n)
    card.num("s9_every_run_returned_a_literal", literal_ok, "==", n)
    card.ok("s9_no_wrong_statement", not wrong)
    card_quiet(card, "s9_after", await quiet(t))


# ---- 7. error y conexión perdida


async def s7_lost(be: Backend, t, card: Card, bastion, cid: str) -> None:
    await off(be.baseline)
    await script_of(t, be.long)
    t.editor.move_cursor((0, 2))
    since = t.mark()
    await t.press("f5")
    card.ok(
        "s7_running",
        await soft(
            t, lambda: (m := mark_at(t, 0)) is not None and m.state is MarkState.RUNNING, 20
        ),
    )
    seen = 0
    for _ in range(60):
        seen = await off(be.running, be.long_tag)
        if seen:
            break
        await t.sleep(0.2)
    card.ok("s7_server_running", seen >= 1)
    await t.sleep(1.0)
    print(f"[s7] antes: margen={margin(t, 0)!r} barra={bar(t)!r}")
    card.ok("s7_spinner_before_kill", margin(t, 0) in SPIN and bar_clock(bar(t)) is not None)
    session = t.app.sessions[cid]
    await off(bastion.kill)
    card.ok("s7_session_lost", await soft(t, lambda: session.state.value == "lost", 40))
    card.ok("s7_reconnect_modal", await soft(t, lambda: t.screen_name() == "ChoiceModal", 20))
    card.ok("s7_run_ended", await soft(t, lambda: t.app.run_state is None, 60))
    await t.notice("Conexión perdida", since, 20)
    await t.press("escape")
    await soft(t, lambda: t.screen_name() == "Screen", 10)
    await t.sleep(0.3)
    mark = mark_at(t, 0)
    print(f"[s7] después: margen={margin(t, 0)!r} marca={mark and mark.state} cola={tail(t, 0)}")
    card.ok("s7_mark_not_in_flight", mark is not None and mark.terminal)
    card.ok("s7_mark_is_error_or_cancelled", margin(t, 0) in {ERR, CANCEL})
    card.ok("s7_timer_stops", await soft(t, lambda: t.app._anim is None, 6))
    card_quiet(card, "s7_after", await quiet(t, 1.5))
    card.ok(
        "s7_error_notice_present",
        any("Ejecución con errores" in m for m in t.notices(since, "error")),
    )


# ---- pruebas por motor


def finish(card: Card, name: str, engine: str, record) -> None:
    record.check(f"tui_exec_feedback_{name}_{engine}", card.metrics, card.thresholds)


@pytest.mark.parametrize("engine", ALL_ENGINES)
@pytest.mark.timeout(400)
def test_tui_exec_feedback_run_states(engine, be, record):
    async def go() -> Card:
        card = Card()
        async with be.open(("local",)) as t:
            await t.open_connection(be.cid("local"))
            await guarded(card, "s1", s1_slow_run(be, t, card))
            await guarded(card, "s2", s2_server_error(be, t, card))
            await guarded(card, "s3", s3_escape(be, t, card))
            card.merge_audit(t.audit(allowed_errors=IGNORED))
            await t.quit()
        return card

    finish(run(go()), "run_states", engine, record)


@pytest.mark.parametrize("engine", ALL_ENGINES)
@pytest.mark.timeout(300)
def test_tui_exec_feedback_error_mark(engine, be, record):
    """Caso corto del humo: error real del servidor deja ✗ con su mensaje y sin spinner colgado."""

    async def go() -> Card:
        card = Card()
        async with be.open(("local",)) as t:
            await t.open_connection(be.cid("local"))
            await guarded(card, "s2", s2_server_error(be, t, card))
            card.merge_audit(t.audit(allowed_errors=IGNORED))
            await t.quit()
        return card

    finish(run(go()), "error_mark", engine, record)


@pytest.mark.parametrize("engine", ALL_ENGINES)
@pytest.mark.timeout(400)
def test_tui_exec_feedback_guard_confirm_and_block(engine, be, record):
    async def go() -> Card:
        card = Card()
        async with be.open(("develop",), "dev") as t:
            await t.open_connection(be.cid("develop"))
            await guarded(card, "s4", s4_confirmation(be, t, card))
            card.merge_audit(t.audit(allowed_errors=IGNORED))
            await t.quit()
        async with be.open(("production",), "prod") as t:
            await t.open_connection(be.cid("production"))
            await guarded(card, "s5", s5_blocked(be, t, card))
            card.merge_audit(t.audit(allowed_errors=IGNORED))
            await t.quit()
        return card

    finish(run(go()), "guard", engine, record)


@pytest.mark.parametrize("engine", ALL_ENGINES)
@pytest.mark.timeout(500)
def test_tui_exec_feedback_script_marks_and_highlight(engine, be, record):
    async def go() -> Card:
        card = Card()
        async with be.open(("develop",)) as t:
            await t.open_connection(be.cid("develop"))
            await guarded(card, "s6", s6_mixed_script(be, t, card))
            await guarded(card, "s9", s9_highlight(be, t, card))
            card.merge_audit(t.audit(allowed_errors=IGNORED))
            await t.quit()
        return card

    finish(run(go()), "marks", engine, record)


@pytest.mark.parametrize("engine", ALL_ENGINES)
@pytest.mark.timeout(300)
def test_tui_exec_feedback_toast_cap(engine, be, record):
    async def go() -> Card:
        card = Card()
        async with be.open(("local",), notifications=True) as t:
            await t.open_connection(be.cid("local"))
            await guarded(card, "s8", s8_toasts(be, t, card))
            card.merge_audit(t.audit(allowed_errors=(*IGNORED, "badstage", be.missing)))
            await t.quit()
        return card

    finish(run(go()), "toasts", engine, record)


@pytest.mark.parametrize("engine", ALL_ENGINES)
@pytest.mark.timeout(400)
def test_tui_exec_feedback_lost_connection(engine, be, record, bastion):
    env = "production" if engine == "mongodb" else "local"

    async def go() -> Card:
        card = Card()
        async with be.open((env,)) as t:
            await t.open_connection(be.cid(env))
            await guarded(card, "s7", s7_lost(be, t, card, bastion, be.cid(env)))
            card.merge_audit(t.audit(allowed_errors=(*IGNORED, "Conexión perdida")))
            with contextlib.suppress(Exception):
                await t.quit()
        return card

    try:
        card = run(go())
    finally:
        with contextlib.suppress(Exception):
            bastion.start()
    finish(card, "lost", engine, record)


# ---- meta-eval: sabotaje


SABOTAGE_TIMEOUT = 900


def _sabotage_plan():
    """Nombre -> (qué se parchea, qué escenario debe detectarlo)."""
    real_finished = RunMarks.finished
    real_target = tui_feedback.target_of
    real_activity = tui_feedback.activity_text

    def error_as_ok(self, index, report, *args):
        clean = SimpleNamespace(
            elapsed=report.elapsed,
            error=None,
            statement=report.statement,
            rows_affected=1,
            warnings=(),
        )
        return real_finished(self, index, clean, *args)

    def off_by_one(statements, text):
        out = real_target(statements, text)
        return None if out is None else type(out)(out.start, out.end, out.first, out.last + 1)

    def clockless(items, now, glyph, **kw):
        out = real_activity(items, now, glyph, **kw)
        return type(out)(out.plain.split(" · ")[0], no_wrap=True)

    def keep_marks(self, new_text):
        changed = new_text != self.text
        self.text = new_text
        self.touch()
        return changed

    return {
        "frozen_spinner": ((tui_feedback, "spinner_frame", lambda tick, mode="unicode": "⠋"), "s1"),
        "error_marked_ok": ((RunMarks, "finished", error_as_ok), "s2"),
        "timer_never_stops": ((ExecFeedback, "stop_anim", lambda self: None), "s2"),
        "declined_stays_warning": ((RunMarks, "declined", lambda self: None), "s4"),
        "no_warning_before_modal": (
            (ExecFeedback, "marks_waiting", lambda self, run, plan: setattr(run, "waiting", True)),
            "s4",
        ),
        "toast_cap_removed": ((tui_toasts, "MAX_VISIBLE", 99), "s8"),
        "target_off_by_one": ((tui_feedback, "target_of", off_by_one), "s9"),
        "edit_keeps_marks": ((MarkBoard, "sync", keep_marks), "s6"),
        "activity_hides_clock": ((tui_feedback, "activity_text", clockless), "s1"),
    }


def test_tui_exec_feedback_detects_sabotage(request, tmp_path, monkeypatch, record):
    """Cada sabotaje en la tui debe hacer fallar una métrica real (una excepción no cuenta)."""
    be = build_backend("mysql", request, tmp_path, prefix="fbsb_")
    detected: dict[str, int] = {}
    clean: dict[str, int] = {}
    scenarios = {
        "s1": (
            s1_slow_run,
            "local",
            lambda be, t, card: s1_slow_run(be, t, card, with_regions=False),
        ),
        "s2": (s2_server_error, "local", s2_server_error),
        "s4": (s4_confirmation, "develop", s4_confirmation),
        "s6": (s6_mixed_script, "develop", s6_mixed_script),
        "s8": (s8_toasts, "local", s8_toasts),
        "s9": (s9_highlight, "develop", s9_highlight),
    }

    def failing(kind: str, tag: str) -> list[str]:
        _, env, fn = scenarios[kind]

        async def go() -> Card:
            card = Card()
            async with be.open((env,), f"sab_{tag}", notifications=(kind == "s8")) as t:
                await t.open_connection(be.cid(env))
                await guarded(card, kind, fn(be, t, card))
                with contextlib.suppress(Exception):
                    await t.quit()
            return card

        try:
            card = run(go())
        except AssertionError as exc:
            return [f"aserción: {exc}"]
        return [f for f in card.failures() if "scenario_error" not in f]

    try:
        for name, ((owner, attr, value), kind) in _sabotage_plan().items():
            with monkeypatch.context() as m:
                m.setattr(owner, attr, value)
                got = failing(kind, name)
            print(f"[sabotaje] {name} ({kind}): {len(got)} métricas fallan: {got[:3]}")
            detected[name] = len(got)
    finally:
        be.teardown()
    record.check(
        "tui_exec_feedback_sabotage",
        {**detected, **clean},
        {**{k: (">=", 1) for k in detected}, **{k: ("==", 0) for k in clean}},
    )


_ = (TdbApp,)

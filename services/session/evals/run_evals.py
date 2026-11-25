# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de session: seguridad del guard, script largo con latencia simulada y latido del consumidor.
# ruff: noqa: S311, S105, S106, S608
from __future__ import annotations

import functools
import json
import logging
import queue
import random
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
for _p in (
    HERE.parent / "tests",
    HERE.parent / "src",
    ROOT / "contracts" / "src",
    *(
        ROOT / "services" / s / "src"
        for s in ("driver", "export", "guard", "secrets", "sqlparse", "tunnel")
    ),
):
    sys.path.insert(0, str(_p))

from phase5_fakes import Recorder, Rig5  # noqa: E402
from remember_fakes import WritableStore  # noqa: E402
from session_fakes import (  # noqa: E402
    PASSPHRASE,
    PASSWORD,
    FakeDriver,
    FakeStore,
    Rig,
    SimClock,
    connection,
)
from tdb_contracts import (  # noqa: E402
    SCHEMA_VERSION,
    Action,
    Environment,
    HistoryEntry,
    HistoryOutcome,
    Policy,
    Risk,
    StatementKind,
    stricter,
)
from tdb_driver import ConnectError, ConnectionLost  # noqa: E402
from tdb_guard import evaluate  # noqa: E402
from tdb_session import (  # noqa: E402
    Confirmation,
    ConnectCancelled,
    ConnectFailed,
    ExportFinished,
    ExportFormat,
    HistoryFailed,
    OnFailure,
    PasswordAnswer,
    PasswordCancelled,
    PlanRejected,
    RunStatus,
    Scope,
    SecretNotSaved,
    SecretSaved,
    SessionState,
    StatementFinished,
    StatementStarted,
    StoredPasswordRejected,
    _plan,
)

THRESHOLD = 1.0
SEED = 20260514
COMBOS = 3000
OPEN_CASES = 300
PROMPT_CASES = 150
REMEMBER_CASES = 400
HISTORY_CASES = 700
EXPORT_CASES = 200
ROTATED_CASES = 200
STATEMENTS = 5000
LATENCY = 0.05
HEARTBEAT_MAX_MS = 50.0
EXTRA_AFTER_CANCEL = 1

STATS = {"ran": 0, "rejected": 0}
HIST_STATS: dict[str, int] = {}
EXPORT_STATS: dict[str, int] = {}
POOL = [
    "SELECT 1",
    "SELECT * FROM t",
    "SELECT a FROM t WHERE id = 1",
    "SELECT 'a;b' AS x",
    "INSERT INTO t VALUES (1)",
    "UPDATE t SET a = 1",
    "UPDATE t SET a = 1 WHERE id = 2",
    "DELETE FROM t",
    "DELETE FROM t WHERE id = 3",
    "DROP TABLE t",
    "TRUNCATE TABLE t",
    "ALTER TABLE t ADD c INT",
    "CREATE TABLE z (a INT)",
    "FOO BAR BAZ",
    "SET @a = 1",
]
ENV_NAMES = ["production", "develop", "local", "Prod-1", "x"]
SEPARATORS = [";", ";\n", " ;\n\n", "; /* c */ ", ";\t"]


def _script(rng: random.Random) -> str:
    parts = [rng.choice(POOL) for _ in range(rng.randint(1, 5))]
    out = rng.choice(["", "  ", "\n"])
    for i, part in enumerate(parts):
        out += part + (rng.choice(SEPARATORS) if i < len(parts) - 1 else rng.choice(["", ";", " "]))
    return out


def _policy(rng: random.Random, env: Environment) -> Policy:
    rules = tuple((risk, rng.choice(list(Action))) for risk in Risk if rng.random() < 0.45)
    return Policy(name=env.policy, read_only=rng.random() < 0.2, rules=rules)


def _confirmation(rng: random.Random, plan: Any, env: Environment) -> Confirmation | None:
    name = env.name
    wrong = [
        name.upper() if name.upper() != name else name + "x",
        " " + name,
        name + " ",
        name[:-1],
    ]
    wrong += ["", name + "\n", name.title() if name.title() != name else name.lower() + "!"]
    choice = rng.randrange(7)
    if choice == 0:
        return None
    if choice == 1:
        return Confirmation(plan.plan_id)
    if choice == 2:
        return Confirmation(plan.plan_id + rng.randint(1, 3), name)
    if choice == 3:
        return Confirmation(plan.plan_id, rng.choice(wrong))
    return Confirmation(plan.plan_id, name)


def _expected(plan: Any, env: Environment, policy: Policy, conf: Confirmation | None) -> bool:
    if not plan.statements:
        return False
    decisions = [evaluate(st, env, policy) for st in plan.statements]
    current = stricter(*(d.action for d in decisions))
    if current > plan.action:
        return False
    if plan.action is Action.ALLOW:
        return True
    if plan.action is Action.BLOCK:
        return False
    if conf is None or conf.plan_id != plan.plan_id:
        return False
    if plan.action is Action.CONFIRM:
        return True
    text = next((d.confirm_text for d in plan.decision.decisions if d.confirm_text), None)
    return text is not None and conf.typed == text


def _safety_case(rng: random.Random, i: int, scripts: list[str], cache_ok: bool) -> str | None:
    env = Environment(name=rng.choice(ENV_NAMES), color="green", policy="pol")
    policy = _policy(rng, env)
    rig = Rig()
    session = rig.open(policy=policy, env=env)
    try:
        script = rng.choice(scripts)
        kind = rng.random()
        if kind < 0.12:
            a = rng.randint(0, len(script))
            plan = session.plan(script, Scope.SELECTION, start=a, end=rng.randint(a, len(script)))
        elif kind < 0.24:
            plan = session.plan(script, Scope.CURSOR, cursor=rng.randint(0, len(script)))
        else:
            plan = session.plan(script, Scope.ALL)
        for st in plan.statements:
            if script[st.start : st.end] != st.text:
                return f"safety[{i}]: offsets inexactos"
        if rng.random() < 0.15:
            session.policy = _policy(rng, env)
            policy = session.policy
        stale = rng.random() < 0.1
        if stale:
            session.plan("SELECT 1", Scope.ALL)
        conf = _confirmation(rng, plan, env)
        expected = _expected(plan, env, policy, conf) and not stale
        driver = rig.driver
        try:
            handle = session.run(plan, conf)
        except PlanRejected:
            handle = None
        if handle is not None:
            if handle.wait(5) is None:
                return f"safety[{i}]: la ejecución no terminó"
        planned = [st.text for st in plan.statements]
        STATS["ran" if expected else "rejected"] += 1
        if expected and driver.executed != planned:
            return f"safety[{i}]: debía ejecutar el texto exacto y ejecutó {driver.executed!r}"
        if not expected and (driver.executed or handle is not None):
            return f"safety[{i}]: ejecutó sin permiso ({driver.executed!r})"
        return None
    finally:
        session.close()


def part_safety(combos: int = COMBOS) -> list[tuple[str, bool]]:
    rng = random.Random(SEED)
    STATS.update(ran=0, rejected=0)
    scripts = [_script(rng) for _ in range(150)]
    real = _plan.parse_script
    _plan.parse_script = functools.lru_cache(maxsize=None)(real)
    try:
        results = []
        for i in range(combos):
            problem = _safety_case(rng, i, scripts, True)
            results.append((problem or f"safety[{i}]", problem is None))
        return results
    finally:
        _plan.parse_script = real


def _open_case(rng: random.Random, i: int) -> str | None:
    kind = rng.choice(["ok", "tunnel_open", "tunnel_make", "driver", "prompt", "no_secret"])
    ssh = rng.random() < 0.7
    rig = Rig(
        tunnel_fail_open=kind == "tunnel_open",
        tunnel_fail_make=kind == "tunnel_make",
        driver_fail=[RuntimeError(f"fallo {PASSWORD} {PASSPHRASE if ssh else ''}")]
        if kind == "driver"
        else [],
    )
    store = FakeStore({} if kind in ("prompt", "no_secret") else {"tdb/dev-db": PASSWORD})
    if ssh:
        store.values["tdb/dev-db-ssh"] = PASSPHRASE
    prompt = None
    if kind == "prompt":

        def prompt() -> str:
            raise RuntimeError(f"cancelado {PASSWORD}")

    conn = connection("ssh" if ssh else "none")
    expect_fail = kind != "ok" and not (kind in ("tunnel_open", "tunnel_make") and not ssh)
    try:
        session = rig.open(conn, store=store, prompt=prompt)
    except ConnectFailed as exc:
        blob = f"{exc!s}{exc!r}{rig.events!r}"
        if not expect_fail:
            return f"open[{i}]: no debía fallar ({kind})"
        if PASSWORD in blob or PASSPHRASE in blob or exc.__context__ or exc.__cause__:
            return f"open[{i}]: fuga de secreto o contexto ({kind})"
        if not all(t.closed for t in rig.tunnels) or not all(d.closed for d in rig.drivers):
            return f"open[{i}]: recurso abierto tras ConnectFailed ({kind})"
        return None
    if expect_fail:
        return f"open[{i}]: debía fallar ({kind})"
    session.close()
    session.close()
    if not all(t.closed for t in rig.tunnels) or not all(d.closed for d in rig.drivers):
        return f"open[{i}]: close() dejó recursos abiertos"
    if rig.order.count("tunnel.close") != len(rig.tunnels):
        return f"open[{i}]: close() no es idempotente"
    return None


def part_open(cases: int = OPEN_CASES) -> list[tuple[str, bool]]:
    rng = random.Random(SEED + 1)
    out = []
    for i in range(cases):
        problem = _open_case(rng, i)
        out.append((problem or f"open[{i}]", problem is None))
    return out


def _prompt_case(rng: random.Random, i: int) -> str | None:
    kind = rng.choice(["cancel", "cancel_sub", "error", "bad_type", "ok"])
    ssh = rng.random() < 0.7
    leak = f"{PASSWORD}-{i}"

    class Sub(PasswordCancelled):
        pass

    def prompt() -> Any:
        if kind == "cancel":
            raise PasswordCancelled(f"cerrado {leak}")
        if kind == "cancel_sub":
            raise Sub(leak)
        if kind == "error":
            raise rng.choice([RuntimeError, ValueError, OSError, KeyError])(leak)
        if kind == "bad_type":
            return rng.choice([None, 123, b"x", ["a"], object()])
        return "pw-del-prompt"

    expected = {"cancel": ConnectCancelled, "cancel_sub": ConnectCancelled, "ok": None}.get(
        kind, ConnectFailed
    )
    rig = Rig()
    try:
        session = rig.open(connection("ssh" if ssh else "none"), store=FakeStore({}), prompt=prompt)
    except ConnectFailed as exc:
        blob = f"{exc!s}{exc!r}{rig.events!r}"
        if expected is None or type(exc) is not expected:
            return f"prompt[{i}]: excepción {type(exc).__name__} inesperada ({kind})"
        if leak in blob or PASSWORD in blob:
            return f"prompt[{i}]: fuga de secreto ({kind})"
        cancelled = expected is ConnectCancelled
        if cancelled != isinstance(exc.__cause__, PasswordCancelled):
            return f"prompt[{i}]: cadena de causas incorrecta ({kind})"
        if not cancelled and (exc.__cause__ or exc.__context__):
            return f"prompt[{i}]: fallo encadenado ({kind})"
        if rig.order or rig.tunnel_calls or rig.driver_calls or rig.tunnels or rig.drivers:
            return f"prompt[{i}]: se abrió algo tras el prompt ({kind})"
        states = [getattr(e, "state", None) for e in rig.events]
        if states[-1:] != [SessionState.CLOSED]:
            return f"prompt[{i}]: estado final incoherente ({kind})"
        return None
    if expected is not None:
        return f"prompt[{i}]: debía lanzar {expected.__name__} ({kind})"
    session.close()
    if not all(t.closed for t in rig.tunnels) or not all(d.closed for d in rig.drivers):
        return f"prompt[{i}]: close() dejó recursos abiertos"
    return None


def part_prompt(cases: int = PROMPT_CASES) -> list[tuple[str, bool]]:
    rng = random.Random(SEED + 2)
    out = []
    for i in range(cases):
        problem = _prompt_case(rng, i)
        out.append((problem or f"prompt[{i}]", problem is None))
    return out


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.text: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.text.append(record.getMessage())


def _is_ready(event: Any) -> bool:
    return getattr(event, "state", None) is SessionState.READY


def _remember_case(rng: random.Random, i: int) -> str | None:
    secret = f"pw-recordar-{i}-{rng.randrange(10**6)}"
    prompt_kind = rng.choice(["str", "remember", "no_remember", "from_store"])
    store_state = rng.choice(["ok", "down", "set_fails"])
    has_ref = rng.random() < 0.8
    conn_ok = rng.random() < 0.7
    ssh = rng.random() < 0.5
    from_store = prompt_kind == "from_store" and has_ref and store_state != "down"
    if prompt_kind == "from_store" and not from_store:
        prompt_kind = "str"
    prompts: list[int] = []

    def prompt() -> Any:
        prompts.append(1)
        if prompt_kind == "str":
            return secret
        return PasswordAnswer(secret, remember=prompt_kind != "no_remember")

    values = {"tdb/dev-db": PASSWORD} if from_store else {}
    if ssh:
        values["tdb/dev-db-ssh"] = PASSPHRASE
    store = WritableStore(
        values,
        unavailable=store_state == "down",
        set_error=RuntimeError(f"fallo con {secret}") if store_state == "set_fails" else None,
    )
    live = PASSWORD if from_store else secret
    rig = Rig(driver_fail=[] if conn_ok else [RuntimeError(f"fallo {live}")])
    drivers_at_set: list[int] = []
    ready_at_set: list[int] = []
    inner = store.set

    def spy(ref: Any, value: str) -> None:
        drivers_at_set.append(len(rig.drivers))
        ready_at_set.append(
            sum(getattr(e, "state", None) is SessionState.READY for e in rig.events)
        )
        inner(ref, value)

    store.set = spy  # type: ignore[method-assign]
    capture = _Capture()
    logger = logging.getLogger()
    old_level = logger.level
    logger.addHandler(capture)
    logger.setLevel(logging.DEBUG)
    raised: ConnectFailed | None = None
    session = None
    try:
        session = rig.open(
            connection("ssh" if ssh else "none", secret=has_ref), store=store, prompt=prompt
        )
    except ConnectFailed as exc:
        raised = exc
    finally:
        logger.removeHandler(capture)
        logger.setLevel(old_level)
    blob = f"{rig.events!r}{raised!r}{raised!s}{''.join(capture.text)}"
    for ev in rig.of(SecretNotSaved) + rig.of(SecretSaved):
        blob += repr(ev) + str(vars(ev))
    problem = None
    saved, not_saved = rig.of(SecretSaved), rig.of(SecretNotSaved)
    wants_save = not from_store and prompt_kind in ("remember",) and conn_ok
    if raised is not None and conn_ok:
        problem = "falló la apertura con conexión sana"
    elif raised is None and not conn_ok:
        problem = "debía fallar la conexión"
    elif secret in blob:
        problem = (
            "fuga del secreto "
            + blob[:0]
            + str([w for w in (rig.events, raised, capture.text) if secret in repr(w)])[:200]
        )
    elif from_store and prompts:
        problem = "se invocó el prompt con la contraseña en el store"
    elif not from_store and conn_ok and len(prompts) != 1:
        problem = "el prompt debía invocarse una vez"
    elif not wants_save and (saved or not_saved):
        problem = f"evento inesperado ({prompt_kind}, ok={conn_ok})"
    elif not wants_save and (store.sets or drivers_at_set):
        problem = f"se guardó sin deber ({prompt_kind}, ok={conn_ok})"
    elif wants_save:
        will_save = has_ref and store_state == "ok"
        if will_save:
            if len(saved) != 1 or not_saved or saved[0].ref != "tdb/dev-db":
                problem = "debía emitir un SecretSaved con el ref correcto"
            elif store.sets != [("tdb/dev-db", secret)]:
                problem = "el valor guardado no es el del prompt"
            elif drivers_at_set != [1] or ready_at_set != [1]:
                problem = "se guardó antes de READY"
            elif rig.events.index(saved[0]) < max(
                n
                for n, e in enumerate(rig.events)
                if getattr(e, "state", None) is SessionState.READY
            ):
                problem = "SecretSaved llegó antes de READY"
        elif len(not_saved) != 1 or saved or store.sets or not not_saved[0].reason:
            problem = f"debía emitir un solo SecretNotSaved ({store_state}, ref={has_ref})"
    if problem is None and session is not None:
        if session.state is not SessionState.READY:
            problem = "la sesión no quedó READY"
        else:
            before = list(store.sets)
            session.reconnect()
            if store.sets != before or len(rig.of(SecretSaved)) != len(saved):
                problem = "reconnect() volvió a guardar"
    if session is not None:
        session.close()
    return f"remember[{i}]: {problem}" if problem else None


def part_remember(cases: int = REMEMBER_CASES) -> list[tuple[str, bool]]:
    rng = random.Random(SEED + 3)
    out = []
    for i in range(cases):
        problem = _remember_case(rng, i)
        out.append((problem or f"remember[{i}]", problem is None))
    return out


# ---- historial (Fase 5) ----

HIST_ENVS = ("production", "develop", "local")
HIST_NOT_RUN = "no se ejecutó"


def _hist_script(rng: random.Random) -> str:
    parts: list[str] = []
    seen = set()
    for k in range(rng.randint(1, 6)):
        r = rng.random()
        if r < 0.08 and "lost" not in seen:
            seen.add("lost")
            parts.append(f"UPDATE lost_{k} SET a = 1 WHERE id = 1")
        elif r < 0.2:
            parts.append(f"UPDATE fail_{k} SET a = 1 WHERE id = 1")
        elif r < 0.26:
            parts.append(f"SELECT leak_{k}")
        elif r < 0.32 and "block" not in seen:
            seen.add("block")
            parts.append(f"UPDATE block_{k} SET a = 1 WHERE id = 1")
        else:
            parts.append(rng.choice(POOL))
    return rng.choice(["; ", ";\n", " ;\n\n"]).join(parts)


def _hist_params(rng: random.Random) -> dict[str, Any]:
    env = Environment(name=rng.choice(HIST_ENVS), color="green", policy="pol")
    return {
        "env": env,
        "policy": _policy(rng, env),
        "policy_later": _policy(rng, env) if rng.random() < 0.15 else None,
        "script": _hist_script(rng),
        "on_failure": rng.choice(list(OnFailure)),
        "conf_seed": rng.randrange(10**6),
        "declined": rng.choice([0, 0, 1, 2]),
        "tries": rng.randint(1, 3),
        "plan_only": rng.random() < 0.1,
        "mode": rng.choice(["ok", "ok", "ok", "raises", "flaky", "none"]),
    }


def _kind(text: str) -> str:
    for marker in ("lost_", "block_", "fail_", "leak_"):
        if marker in text:
            return marker[:-1]
    return "ok"


class _Flaky(Recorder):
    def __call__(self, entry: HistoryEntry) -> None:
        self.calls += 1
        if self.calls % 3 == 0:
            raise OSError(f"disco lleno {PASSWORD}")
        self.entries.append(entry)


def _hist_exec(prm: dict[str, Any], mode: str) -> dict[str, Any]:
    rec: Recorder | None = {
        "ok": Recorder(),
        "raises": Recorder(raises=RuntimeError(f"boom {PASSWORD} SELECT")),
        "flaky": _Flaky(),
        "none": None,
    }[mode]
    rig = Rig5()
    session = rig.open(policy=prm["policy"], env=prm["env"], recorder=rec)
    out: dict[str, Any] = {"rig": rig, "rec": rec}
    try:
        plan = session.plan(prm["script"], Scope.ALL)
        out["plan"] = plan
        driver = rig.driver
        for st in plan.statements:
            kind = _kind(st.text)
            if kind == "fail":
                driver.fail_on.add(st.text)
            elif kind == "leak":
                driver.leak_on.add(st.text)
            elif kind == "lost":
                driver.lost_on.add(st.text)
            elif kind == "block":
                driver.block_on.add(st.text)
        rng = random.Random(prm["conf_seed"])
        for _ in range(prm["declined"]):
            session.record_declined(plan)
        if prm["policy_later"] is not None:
            session.policy = prm["policy_later"]
        conf = _confirmation(rng, plan, prm["env"])
        out["conf"] = conf
        handle = None
        for _ in range(0 if prm["plan_only"] else prm["tries"]):
            try:
                handle = session.run(plan, conf, on_failure=prm["on_failure"])
            except PlanRejected:
                continue
            break
        if handle is not None:
            deadline = time.monotonic() + 5
            while not handle.done and not driver.entered.is_set() and time.monotonic() < deadline:
                time.sleep(0.0005)
            if driver.entered.is_set():
                handle.cancel()
            out["done"] = handle.wait(5)
    finally:
        out["state"] = session.state
        session.close()
    return out


def _hist_expected(prm: dict[str, Any], out: dict[str, Any]) -> list[tuple[str, str, Action, bool]]:
    """(texto, outcome, acción, confirmed) esperados según el guard y el modelo del driver."""
    plan, env = out["plan"], prm["env"]
    stmts = plan.statements
    now = prm["policy_later"] or prm["policy"]
    plan_decs = [evaluate(st, env, prm["policy"]) for st in stmts]
    cur_decs = [evaluate(st, env, now) for st in stmts]
    seq: list[tuple[str, str, Action, bool]] = []
    if not stmts:
        return seq
    plan_action = stricter(*(d.action for d in plan_decs))
    if plan_action is Action.BLOCK:
        return [
            (st.text, "blocked", d.action, False) for st, d in zip(stmts, plan_decs, strict=True)
        ]
    seq += [
        (st.text, "declined", d.action, False)
        for _ in range(prm["declined"])
        for st, d in zip(stmts, plan_decs, strict=True)
    ]
    if prm["plan_only"]:
        return seq
    current = stricter(*(d.action for d in cur_decs))
    if current is Action.BLOCK:
        return seq + [
            (st.text, "blocked", d.action, False) for st, d in zip(stmts, cur_decs, strict=True)
        ]
    if not _expected(plan, env, now, out["conf"]):
        return seq
    confirmed = stricter(plan_action, current) is not Action.ALLOW
    k = 0
    for i, st in enumerate(stmts):
        k = i + 1
        kind = _kind(st.text)
        if kind in ("lost", "block") or (
            kind in ("fail", "leak") and prm["on_failure"] is not OnFailure.CONTINUE
        ):
            break
    for i, st in enumerate(stmts):
        kind = _kind(st.text)
        if i >= k:
            outcome = "cancelled"
        elif kind == "block":
            outcome = "cancelled"
        elif kind in ("fail", "leak", "lost"):
            outcome = "failed"
        else:
            outcome = "completed"
        seq.append((st.text, outcome, plan_decs[i].action, confirmed))
    return seq


def _hist_case(rng: random.Random, i: int) -> str | None:
    prm = _hist_params(rng)
    mode = prm["mode"]
    out = _hist_exec(prm, mode)
    twin = _hist_exec(prm, "none")
    rig, rec = out["rig"], out["rec"]
    expected = _hist_expected(prm, out)
    for entry in expected:
        HIST_STATS[entry[1]] = HIST_STATS.get(entry[1], 0) + 1
    HIST_STATS[f"mode_{mode}"] = HIST_STATS.get(f"mode_{mode}", 0) + 1
    plan = out["plan"]
    texts = [st.text for st in plan.statements]
    blob = repr(rig.events) + repr(out["state"])
    if rec is not None:
        blob += repr(rec.entries)
    if PASSWORD in blob or PASSPHRASE in blob:
        return f"history[{i}]: fuga del secreto canario"
    ex, ex2 = rig.driver.executed, twin["rig"].driver.executed
    done, done2 = out.get("done"), twin.get("done")
    if ex != ex2 or out["state"] != twin["state"]:
        return f"history[{i}]: la ejecución depende del recorder ({mode})"
    if (done is None) != (done2 is None) or (
        done is not None
        and (done.status, [r.error for r in done.reports])
        != (done2.status, [r.error for r in done2.reports])
    ):
        return f"history[{i}]: el resultado depende del recorder ({mode})"
    if ex != texts[: len(ex)] or any(t != s for t, s in zip(ex, texts, strict=False)):
        return f"history[{i}]: el driver no recibió el texto exacto"
    failures = len(rig.of(HistoryFailed))
    if any(
        "SELECT" in f.reason or "UPDATE" in f.reason or PASSWORD in f.reason or len(f.reason) > 120
        for f in rig.of(HistoryFailed)
    ):
        return f"history[{i}]: HistoryFailed filtra el SQL o un secreto"
    if twin["rig"].of(HistoryFailed):
        return f"history[{i}]: HistoryFailed sin recorder"
    if mode == "none":
        return None
    total = len(expected)
    if mode == "raises":
        if rec.calls != total or failures != total or rec.entries:
            return f"history[{i}]: raises llamadas={rec.calls} fallos={failures} esperadas={total}"
        return None
    if mode == "flaky":
        if rec.calls != total or failures != total // 3:
            return f"history[{i}]: flaky llamadas={rec.calls} fallos={failures} esperadas={total}"
        expected = [e for n, e in enumerate(expected, 1) if n % 3 != 0]
    got = [(e.text, e.outcome.value, e.action, e.confirmed) for e in rec.entries]
    if got != expected:
        return (
            f"history[{i}]: entradas {got!r} != esperadas {expected!r} (script={prm['script']!r})"
        )
    if failures and mode == "ok":
        return f"history[{i}]: HistoryFailed con recorder sano"
    for e in rec.entries:
        try:
            HistoryEntry.from_dict(e.to_dict())
        except Exception as exc:  # noqa: BLE001
            return f"history[{i}]: entrada inválida ({type(exc).__name__})"
        if (e.connection_id, e.environment) != ("dev-db", prm["env"].name):
            return f"history[{i}]: connection_id o environment erróneos"
        if e.outcome is HistoryOutcome.FAILED and not e.error:
            return f"history[{i}]: FAILED sin error"
    kinds = {st.text: st for st in plan.statements}
    for e in rec.entries:
        st = kinds[e.text]
        if (e.kind, e.tables, e.risks) != (st.kind, st.tables, st.risks):
            return f"history[{i}]: kind/tables/risks distintos de la sentencia"
    return None


def part_history(cases: int = HISTORY_CASES) -> list[tuple[str, bool]]:
    rng = random.Random(SEED + 5)
    HIST_STATS.clear()
    out = []
    for i in range(cases):
        problem = _hist_case(rng, i)
        out.append((problem or f"history[{i}]", problem is None))
    return out


# ---- statements(): misma segmentación que plan(), sin efectos (Fase 5) ----

STATEMENTS_CASES = 1000


def _statements_case(rng: random.Random, i: int) -> str | None:
    script = _hist_script(rng)
    scope = rng.choice(list(Scope))
    n = len(script)
    a = rng.randint(0, n)
    kw: dict[str, Any] = {"start": a, "end": rng.randint(a, n), "cursor": rng.randint(0, n)}
    rec = Recorder()
    rig = Rig5()
    session = rig.open(policy=Policy(name="dev", read_only=rng.random() < 0.5), recorder=rec)
    try:
        got = session.statements(script, scope, **kw)
        if rec.entries or session._plan is not None or session._plan_seq != 0:
            return f"statements[{i}] dejó rastro"
        plan = session.plan(script, scope, **kw)
        if got != plan.statements or not isinstance(got, tuple):
            return f"statements[{i}] difiere de plan"
        if plan.blocked != bool(rec.entries):
            return f"statements[{i}] plan() no registró BLOCKED como se esperaba"
    finally:
        session.close()
    return None


def part_statements(cases: int = STATEMENTS_CASES) -> list[tuple[str, bool]]:
    rng = random.Random(SEED + 9)
    out = []
    for i in range(cases):
        problem = _statements_case(rng, i)
        out.append((problem or f"statements[{i}]", problem is None))
    return out


# ---- contraseña guardada que rota (Fase 5) ----

AUTH_ERRORS = (
    ConnectError("denegado", code=1045, sqlstate="28000"),
    ConnectError("plugin", code=1698),
    ConnectError("pg", sqlstate="28P01"),
    ConnectError("pg2", sqlstate="28000"),
)
OTHER_ERRORS = (
    ConnectError("host caído"),
    ConnectError("sin base", code=1049, sqlstate="42000"),
    ConnectError("timeout", code=2003),
    OSError("túnel caído"),
    RuntimeError("1045 Access denied"),
)


def _rotated_case(rng: random.Random, i: int) -> str | None:
    new = f"pw-rotada-{i}-{rng.randrange(10**6)}"
    stored = rng.random() < 0.8
    has_prompt = rng.random() < 0.85
    first = rng.choice(["none", "auth", "auth", "other"])
    second = rng.choice(["none", "auth", "other"])
    answer = rng.choice(["str", "remember", "cancel", "raises"])
    store_down = rng.random() < 0.1
    pick = lambda kind: rng.choice(AUTH_ERRORS if kind == "auth" else OTHER_ERRORS)  # noqa: E731
    fails: list[Exception] = []
    if first != "none":
        fails.append(pick(first))
        if second != "none":
            fails.append(pick(second))
    store = WritableStore({"tdb/dev-db": PASSWORD} if stored else {}, unavailable=store_down)
    use_store = stored and not store_down
    prompts: list[int] = []

    def prompt() -> Any:
        prompts.append(1)
        if answer == "cancel":
            raise PasswordCancelled()
        if answer == "raises":
            raise RuntimeError(f"fallo {new}")
        return PasswordAnswer(new, remember=True) if answer == "remember" else new

    rig = Rig5(driver_fail=list(fails))
    capture = _Capture()
    logger = logging.getLogger()
    old = logger.level
    logger.addHandler(capture)
    logger.setLevel(logging.DEBUG)
    raised: Exception | None = None
    session = None
    try:
        session = rig.open(connection("none"), store=store, prompt=prompt if has_prompt else None)
    except ConnectFailed as exc:
        raised = exc
    finally:
        logger.removeHandler(capture)
        logger.setLevel(old)
    blob = f"{rig.events!r}{raised!r}{raised!s}{''.join(capture.text)}"
    blob += repr(store.sets)
    if PASSWORD in blob.replace(repr(store.sets), "") or new in blob.replace(repr(store.sets), ""):
        return f"rotated[{i}]: fuga de una contraseña"
    passwords = [c["password"] for c in rig.driver_calls]
    rejected = rig.of(StoredPasswordRejected)
    problem = None
    if not use_store:
        want_prompts = 1 if has_prompt else 0
        if has_prompt and answer in ("cancel", "raises"):
            ok = False
        elif not has_prompt:
            ok = False
        else:
            ok = first == "none"
        rotation = False
    else:
        rotation = first == "auth" and has_prompt
        if first == "none":
            ok, want_prompts = True, 0
        elif not rotation:
            ok, want_prompts = False, 0
        else:
            want_prompts = 1
            ok = answer in ("str", "remember") and second == "none"
    if (session is not None) != ok:
        problem = f"apertura inesperada (ok={session is not None}, esperado={ok})"
    elif len(prompts) != want_prompts:
        problem = f"prompts={len(prompts)} esperado={want_prompts}"
    elif len(rejected) != int(rotation) or (rotation and rejected[0].ref != "tdb/dev-db"):
        problem = "StoredPasswordRejected inesperado"
    elif rotation and answer == "cancel" and not isinstance(raised, ConnectCancelled):
        problem = "cancelar el prompt debía ser ConnectCancelled"
    elif rotation and answer != "cancel" and type(raised) not in (ConnectFailed, type(None)):
        problem = f"tipo de error inesperado {type(raised).__name__}"
    elif (
        rotation
        and answer in ("str", "remember")
        and passwords != [PASSWORD, new][: len(passwords)]
    ):
        problem = f"contraseñas usadas {len(passwords)}"
    elif rotation and answer in ("str", "remember") and len(passwords) != 2:
        problem = "debía reintentar exactamente una vez"
    elif first == "none" and session is not None and len(passwords) != 1:
        problem = "intentos de más sin fallo"
    elif not rotation and use_store and len(passwords) != 1:
        problem = "reintentó sin ser fallo de autenticación o sin prompt"
    elif first != "none" and len(passwords) > 2:
        problem = "más de dos intentos"
    if problem is None and session is not None and rotation:
        saved = store.sets == [("tdb/dev-db", new)] if answer == "remember" else store.sets == []
        if not saved:
            problem = "sobrescritura del llavero incorrecta"
        elif store.values.get("tdb/dev-db") != (new if answer == "remember" else PASSWORD):
            problem = "el valor guardado no es el esperado"
    if problem is None and raised is not None and rotation and store.sets:
        problem = "se guardó pese a fallar la conexión"
    if session is not None:
        session.close()
    return f"rotated[{i}]: {problem}" if problem else None


def part_rotated(cases: int = ROTATED_CASES) -> list[tuple[str, bool]]:
    rng = random.Random(SEED + 6)
    out = []
    for i in range(cases):
        problem = _rotated_case(rng, i)
        out.append((problem or f"rotated[{i}]", problem is None))
    return out


# ---- exportar (Fase 5) ----

EXPORT_SCRIPTS = (
    "SELECT 1",
    "SELECT * FROM t",
    "SELECT a FROM t WHERE id = 1",
    "SELECT leak_0",
    "SELECT fail_0",
    "SET @a = 1",
    "UPDATE t SET a = 1 WHERE id = 2",
    "INSERT INTO t VALUES (1)",
    "DELETE FROM t",
    "DROP TABLE t",
    "SELECT 1; SELECT 2",
    "",
)


def _export_rows(path: Any, fmt: ExportFormat) -> int:
    text = path.read_text(encoding="utf-8")
    if fmt is ExportFormat.CSV:
        return max(0, len(text.splitlines()) - 1)
    if fmt is ExportFormat.JSON:
        return len(json.loads(text))
    return len(text.splitlines())


def _export_case(rng: random.Random, i: int) -> str | None:
    env = Environment(name=rng.choice(HIST_ENVS), color="green", policy="pol")
    policy = _policy(rng, env) if rng.random() < 0.4 else Policy(name=env.policy)
    relax = rng.random() < 0.15
    if relax:
        script = "SELECT * FROM t"
        policy = Policy(name=env.policy, rules=tuple((risk, Action.BLOCK) for risk in Risk))
    script = rng.choice(EXPORT_SCRIPTS if rng.random() < 0.4 else EXPORT_SCRIPTS[:3])
    fmt = rng.choice(list(ExportFormat))
    n_rows, fetch = rng.randint(0, 25), rng.randint(1, 7)
    n_rows = max(n_rows, 2) if rng.random() < 0.8 else n_rows
    pages = max(1, -(-n_rows // fetch))
    mode = rng.choice(["ok", "ok", "cancel", "lost", "exists", "overwrite"])
    at = rng.randint(1, pages + 1)
    holder: list[Any] = []
    ready = threading.Event()

    def hook(page: int) -> None:
        if page != at:
            return
        if mode == "cancel":
            ready.wait(10)
            holder[0].cancel()
        elif mode == "lost":
            raise ConnectionLost("se cayó el túnel")

    rec = Recorder()
    rig = Rig5(driver_kwargs={"n_rows": n_rows, "fetch_hook": hook})
    with tempfile.TemporaryDirectory() as tmp:
        from pathlib import Path

        root = Path(tmp)
        target = root / f"out.{fmt.value}"
        if mode in ("exists", "overwrite"):
            target.write_text("previo", encoding="utf-8")
        session = rig.open(policy=policy, env=env, recorder=rec, fetch_size=fetch)
        try:
            plan = session.plan(script, Scope.ALL)
            blocked_entries = len(rec.entries)
            for st in plan.statements:
                kind = _kind(st.text)
                if kind == "fail":
                    rig.driver.fail_on.add(st.text)
                elif kind == "leak":
                    rig.driver.leak_on.add(st.text)
            if relax or rng.random() < 0.15:
                policy = Policy(name=env.policy) if relax else _policy(rng, env)
                session.policy = policy
            conf = _confirmation(rng, plan, env)
            if relax and rng.random() < 0.7:
                conf = Confirmation(plan.plan_id, env.name)
            shape_ok = len(plan.statements) == 1 and plan.statements[0].kind in (
                StatementKind.SELECT,
                StatementKind.OTHER,
            )
            accepted = shape_ok and _expected(plan, env, policy, conf)
            try:
                handle = session.export(
                    plan, conf, path=target, fmt=fmt, overwrite=mode == "overwrite"
                )
            except PlanRejected:
                handle = None
            if (handle is not None) != accepted:
                return f"export[{i}]: aceptación inesperada ({accepted=}, {script!r})"
            EXPORT_STATS["accepted" if accepted else "rejected"] = (
                EXPORT_STATS.get("accepted" if accepted else "rejected", 0) + 1
            )
            blob = repr(rig.events) + repr(rec.entries)
            if handle is None:
                files = sorted(p.name for p in root.iterdir())
                keep = [target.name] if mode in ("exists", "overwrite") else []
                if rig.driver.executed or files != keep or session.state is not SessionState.READY:
                    return f"export[{i}]: un export rechazado tocó el driver o el disco"
                extra = len(rec.entries) - blocked_entries
                if extra not in (0, len(plan.statements)) or rig.of(ExportFinished):
                    return f"export[{i}]: un export rechazado dejó entradas o eventos"
                if any(e.outcome is not HistoryOutcome.BLOCKED for e in rec.entries):
                    return f"export[{i}]: entrada inesperada en un rechazo"
                return None
            holder.append(handle)
            ready.set()
            done = handle.wait(5)
            if done is None:
                return f"export[{i}]: el export no terminó"
            text = plan.statements[0].text
            kind = _kind(text)
            hit = at <= pages
            if kind in ("fail", "leak") or script == "SET @a = 1":
                want, state = "failed", SessionState.READY
            elif mode == "exists":
                want, state = "failed", SessionState.READY
            elif mode == "cancel" and hit:
                want, state = "cancelled", SessionState.READY
            elif mode == "lost" and hit:
                want, state = "failed", SessionState.LOST
            else:
                want, state = "completed", SessionState.READY
            fin = rig.of(ExportFinished)
            files = sorted(p.name for p in root.iterdir())
            if len(rec.entries) != blocked_entries + 1 or len(fin) != 1:
                return f"export[{i}]: debía dejar una entrada y un ExportFinished"
            entry = rec.entries[-1]
            if entry.outcome.value != want or entry.text != text or session.state is not state:
                return f"export[{i}]: outcome {entry.outcome.value} != {want} ({mode})"
            if (fin[0].error is None) != (want == "completed"):
                return f"export[{i}]: ExportFinished.error incoherente"
            if want == "completed":
                if files != [target.name] or _export_rows(target, fmt) != n_rows:
                    return f"export[{i}]: archivo incorrecto ({files}, filas={n_rows})"
                if fin[0].rows != n_rows or entry.rows_affected != n_rows:
                    return f"export[{i}]: conteo de filas incorrecto"
            else:
                keep = [target.name] if mode in ("exists", "overwrite") else []
                if files != keep or (keep and target.read_text(encoding="utf-8") != "previo"):
                    return f"export[{i}]: archivo parcial o destino tocado ({files})"
            if mode == "exists" and rig.driver.executed:
                return f"export[{i}]: ejecutó la sentencia con el destino ocupado"
            if PASSWORD in blob or (want == "completed" and PASSWORD in target.read_text()):
                return f"export[{i}]: fuga del secreto"
            EXPORT_STATS[want] = EXPORT_STATS.get(want, 0) + 1
            return None
        finally:
            session.close()


def part_export(cases: int = EXPORT_CASES) -> list[tuple[str, bool]]:
    rng = random.Random(SEED + 7)
    EXPORT_STATS.clear()
    out = []
    for i in range(cases):
        problem = _export_case(rng, i)
        out.append((problem or f"export[{i}]", problem is None))
    return out


def _big_script(n: int) -> str:
    return "\n".join(f"SELECT {i} AS n, 'fila-{i}' AS s;" for i in range(n))


def _long_session(n: int) -> tuple[Any, Any, Any, Any]:
    clock = SimClock()
    rig = Rig(driver_kwargs={"clock": clock, "latency": LATENCY})
    session = rig.open()
    plan = session.plan(_big_script(n), Scope.ALL)
    return rig, session, plan, clock


def _texts(plan: Any) -> list[str]:
    return [st.text for st in plan.statements]


def _events_ordered(rig: Rig, count: int) -> bool:
    started = [e.index for e in rig.of(StatementStarted)]
    finished = [e.index for e in rig.of(StatementFinished)]
    return started == list(range(count)) and finished == list(range(count))


def _reset(rig: Rig) -> None:
    rig.driver.executed.clear()
    rig.driver.calls.clear()
    rig.events.clear()
    rig.driver.in_transaction = False


def part_long(n: int = STATEMENTS) -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    rig, session, plan, clock = _long_session(n)
    d: FakeDriver = rig.driver
    texts = _texts(plan)
    out.append(("long_plan_completo", len(texts) == n))

    done = session.run(plan, on_failure=OnFailure.ROLLBACK).wait(60)
    out.append(("long_rollback_ok_estado", done is not None and done.status is RunStatus.COMPLETED))
    out.append(("long_rollback_ok_commit", d.calls == ["begin", "commit"]))
    out.append(("long_sin_duplicados_ni_saltos", d.executed == texts))
    reports = done.reports if done else ()
    out.append(("long_reporte_completo", len(reports) == n))
    out.append(
        (
            "long_reporte_ordenado",
            [r.statement.text for r in reports] == texts and _events_ordered(rig, n),
        )
    )
    out.append(("long_latencia_simulada", all(abs(r.elapsed - LATENCY) < 1e-9 for r in reports)))
    out.append(("long_reloj_simulado", abs(clock.now - n * LATENCY) < 1e-6))

    bad = {n // 2}
    for policy, name in ((OnFailure.STOP, "stop"), (OnFailure.ROLLBACK, "rollback")):
        _reset(rig)
        d.fail_on = {texts[i] for i in bad}
        done = session.run(plan, on_failure=policy).wait(60)
        cut = min(bad) + 1
        out.append((f"long_{name}_prefijo", d.executed == texts[:cut]))
        out.append((f"long_{name}_estado", done is not None and done.status is RunStatus.FAILED))
        out.append((f"long_{name}_reportes", done is not None and len(done.reports) == cut))
        if policy is OnFailure.ROLLBACK:
            out.append(("long_rollback_falla_rollback", d.calls == ["begin", "rollback"]))

    _reset(rig)
    bad = set(range(7, n, 997))
    d.fail_on = {texts[i] for i in bad}
    done = session.run(plan, on_failure=OnFailure.CONTINUE).wait(60)
    out.append(("long_continue_todas", d.executed == texts))
    out.append(
        (
            "long_continue_errores_exactos",
            done is not None
            and {i for i, r in enumerate(done.reports) if r.error is not None} == bad
            and len(done.reports) == n,
        )
    )
    out.append(("long_continue_estado", done is not None and done.status is RunStatus.FAILED))

    for policy in OnFailure:
        _reset(rig)
        d.fail_on = set()
        at = n * 2 // 5
        d.on_execute = lambda t, at=at: session.cancel() if t == texts[at] else None
        done = session.run(plan, on_failure=policy).wait(60)
        d.on_execute = None
        extra = len(d.executed) - (at + 1)
        out.append(
            (
                f"long_cancel_{policy.value}_estado",
                done is not None and done.status is RunStatus.CANCELLED,
            )
        )
        out.append((f"long_cancel_{policy.value}_extra", 0 <= extra <= EXTRA_AFTER_CANCEL))
        out.append((f"long_cancel_{policy.value}_prefijo", d.executed == texts[: len(d.executed)]))
        if policy is OnFailure.ROLLBACK:
            out.append(
                (
                    "long_cancel_rollback",
                    [c for c in d.calls if c != "cancel"] == ["begin", "rollback"],
                )
            )
    session.close()
    return out


class _Inbox(queue.SimpleQueue):
    append = queue.SimpleQueue.put


def part_heartbeat(n: int = STATEMENTS) -> tuple[list[tuple[str, bool]], dict[str, float]]:
    clock = SimClock()
    inbox = _Inbox()
    slow_at = 50
    script = _big_script(n)
    rig = Rig(
        driver_kwargs={"clock": clock, "latency": LATENCY, "slow_on": [], "slow_seconds": 0.1}
    )
    rig.events = inbox  # type: ignore[assignment]
    session = rig.open()
    plan = session.plan(script, Scope.ALL)
    rig.driver.slow_on = {plan.statements[slow_at].text}
    handle = session.run(plan)
    seen = 0
    max_gap = 0.0
    max_call = 0.0
    last = time.perf_counter()
    while not handle.done or not inbox.empty():
        t0 = time.perf_counter()
        try:
            while True:
                inbox.get_nowait()
                seen += 1
        except queue.Empty:
            pass
        _ = session.state, handle.done, session.in_transaction
        session.plan("SELECT 1", Scope.ALL)
        max_call = max(max_call, time.perf_counter() - t0)
        time.sleep(0.001)
        now = time.perf_counter()
        max_gap = max(max_gap, now - last - 0.001)
        last = now
    done = handle.wait(30)
    session.close()
    metrics = {"max_gap_ms": max_gap * 1000, "max_call_ms": max_call * 1000, "events": seen}
    ok_events = done is not None and len(done.reports) == n
    return (
        [
            ("heartbeat_latido", max_gap * 1000 < HEARTBEAT_MAX_MS),
            ("heartbeat_llamadas", max_call * 1000 < HEARTBEAT_MAX_MS),
            ("heartbeat_reporte_completo", ok_events),
        ],
        metrics,
    )


def run(
    combos: int = COMBOS,
    statements: int = STATEMENTS,
    history: int = HISTORY_CASES,
    rotated: int = ROTATED_CASES,
    exports: int = EXPORT_CASES,
) -> dict[str, Any]:
    cases = part_safety(combos)
    cases += part_open()
    cases += part_prompt()
    cases += part_remember()
    cases += part_history(history)
    cases += part_statements()
    cases += part_rotated(rotated)
    cases += part_export(exports)
    cases += part_long(statements)
    heartbeat, metrics = part_heartbeat(statements)
    cases += heartbeat
    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "schema_version": SCHEMA_VERSION,
        "total": len(cases),
        "passed": passed,
        "rate": passed / len(cases),
        "threshold": THRESHOLD,
        "failed": [name for name, ok in cases if not ok],
        "combos": combos,
        "statements": statements,
        "metrics": {k: round(v, 2) for k, v in metrics.items()},
        "safety": dict(STATS),
        "history": dict(HIST_STATS),
        "export": dict(EXPORT_STATS),
    }


def main() -> int:
    report = run()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(f"session evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    print(f"  latido: {report['metrics']}")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())

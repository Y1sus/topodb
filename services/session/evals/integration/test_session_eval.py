# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals de integración de session: ssh real, 3 motores, cancelación, bastión caído, 5000 sentencias.
# ruff: noqa: S106
import functools
import os
import time

import pytest
from keyring.backend import KeyringBackend

pytest.importorskip("tdb_session")
from tdb_contracts import Environment, Policy  # noqa: E402
from tdb_secrets import SecretStore  # noqa: E402
from tdb_session import (  # noqa: E402
    ConnectFailed,
    OnFailure,
    PlanRejected,
    RunStatus,
    Scope,
    SessionState,
    open_session,
)
from tdb_tunnel import make_tunnel  # noqa: E402

pytestmark = pytest.mark.eval

ENGINES = ["mysql", "mariadb", "postgresql"]
ENV = Environment(name="local", color="green", policy="open")
POLICY = Policy(name="open")
QUICK = os.environ.get("TDB_EVAL_SCRIPT_STATEMENTS")
STATEMENTS = int(QUICK or 5000)
LATENCY_MS = 50
HEARTBEAT_MAX_MS = 50.0
SLEEP = {"mysql": "SLEEP(30)", "mariadb": "SLEEP(30)", "postgresql": "pg_sleep(30)"}
TOXI = {"mysql": "mysql", "mariadb": "mariadb", "postgresql": "postgres"}
CANCEL_AFTER_S = 1.5
CANCEL_MAX_S = 5.0
LOST_MAX_S = 20.0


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


def _open(engine, make_conn, eval_env, sql, *, toxiproxy=False, stored=True, **kw):
    conn = make_conn(engine, "ssh", toxiproxy=toxiproxy, secret_ref=f"tdb/eval-{engine}")
    store = SecretStore(MemoryKeyring())
    if stored:
        store.set(conn.secret_ref, sql.password)
    return open_session(
        conn,
        ENV,
        POLICY,
        secrets=store,
        password_prompt=lambda: sql.password,
        tunnel_factory=functools.partial(make_tunnel, ssh_bin=eval_env.ssh_bin),
        connect_timeout=15.0,
        **kw,
    )


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(120)
def test_session_runs_multi_statement_script_over_ssh(engine, make_conn, eval_env, sql, record):
    events = []
    with _open(engine, make_conn, eval_env, sql, on_event=events.append) as session:
        script = (
            "CREATE TEMPORARY TABLE tdb_session_eval (n INT);\n"
            "INSERT INTO tdb_session_eval VALUES (1), (2), (3);\n"
            "SELECT COUNT(*) AS c FROM tdb_session_eval;\n"
            "SELECT n FROM tdb_session_eval ORDER BY n;"
        )
        plan = session.plan(script, Scope.ALL)
        done = session.run(plan).wait(60)
        rows = None
        finished = [e for e in events if type(e).__name__ == "StatementFinished"]
        if finished and finished[-1].result is not None:
            rows = finished[-1].result.fetch(10).rows
        record.check(
            f"session_script_{engine}",
            {
                "statements": len(plan.statements),
                "completed": int(done is not None and done.status is RunStatus.COMPLETED),
                "reports": len(done.reports) if done else 0,
                "errors": sum(r.error is not None for r in done.reports) if done else -1,
                "last_rows_ok": int(rows == ((1,), (2,), (3,))),
                "ready_after": int(session.state is SessionState.READY),
            },
            {
                "statements": ("==", 4),
                "completed": ("==", 1),
                "reports": ("==", 4),
                "errors": ("==", 0),
                "last_rows_ok": ("==", 1),
                "ready_after": ("==", 1),
            },
        )


@pytest.mark.timeout(120)
def test_session_prompt_fallback_when_store_is_empty(make_conn, eval_env, sql, record):
    with _open("mysql", make_conn, eval_env, sql, stored=False) as session:
        done = session.run(session.plan("SELECT 1 AS one", Scope.ALL)).wait(30)
        record.check(
            "session_prompt_fallback_mysql",
            {"completed": int(done is not None and done.status is RunStatus.COMPLETED)},
            {"completed": ("==", 1)},
        )


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(120)
def test_session_cancel_long_query(engine, make_conn, eval_env, sql, record):
    with _open(engine, make_conn, eval_env, sql) as session:
        plan = session.plan(f"SELECT {SLEEP[engine]}; SELECT 2", Scope.ALL)
        handle = session.run(plan)
        time.sleep(CANCEL_AFTER_S)
        t_cancel = time.monotonic()
        handle.cancel()
        done = handle.wait(CANCEL_MAX_S + 5)
        took = time.monotonic() - t_cancel
        after = session.run(session.plan("SELECT 1 AS one", Scope.ALL)).wait(30)
        record.check(
            f"session_cancel_{engine}",
            {
                "cancelled": int(done is not None and done.status is RunStatus.CANCELLED),
                "seconds_after_cancel": round(took, 2),
                "second_statement_not_run": int(done is not None and len(done.reports) == 1),
                "session_reusable": int(after is not None and after.status is RunStatus.COMPLETED),
            },
            {
                "cancelled": ("==", 1),
                "seconds_after_cancel": ("<", CANCEL_MAX_S),
                "second_statement_not_run": ("==", 1),
                "session_reusable": ("==", 1),
            },
        )


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
@pytest.mark.timeout(240)
def test_session_bastion_loss_then_reconnect(
    engine, make_conn, eval_env, sql, bastion, waiter, record
):
    with _open(engine, make_conn, eval_env, sql) as session:
        handle = session.run(session.plan(f"SELECT {SLEEP[engine]}", Scope.ALL))
        time.sleep(CANCEL_AFTER_S)
        t_kill = time.monotonic()
        bastion.kill()
        done = handle.wait(LOST_MAX_S + 10)
        lost_s = time.monotonic() - t_kill
        lost_state = session.state is SessionState.LOST
        try:
            session.run(session.plan("SELECT 1", Scope.ALL))
            refused = False
        except PlanRejected:
            refused = True
        bastion.start()
        waiter(bastion.running, 60, 0.5, "bastión arriba")
        reconnected = False
        for _ in range(15):
            try:
                session.reconnect()
                reconnected = True
                break
            except ConnectFailed:
                time.sleep(1.0)
        again = (
            session.run(session.plan("SELECT 1 AS one", Scope.ALL)).wait(30)
            if reconnected
            else None
        )
        record.check(
            f"session_bastion_loss_{engine}",
            {
                "failed": int(done is not None and done.status is RunStatus.FAILED),
                "seconds_to_lost": round(lost_s, 2),
                "state_lost": int(lost_state),
                "run_refused_while_lost": int(refused),
                "reconnected": int(reconnected),
                "works_after": int(again is not None and again.status is RunStatus.COMPLETED),
                "ready_after": int(session.state is SessionState.READY),
            },
            {
                "failed": ("==", 1),
                "seconds_to_lost": ("<", LOST_MAX_S),
                "state_lost": ("==", 1),
                "run_refused_while_lost": ("==", 1),
                "reconnected": ("==", 1),
                "works_after": ("==", 1),
                "ready_after": ("==", 1),
            },
        )


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
@pytest.mark.timeout(1500)
def test_session_long_script_with_latency(engine, make_conn, eval_env, sql, toxi, record):
    toxi.add_latency(TOXI[engine], LATENCY_MS, "downstream")
    events = []
    with _open(engine, make_conn, eval_env, sql, toxiproxy=True, on_event=events.append) as s:
        script = "\n".join(f"SELECT {i} AS n, 'fila-{i}' AS s;" for i in range(STATEMENTS))
        plan = s.plan(script, Scope.ALL)
        t0 = time.monotonic()
        handle = s.run(plan, on_failure=OnFailure.STOP)
        gaps = []
        calls = []
        last = time.perf_counter()
        while not handle.done:
            c0 = time.perf_counter()
            _ = s.state, handle.done
            s.plan("SELECT 1", Scope.ALL)
            calls.append(time.perf_counter() - c0)
            time.sleep(0.01)
            now = time.perf_counter()
            gaps.append(now - last - 0.01)
            last = now
        done = handle.wait(60)
        elapsed = time.monotonic() - t0
        reports = done.reports if done else ()
        elapsed_ms = sorted(r.elapsed * 1000 for r in reports)
        record.check(
            f"session_long_script_{engine}",
            {
                "statements": len(reports),
                "errors": sum(r.error is not None for r in reports),
                "completed": int(done is not None and done.status is RunStatus.COMPLETED),
                "report_ordered": int(
                    [r.statement.text for r in reports] == [st.text for st in plan.statements]
                ),
                "heartbeat_max_lag_ms": round(max(gaps, default=0.0) * 1000, 1),
                "call_max_ms": round(max(calls, default=0.0) * 1000, 1),
                "latency_injected_ms": LATENCY_MS,
                "statement_p50_ms": round(elapsed_ms[len(elapsed_ms) // 2], 1) if reports else 0,
                "total_seconds": round(elapsed, 1),
            },
            {
                "statements": ("==", STATEMENTS),
                "errors": ("==", 0),
                "completed": ("==", 1),
                "report_ordered": ("==", 1),
                "heartbeat_max_lag_ms": ("<", HEARTBEAT_MAX_MS),
                "call_max_ms": ("<", HEARTBEAT_MAX_MS),
                "statement_p50_ms": (">=", LATENCY_MS * 0.9),
            },
        )

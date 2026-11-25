# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals reales de la Fase 5 (ssh, 3 motores): historial, exportar, esquema, EXPLAIN y rotada.
# ruff: noqa: S608, S106
from __future__ import annotations

import dataclasses
import functools
import json
import resource
import time

import pytest
from keyring.backend import KeyringBackend

pytest.importorskip("tdb_session")
from tdb_contracts import (  # noqa: E402
    Environment,
    HistoryOutcome,
    Policy,
    SchemaSnapshot,
)
from tdb_history import HistoryStore  # noqa: E402
from tdb_schemadiff import diff_snapshots  # noqa: E402
from tdb_secrets import SecretStore  # noqa: E402
from tdb_session import (  # noqa: E402
    Confirmation,
    ExportFinished,
    ExportFormat,
    PasswordAnswer,
    PlanRejected,
    RunStatus,
    Scope,
    StoredPasswordRejected,
    open_session,
)
from tdb_tunnel import make_tunnel  # noqa: E402

pytestmark = pytest.mark.eval

ENGINES = ["mysql", "mariadb", "postgresql"]
LOCAL_ENV = Environment(name="local", color="green", policy="open")
OPEN = Policy(name="open")
PROD_ENV = Environment(name="production", color="red", policy="production")
PROD = Policy.from_dict(
    {
        "name": "production",
        "delete_without_where": "block",
        "update_without_where": "block",
        "drop": "block",
        "truncate": "block",
        "ddl": "confirm_typing_name",
        "write": "confirm",
        "unclassified": "block",
    }
)
SLEEP = {
    "mysql": "SELECT SLEEP(30)",
    "mariadb": "SELECT SLEEP(30)",
    "postgresql": "SELECT pg_sleep(30)",
}
EXPORT_ROWS = 300_000
RSS_GROWTH_MAX_MB = 150.0
DIGITS = "(" + " UNION ALL ".join(f"SELECT {i} AS d" for i in range(10)) + ")"


def rows_sql(engine: str, n: int, extra: str = "") -> str:
    if engine == "postgresql":
        return f"SELECT g AS n, 'fila-' || g AS s FROM generate_series(1, {n}) AS g {extra}".strip()
    cross = ", ".join(f"{DIGITS} {c}" for c in "abcdefg")
    expr = " + ".join(f"{10**i} * {c}.d" for i, c in enumerate("abcdefg")) + " + 1"
    return (
        f"SELECT n, CONCAT('fila-', n) AS s FROM (SELECT {expr} AS n FROM {cross}) t "
        f"WHERE n <= {n} {extra}"
    ).strip()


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


def open_s(engine, make_conn, eval_env, sql, *, env=LOCAL_ENV, policy=OPEN, store=None, **kw):
    conn = dataclasses.replace(
        make_conn(engine, "ssh", secret_ref=f"tdb/p5-{engine}"), environment=env.name
    )
    sink = kw.pop("on_event", None)
    collected: list = []

    def on_event(event):
        collected.append(event)
        if sink is not None:
            sink(event)

    if store is None:
        store = SecretStore(MemoryKeyring())
        store.set(conn.secret_ref, sql.password)
    session = open_session(
        conn,
        env,
        policy,
        secrets=store,
        password_prompt=kw.pop("password_prompt", lambda: sql.password),
        tunnel_factory=functools.partial(make_tunnel, ssh_bin=eval_env.ssh_bin),
        connect_timeout=15.0,
        on_event=on_event,
        **kw,
    )
    session.p5_events = collected
    return session


def run_script(session, script: str):
    """Planea y ejecuta aceptando confirmaciones (solo para preparar el escenario)."""
    plan = session.plan(script, Scope.ALL)
    conf = Confirmation(plan.plan_id, plan.confirm_text) if plan.needs_confirmation else None
    done = session.run(plan, conf).wait(120)
    assert done is not None and done.status is RunStatus.COMPLETED, (script, done)
    return done


def rows(session, text: str) -> list[tuple]:
    """Ejecuta una consulta de verificación y devuelve sus filas (cursor del último evento)."""
    mark = len(session.p5_events)
    done = session.run(session.plan(text, Scope.ALL)).wait(60)
    assert done is not None and done.status is RunStatus.COMPLETED, (text, done)
    for event in reversed(session.p5_events[mark:]):
        if type(event).__name__ == "StatementFinished" and event.result is not None:
            return [tuple(r) for r in event.result.fetch(1000).rows]
    return []


def count(session, table: str) -> int:
    return int(rows(session, f"SELECT COUNT(*) AS c FROM {table}")[0][0])


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


# ----------------------------------------------------------------------------- historial


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(240)
def test_phase5_history_records_every_attempt_once(
    engine, make_conn, eval_env, sql, tmp_path, record
):
    store = HistoryStore(tmp_path / "h.sqlite")
    events: list = []
    with open_s(engine, make_conn, eval_env, sql) as setup:
        run_script(
            setup,
            "DROP TABLE IF EXISTS p5_hist;\n"
            "CREATE TABLE p5_hist (id INT PRIMARY KEY, v VARCHAR(20));\n"
            "INSERT INTO p5_hist VALUES (1, 'a'), (2, 'b'), (3, 'c');",
        )
    try:
        with open_s(
            engine,
            make_conn,
            eval_env,
            sql,
            env=PROD_ENV,
            policy=PROD,
            recorder=store.record,
            on_event=events.append,
        ) as s:
            ok = s.plan("SELECT * FROM p5_hist LIMIT 5", Scope.ALL)
            s.run(ok).wait(60)
            upd = s.plan("UPDATE p5_hist SET v = 'z' WHERE id = 1", Scope.ALL)
            s.run(upd, Confirmation(upd.plan_id)).wait(60)
            blocked = s.plan("DELETE FROM p5_hist", Scope.ALL)
            rejected = 0
            try:
                s.run(blocked)
            except PlanRejected:
                rejected = 1
            bad = s.plan("SELECT * FROM p5_no_existe LIMIT 1", Scope.ALL)
            s.run(bad).wait(60)
            sleep = s.plan(SLEEP[engine], Scope.ALL)
            handle = s.run(sleep)
            time.sleep(1.5)
            handle.cancel()
            handle.wait(30)
            declined = s.plan("UPDATE p5_hist SET v = 'q' WHERE id = 2", Scope.ALL)
            s.record_declined(declined)
        entries = list(reversed(store.search(limit=50)))
        outcomes = [e.outcome for e in entries]
        want = [
            HistoryOutcome.COMPLETED,
            HistoryOutcome.COMPLETED,
            HistoryOutcome.BLOCKED,
            HistoryOutcome.FAILED,
            HistoryOutcome.CANCELLED,
            HistoryOutcome.DECLINED,
        ]
        raw = b"".join(p.read_bytes() for p in tmp_path.glob("h.sqlite*") if p.is_file())
        upd_entry = entries[1] if len(entries) > 1 else None
        with open_s(engine, make_conn, eval_env, sql) as check:
            intact = count(check, "p5_hist")
        found = store.search("p5_hist", limit=50)
        record.check(
            f"phase5_history_{engine}",
            {
                "entries": len(entries),
                "outcomes_exact": int(outcomes == want),
                "blocked_rejected": rejected,
                "environment_production": int(all(e.environment == "production" for e in entries)),
                "texts_exact": int(
                    [e.text for e in entries[:3]]
                    == [
                        "SELECT * FROM p5_hist LIMIT 5",
                        "UPDATE p5_hist SET v = 'z' WHERE id = 1",
                        "DELETE FROM p5_hist",
                    ]
                ),
                "update_rows_affected": (upd_entry.rows_affected if upd_entry else -1) or -1,
                "update_confirmed": int(bool(upd_entry and upd_entry.confirmed)),
                "failed_has_error": int(entries[3].error is not None) if len(entries) > 3 else 0,
                "password_in_file": int(sql.password.encode() in raw),
                "search_hits": len(found),
                "history_failed_events": sum(type(e).__name__ == "HistoryFailed" for e in events),
                "blocked_delete_did_not_run": int(intact == 3),
            },
            {
                "entries": ("==", 6),
                "outcomes_exact": ("==", 1),
                "blocked_rejected": ("==", 1),
                "environment_production": ("==", 1),
                "texts_exact": ("==", 1),
                "update_rows_affected": ("==", 1),
                "update_confirmed": ("==", 1),
                "failed_has_error": ("==", 1),
                "password_in_file": ("==", 0),
                "search_hits": ("==", 4),
                "history_failed_events": ("==", 0),
                "blocked_delete_did_not_run": ("==", 1),
            },
        )
    finally:
        store.close()
        with open_s(engine, make_conn, eval_env, sql) as cleanup:
            run_script(cleanup, "DROP TABLE IF EXISTS p5_hist")


# ----------------------------------------------------------------------------- exportar


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(300)
def test_phase5_export_streams_everything_and_cancels_clean(
    engine, make_conn, eval_env, sql, tmp_path, record
):
    metrics: dict[str, float] = {}
    events: list = []
    with open_s(engine, make_conn, eval_env, sql, on_event=events.append) as s:
        base = rss_mb()
        exported = []
        for fmt in (ExportFormat.CSV, ExportFormat.NDJSON, ExportFormat.JSON):
            path = tmp_path / f"out.{fmt.value}"
            plan = s.plan(rows_sql(engine, EXPORT_ROWS, "ORDER BY n"), Scope.ALL)
            done = s.export(plan, path=path, fmt=fmt).wait(240)
            exported.append(
                (fmt, path, done, [e for e in events if isinstance(e, ExportFinished)][-1])
            )
        # la memoria se mide ANTES de releer los archivos: la verificación también consume
        metrics["rss_growth_mb"] = round(rss_mb() - base, 1)
        for fmt, path, done, fin in exported:
            if fmt is ExportFormat.CSV:
                lines = path.read_text(encoding="utf-8").splitlines()
                rows_ok = len(lines) == EXPORT_ROWS + 1 and lines[1].startswith("1,fila-1")
                rows_ok = rows_ok and lines[-1].startswith(f"{EXPORT_ROWS},fila-{EXPORT_ROWS}")
            elif fmt is ExportFormat.NDJSON:
                lines = path.read_text(encoding="utf-8").splitlines()
                first, last = json.loads(lines[0]), json.loads(lines[-1])
                rows_ok = len(lines) == EXPORT_ROWS and first["n"] == 1 and last["n"] == EXPORT_ROWS
            else:
                data = json.loads(path.read_text(encoding="utf-8"))
                rows_ok = len(data) == EXPORT_ROWS and data[0]["s"] == "fila-1"
            metrics[f"{fmt.value}_complete"] = int(
                bool(done and done.status is RunStatus.COMPLETED and fin.error is None and rows_ok)
            )
            metrics[f"{fmt.value}_rows_reported"] = fin.rows
            metrics[f"{fmt.value}_mode_0600"] = int((path.stat().st_mode & 0o777) == 0o600)
        # no sobrescribe un destino existente
        target = tmp_path / "existe.csv"
        target.write_text("intacto", encoding="utf-8")
        plan = s.plan("SELECT 1 AS x", Scope.ALL)
        done = s.export(plan, path=target, fmt=ExportFormat.CSV).wait(60)
        metrics["existing_untouched"] = int(
            target.read_text(encoding="utf-8") == "intacto"
            and done is not None
            and done.status is RunStatus.FAILED
        )
        # cancelación: sin archivo parcial ni temporales, sesión utilizable
        big = tmp_path / "cancel" / "big.csv"
        plan = s.plan(rows_sql(engine, 10_000_000), Scope.ALL)
        handle = s.export(plan, path=big, fmt=ExportFormat.CSV)
        t0 = time.monotonic()
        time.sleep(1.5)
        handle.cancel()
        fin_run = handle.wait(60)
        metrics["cancel_seconds"] = round(time.monotonic() - t0 - 1.5, 2)
        metrics["cancel_status_cancelled"] = int(
            bool(fin_run and fin_run.status is RunStatus.CANCELLED)
        )
        leftovers = [p for p in big.parent.glob("*")] if big.parent.exists() else []
        metrics["cancel_no_partial_files"] = int(not leftovers)
        after = s.run(s.plan("SELECT 1 AS ok", Scope.ALL)).wait(30)
        metrics["session_usable_after_cancel"] = int(
            bool(after and after.status is RunStatus.COMPLETED and s.state.value == "ready")
        )
    thresholds = {k: ("==", 1) for k in metrics if k.endswith(("_complete", "_0600", "untouched"))}
    thresholds.update(
        {
            "csv_rows_reported": ("==", EXPORT_ROWS),
            "json_rows_reported": ("==", EXPORT_ROWS),
            "ndjson_rows_reported": ("==", EXPORT_ROWS),
            "rss_growth_mb": ("<", RSS_GROWTH_MAX_MB),
            "cancel_seconds": ("<", 10.0),
            "cancel_status_cancelled": ("==", 1),
            "cancel_no_partial_files": ("==", 1),
            "session_usable_after_cancel": ("==", 1),
        }
    )
    record.check(f"phase5_export_{engine}", metrics, thresholds)


# ----------------------------------------------------------------------------- esquema

DDL = {
    "mysql": {
        "base": [
            "DROP TABLE IF EXISTS p5s_b",
            "DROP TABLE IF EXISTS p5s_a",
            "DROP TABLE IF EXISTS p5s_old",
            "DROP TABLE IF EXISTS p5s_new",
            "CREATE TABLE p5s_a (id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(20) NOT NULL)",
            "CREATE TABLE p5s_b (id INT PRIMARY KEY, a_id INT, CONSTRAINT fk_p5s FOREIGN KEY "
            "(a_id) REFERENCES p5s_a (id))",
            "CREATE TABLE p5s_old (id INT PRIMARY KEY)",
        ],
        "change": [
            "ALTER TABLE p5s_a ADD COLUMN extra_c INT",
            "ALTER TABLE p5s_a MODIFY name VARCHAR(40) NOT NULL",
            "CREATE INDEX ix_p5s_name ON p5s_a (name)",
            "ALTER TABLE p5s_b DROP FOREIGN KEY fk_p5s",
            "DROP TABLE p5s_old",
            "CREATE TABLE p5s_new (id INT PRIMARY KEY)",
        ],
    },
    "postgresql": {
        "base": [
            "DROP TABLE IF EXISTS p5s_b",
            "DROP TABLE IF EXISTS p5s_a",
            "DROP TABLE IF EXISTS p5s_old",
            "DROP TABLE IF EXISTS p5s_new",
            "CREATE TABLE p5s_a (id SERIAL PRIMARY KEY, name VARCHAR(20) NOT NULL)",
            "CREATE TABLE p5s_b (id INT PRIMARY KEY, a_id INT, CONSTRAINT fk_p5s FOREIGN KEY "
            "(a_id) REFERENCES p5s_a (id))",
            "CREATE TABLE p5s_old (id INT PRIMARY KEY)",
        ],
        "change": [
            "ALTER TABLE p5s_a ADD COLUMN extra_c INT",
            "ALTER TABLE p5s_a ALTER COLUMN name TYPE VARCHAR(40)",
            "CREATE INDEX ix_p5s_name ON p5s_a (name)",
            "ALTER TABLE p5s_b DROP CONSTRAINT fk_p5s",
            "DROP TABLE p5s_old",
            "CREATE TABLE p5s_new (id INT PRIMARY KEY)",
        ],
    },
}
DDL["mariadb"] = DDL["mysql"]
EXPECTED_CHANGES = {
    ("table_only_left", "p5s_old", None),
    ("table_only_right", "p5s_new", None),
    ("column_only_right", "p5s_a", "extra_c"),
    ("column_changed", "p5s_a", "name"),
    ("index_only_right", "p5s_a", "ix_p5s_name"),
    ("foreign_key_only_left", "p5s_b", "fk_p5s"),
}


def only_p5s(snap: SchemaSnapshot) -> SchemaSnapshot:
    tables = tuple(t for t in snap.tables if t.name.startswith("p5s_"))
    return SchemaSnapshot(engine=snap.engine, database=snap.database, tables=tables)


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(240)
def test_phase5_schema_diff_finds_exactly_the_real_changes(
    engine, make_conn, eval_env, sql, record
):
    ddl = DDL[engine]
    with open_s(engine, make_conn, eval_env, sql) as s:
        try:
            for stmt in ddl["base"]:
                run_script(s, stmt)
            a1 = only_p5s(s.schema_snapshot())
            a2 = only_p5s(s.schema_snapshot())
            same = diff_snapshots(a1, a2)
            for stmt in ddl["change"]:
                run_script(s, stmt)
            b = only_p5s(s.schema_snapshot())
            diff = diff_snapshots(a1, b, left_label="antes", right_label="después")
            got = {(c.kind.value, c.table, c.name) for c in diff.changes}
            summary = {k: 0 for k in ("changes",)}
            summary["changes"] = len(diff.changes)
            col = next((c for c in diff.changes if c.kind.value == "column_changed"), None)
            record.check(
                f"phase5_schema_{engine}",
                {
                    "tables_before": len(a1.tables),
                    "identical_snapshots_changes": len(same.changes),
                    "changes": summary["changes"],
                    "exact_expected_set": int(got == EXPECTED_CHANGES),
                    "column_change_mentions_varchar": int(
                        bool(col and "40" in (col.right or "") and "20" in (col.left or ""))
                    ),
                },
                {
                    "tables_before": ("==", 3),
                    "identical_snapshots_changes": ("==", 0),
                    "changes": ("==", len(EXPECTED_CHANGES)),
                    "exact_expected_set": ("==", 1),
                    "column_change_mentions_varchar": ("==", 1),
                },
            )
        finally:
            for table in ("p5s_b", "p5s_a", "p5s_old", "p5s_new"):
                run_script(s, f"DROP TABLE IF EXISTS {table}")


# ----------------------------------------------------------------------------- EXPLAIN

ANALYZE_DELETE = {
    "mysql": None,
    "mariadb": "ANALYZE DELETE FROM p5_ex WHERE id = 1",
    "postgresql": "EXPLAIN (ANALYZE) DELETE FROM p5_ex WHERE id = 1",
}


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(240)
def test_phase5_explain_reads_and_analyze_executes_under_guard(
    engine, make_conn, eval_env, sql, record
):
    metrics: dict[str, float] = {}
    with open_s(engine, make_conn, eval_env, sql) as s:
        run_script(
            s,
            "DROP TABLE IF EXISTS p5_ex;\n"
            "CREATE TABLE p5_ex (id INT PRIMARY KEY, v VARCHAR(10));\n"
            "INSERT INTO p5_ex VALUES (1, 'a'), (2, 'b');",
        )
        try:
            plain = s.plan("EXPLAIN SELECT * FROM p5_ex", Scope.ALL)
            done = s.run(plain).wait(30)
            metrics["explain_select_ok"] = int(bool(done and done.status is RunStatus.COMPLETED))
            metrics["explain_select_no_write_risk"] = int("write" not in str(plain.decision))
            dele = s.plan("EXPLAIN DELETE FROM p5_ex", Scope.ALL)
            s.run(dele).wait(30)
            metrics["plain_explain_dml_did_not_delete"] = int(count(s, "p5_ex") == 2)
            statement = ANALYZE_DELETE[engine]
            if statement is not None:
                plan = s.plan(statement, Scope.ALL)
                metrics["analyze_dml_is_a_delete"] = int(
                    plan.statements[0].kind.value == "delete"
                    and "write" in [r.value for r in plan.statements[0].risks]
                )
                conf = (
                    Confirmation(plan.plan_id, plan.confirm_text)
                    if plan.needs_confirmation
                    else None
                )
                s.run(plan, conf).wait(60)
                metrics["analyze_really_deleted"] = int(count(s, "p5_ex") == 1)
            with open_s(engine, make_conn, eval_env, sql, env=PROD_ENV, policy=PROD) as prod:
                before = count(s, "p5_ex")
                query = (
                    "EXPLAIN ANALYZE DELETE FROM p5_ex"
                    if engine == "postgresql"
                    else (
                        "ANALYZE DELETE FROM p5_ex" if engine == "mariadb" else "DELETE FROM p5_ex"
                    )
                )
                plan = prod.plan(query, Scope.ALL)
                rejected = 0
                try:
                    prod.run(plan)
                except PlanRejected:
                    rejected = 1
                metrics["prod_analyze_delete_blocked"] = int(plan.blocked and rejected == 1)
                metrics["prod_table_intact"] = int(count(s, "p5_ex") == before)
        finally:
            run_script(s, "DROP TABLE IF EXISTS p5_ex")
    record.check(f"phase5_explain_{engine}", metrics, {k: ("==", 1) for k in metrics})


# ----------------------------------------------------------------------------- contraseña rotada


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(180)
def test_phase5_rotated_stored_password_prompts_once_and_recovers(
    engine, make_conn, eval_env, sql, record
):
    conn = make_conn(engine, "ssh", secret_ref=f"tdb/p5-{engine}")
    store = SecretStore(MemoryKeyring())
    store.set(conn.secret_ref, "contrasena_vieja_rotada")
    events: list = []
    prompts: list[int] = []

    def prompt():
        prompts.append(1)
        return PasswordAnswer(sql.password, remember=True)

    with open_s(
        engine,
        make_conn,
        eval_env,
        sql,
        store=store,
        password_prompt=prompt,
        on_event=events.append,
    ) as s:
        ready = s.state.value == "ready"
    stored = store.get(conn.secret_ref)
    rejected = [e for e in events if isinstance(e, StoredPasswordRejected)]
    # segunda apertura: ya no pregunta
    prompts.clear()
    with open_s(engine, make_conn, eval_env, sql, store=store, password_prompt=prompt) as s2:
        ready2 = s2.state.value == "ready"
    blob = repr(events)
    record.check(
        f"phase5_rotated_{engine}",
        {
            "ready_after_reprompt": int(ready),
            "rejected_events": len(rejected),
            "stored_replaced": int(bool(stored and stored.reveal() == sql.password)),
            "second_open_prompts": len(prompts),
            "second_open_ready": int(ready2),
            "old_password_in_events": int("contrasena_vieja_rotada" in blob),
            "new_password_in_events": int(sql.password in blob),
        },
        {
            "ready_after_reprompt": ("==", 1),
            "rejected_events": ("==", 1),
            "stored_replaced": ("==", 1),
            "second_open_prompts": ("==", 0),
            "second_open_ready": ("==", 1),
            "old_password_in_events": ("==", 0),
            "new_password_in_events": ("==", 0),
        },
    )

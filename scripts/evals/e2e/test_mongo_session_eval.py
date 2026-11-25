# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals reales de session con MongoDB (directo y ssh): paginado, historial, exportar, EXPLAIN.
# ruff: noqa: S106
from __future__ import annotations

import dataclasses
import gc
import json
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

pytest.importorskip("tdb_session")
from mongo_eval_helpers import (  # noqa: E402
    LOCAL_ENV,
    OPEN,
    PASSWORD,
    PROD,
    PROD_ENV,
    MemoryKeyring,
    direct_conn,
    open_mongo_session,
    rss_mb,
    ssh_conn,
)
from tdb_contracts import HistoryOutcome, Risk, SecretRef, StatementKind  # noqa: E402
from tdb_history import HistoryStore  # noqa: E402
from tdb_secrets import SecretStore  # noqa: E402
from tdb_session import (  # noqa: E402
    Confirmation,
    ConnectFailed,
    ExportFinished,
    ExportFormat,
    ExportProgress,
    PasswordAnswer,
    PlanRejected,
    RunStatus,
    Scope,
    StatementFinished,
    StoredPasswordRejected,
)

pytestmark = pytest.mark.eval

OPS = {"==": lambda a, b: a == b, "<": lambda a, b: a < b}
VIAS = ["direct", "ssh"]
DOCS = 300_000
RSS_GROWTH_MAX_MB = 100.0
HEAVY = (
    "db.big.aggregate([{$lookup: {from: 'big', let: {n: '$n'}, as: 'x', pipeline: ["
    "{$match: {$expr: {$ne: ['$n', '$$n']}}}, {$group: {_id: null, c: {$sum: 1}}}]}}, "
    "{$group: {_id: null, t: {$sum: 1}}}], {allowDiskUse: true})"
)
SLOW_FIND = "db.big.find().sort({_id: 1})"


@pytest.fixture(scope="module")
def dbname(mongo_client: Any) -> Any:
    """Base propia `mgo_sess_*` con 300 000 documentos y colecciones chicas de verificación."""
    name = f"mgo_sess_{uuid.uuid4().hex[:8]}"
    db = mongo_client[name]
    for start in range(0, DOCS, 10_000):
        db["big"].insert_many(
            [
                {"_id": i, "n": i, "s": f"fila-{i}", "g": i % 100, "o": {"k": i}}
                for i in range(start, start + 10_000)
            ],
            ordered=False,
        )
    db["small"].insert_many([{"_id": i, "v": i} for i in range(10)])
    db["typed"].insert_many(
        [
            {"_id": 1, "a": 1, "b": "x", "c": {"d": 1}, "e": [1, 2], "f": None},
            {"_id": 2, "a": 2, "b": "y", "ts": datetime(2026, 1, 1, tzinfo=UTC)},
            {"_id": 3, "a": 3, "b": 7},
        ]
    )
    db["typed"].create_index([("a", 1)], unique=True, name="a_u")
    db.create_collection("empty")
    db.create_collection("vista", viewOn="small", pipeline=[{"$match": {}}])
    gc.collect()
    yield name
    mongo_client.drop_database(name)


@pytest.fixture
def isolated_history(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Any:
    """Ningún eval escribe en ~/.local/share/tdb."""
    monkeypatch.setenv("TDB_DATA_DIR", str(tmp_path / "data"))
    return tmp_path


@pytest.fixture
def opener(request: pytest.FixtureRequest, mongo_port: int, dbname: str) -> Any:
    """Abre sesiones reales: `via` = direct (puerto publicado) o ssh (bastión de los evals)."""
    sessions: list[Any] = []

    def open_one(via: str, env: Any = LOCAL_ENV, policy: Any = OPEN, *, tag: str = "s", **kw: Any):
        ref = f"tdb/mgo-sess-{via}-{tag}"
        if via == "ssh":
            eval_env = request.getfixturevalue("eval_env")
            make_conn = request.getfixturevalue("make_conn")
            conn = ssh_conn(make_conn, dbname, ref)
            kw["ssh_bin"] = eval_env.ssh_bin
        else:
            conn = direct_conn(mongo_port, dbname, ref)
        events: list[Any] = []
        sink = kw.pop("on_event", None)

        def on_event(event: Any) -> None:
            events.append(event)
            if sink is not None:
                sink(event)

        session = open_mongo_session(conn, env, policy, on_event=on_event, **kw)
        session.m_events = events
        sessions.append(session)
        return session

    yield open_one
    for session in sessions:
        session.close()


def run_text(session: Any, text: str, *, timeout: float = 60) -> Any:
    plan = session.plan(text, Scope.ALL)
    conf = Confirmation(plan.plan_id, plan.confirm_text) if plan.needs_confirmation else None
    done = session.run(plan, conf).wait(timeout)
    assert done is not None, text
    return done


def rows_of(session: Any, text: str, n: int = 1000) -> list[tuple]:
    mark = len(session.m_events)
    done = run_text(session, text)
    assert done.status is RunStatus.COMPLETED, (text, done)
    for event in reversed(session.m_events[mark:]):
        if isinstance(event, StatementFinished) and event.result is not None:
            return [tuple(r) for r in event.result.fetch(n).rows]
    return []


def heavy_active(mongo_client: Any, dbname: str) -> int:
    stages = [
        {"$currentOp": {"allUsers": True}},
        {"$match": {"ns": f"{dbname}.big", "command.aggregate": "big"}},
    ]
    return len(list(mongo_client.admin.aggregate(stages)))


class RssPeak:
    """Muestrea el RSS actual durante el bloque (el máximo histórico no sirve tras sembrar)."""

    def __enter__(self) -> RssPeak:
        gc.collect()
        self.base = self.peak = rss_mb()
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._loop, daemon=True)
        self._th.start()
        return self

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.peak = max(self.peak, rss_mb())
            time.sleep(0.05)

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._th.join(2)
        self.peak = max(self.peak, rss_mb())

    @property
    def growth(self) -> float:
        return round(self.peak - self.base, 1)


# ----------------------------------------------------------------------------- find paginado


@pytest.mark.parametrize("via", VIAS)
@pytest.mark.timeout(300)
def test_mongo_session_paged_find_has_more_and_flat_memory(via, opener, record):
    session = opener(via)
    plan = session.plan(SLOW_FIND, Scope.ALL)
    stmt = plan.statements[0]
    with RssPeak() as mem:
        done = session.run(plan).wait(120)
        cursor = next(
            e.result
            for e in session.m_events
            if isinstance(e, StatementFinished) and e.result is not None
        )
        pages = rows = first_has_more = 0
        expected, ordered = 0, True
        while True:
            page = cursor.fetch()
            pages += 1
            first_has_more = first_has_more or int(page.has_more)
            for row in page.rows:
                ordered &= row[0] == expected
                expected += 1
            rows += len(page.rows)
            if not page.has_more:
                break
        cursor.close()
    again = rows_of(session, "db.small.countDocuments()")
    record.check(
        f"mongo_session_paged_find_{via}",
        {
            "completed": int(bool(done and done.status is RunStatus.COMPLETED)),
            "kind_select": int(stmt.kind is StatementKind.SELECT),
            "no_write_risk": int(Risk.WRITE not in stmt.risks),
            "first_page_has_more": first_has_more,
            "rows": rows,
            "pages": pages,
            "in_order": int(ordered),
            "rss_growth_mb": mem.growth,
            "session_reusable": int(again == [(10,)]),
        },
        {
            "completed": ("==", 1),
            "kind_select": ("==", 1),
            "no_write_risk": ("==", 1),
            "first_page_has_more": ("==", 1),
            "rows": ("==", DOCS),
            "pages": ("==", DOCS // 1000),
            "in_order": ("==", 1),
            "rss_growth_mb": ("<", RSS_GROWTH_MAX_MB),
            "session_reusable": ("==", 1),
        },
    )


# ----------------------------------------------------------------------------- historial


HISTORY_THRESHOLDS: dict[str, tuple[str, float]] = {
    "entries": ("==", 7),
    "outcomes_exact": ("==", 1),
    "blocked_rejected": ("==", 1),
    "unclassified_blocked_in_plan": ("==", 1),
    "environment_production": ("==", 1),
    "texts_exact": ("==", 1),
    "update_rows_affected": ("==", 1),
    "update_confirmed": ("==", 1),
    "failed_has_e11000": ("==", 1),
    "password_in_file": ("==", 0),
    "history_failed_events": ("==", 0),
    "blocked_delete_did_not_run": ("==", 1),
    "update_applied": ("==", 1),
    "declined_did_not_run": ("==", 1),
}


def history_scenario(via, opener, tmp, mongo_client, dbname, wrap=None):
    """Siete intentos distintos en production; devuelve las métricas del historial resultante."""
    store = HistoryStore(tmp / "h.sqlite")
    coll = mongo_client[dbname]["mgo_hist"]
    coll.drop()
    coll.insert_many([{"_id": 1, "v": 1}, {"_id": 2, "v": 2}, {"_id": 3, "v": 3}])
    events: list[Any] = []
    texts = [
        "db.mgo_hist.find().limit(5)",
        "db.mgo_hist.updateOne({_id: 1}, {$set: {v: 9}})",
        "db.mgo_hist.deleteMany({})",
    ]
    recorder = store.record if wrap is None else wrap(store.record)
    try:
        s = opener(via, PROD_ENV, PROD, tag="hist", recorder=recorder, on_event=events.append)
        s.run(s.plan(texts[0], Scope.ALL)).wait(60)
        upd = s.plan(texts[1], Scope.ALL)
        s.run(upd, Confirmation(upd.plan_id)).wait(60)
        blocked = s.plan(texts[2], Scope.ALL)
        rejected = 0
        try:
            s.run(blocked)
        except PlanRejected:
            rejected = 1
        dup = s.plan("db.mgo_hist.insertOne({_id: 1})", Scope.ALL)
        s.run(dup, Confirmation(dup.plan_id)).wait(60)
        handle = s.run(s.plan(HEAVY, Scope.ALL))
        time.sleep(1.5)
        handle.cancel()
        handle.wait(30)
        declined = s.plan("db.mgo_hist.updateOne({_id: 2}, {$set: {v: 0}})", Scope.ALL)
        s.record_declined(declined)
        js = s.plan("db.mgo_hist.find({$where: 'true'})", Scope.ALL)
        entries = list(reversed(store.search(limit=50)))
        want = [
            HistoryOutcome.COMPLETED,
            HistoryOutcome.COMPLETED,
            HistoryOutcome.BLOCKED,
            HistoryOutcome.FAILED,
            HistoryOutcome.CANCELLED,
            HistoryOutcome.DECLINED,
            HistoryOutcome.BLOCKED,
        ]
        raw = b"".join(p.read_bytes() for p in tmp.glob("h.sqlite*") if p.is_file())
        upd_entry = entries[1] if len(entries) > 1 else None
        return {
            "entries": len(entries),
            "outcomes_exact": int([e.outcome for e in entries] == want),
            "blocked_rejected": rejected,
            "unclassified_blocked_in_plan": int(js.blocked),
            "environment_production": int(all(e.environment == "production" for e in entries)),
            "texts_exact": int([e.text for e in entries[:3]] == texts),
            "update_rows_affected": (upd_entry.rows_affected if upd_entry else -1) or -1,
            "update_confirmed": int(bool(upd_entry and upd_entry.confirmed)),
            "failed_has_e11000": int(len(entries) > 3 and "E11000" in (entries[3].error or "")),
            "password_in_file": int(PASSWORD.encode() in raw),
            "history_failed_events": sum(type(e).__name__ == "HistoryFailed" for e in events),
            "blocked_delete_did_not_run": int(coll.count_documents({}) == 3),
            "update_applied": int(coll.find_one({"_id": 1})["v"] == 9),
            "declined_did_not_run": int(coll.find_one({"_id": 2})["v"] == 2),
        }
    finally:
        store.close()
        coll.drop()


@pytest.mark.parametrize("via", VIAS)
@pytest.mark.timeout(300)
def test_mongo_session_history_one_entry_per_attempt(
    via, opener, isolated_history, mongo_client, dbname, record
):
    metrics = history_scenario(via, opener, isolated_history, mongo_client, dbname)
    record.check(f"mongo_session_history_{via}", metrics, HISTORY_THRESHOLDS)


SABOTAGED_RECORDERS = {
    "drops_blocked": lambda rec: lambda e: None if e.outcome is HistoryOutcome.BLOCKED else rec(e),
    "records_twice": lambda rec: lambda e: (rec(e), rec(e))[0],
    "stores_password": lambda rec: lambda e: rec(dataclasses.replace(e, text=e.text + PASSWORD)),
}


@pytest.mark.parametrize("label", list(SABOTAGED_RECORDERS))
@pytest.mark.timeout(300)
def test_mongo_session_history_eval_detects_sabotage(
    label, opener, isolated_history, mongo_client, dbname, record
):
    """Meta-eval: un recorder roto a propósito debe incumplir al menos un umbral del historial."""
    metrics = history_scenario(
        "direct", opener, isolated_history, mongo_client, dbname, SABOTAGED_RECORDERS[label]
    )
    broken = [k for k, (op, lim) in HISTORY_THRESHOLDS.items() if not OPS[op](metrics[k], lim)]
    record.check(
        f"mongo_session_history_sabotage_{label}",
        {"thresholds_broken": len(broken)},
        {"thresholds_broken": (">=", 1)},
    )


@pytest.mark.timeout(300)
def test_mongo_session_memory_probe_detects_materialization(opener, record):
    """Meta-eval: el muestreador de RSS ve crecer la memoria si el consumidor acumula las filas."""
    s = opener("direct", tag="leak")
    s.run(s.plan(SLOW_FIND, Scope.ALL)).wait(120)
    cursor = next(
        e.result for e in s.m_events if isinstance(e, StatementFinished) and e.result is not None
    )
    hoard: list[tuple] = []
    with RssPeak() as mem:
        while True:
            page = cursor.fetch()
            hoard.extend(page.rows)
            if not page.has_more:
                break
    cursor.close()
    record.check(
        "mongo_session_memory_probe_sabotage",
        {"rows_hoarded": len(hoard), "rss_growth_mb": mem.growth},
        {"rows_hoarded": ("==", DOCS), "rss_growth_mb": (">", 20.0)},
    )


# ----------------------------------------------------------------------------- exportar


@pytest.mark.parametrize("via", VIAS)
@pytest.mark.timeout(900)
def test_mongo_session_export_300k_flat_memory_and_clean_cancel(via, opener, tmp_path, record):
    session = opener(via, tag="exp")
    metrics: dict[str, float] = {}
    exported = []
    with RssPeak() as mem:
        for fmt in (ExportFormat.CSV, ExportFormat.NDJSON, ExportFormat.JSON):
            path = tmp_path / f"out.{fmt.value}"
            plan = session.plan(SLOW_FIND, Scope.ALL)
            done = session.export(plan, path=path, fmt=fmt).wait(400)
            finished = [e for e in session.m_events if isinstance(e, ExportFinished)][-1]
            exported.append((fmt, path, done, finished))
    metrics["rss_growth_mb"] = mem.growth
    for fmt, path, done, fin in exported:
        if fmt is ExportFormat.CSV:
            lines = path.read_text(encoding="utf-8").splitlines()
            rows_ok = len(lines) == DOCS + 1 and lines[0].split(",")[0] == "_id"
            rows_ok = rows_ok and lines[1].startswith("0,0,fila-0")
            rows_ok = rows_ok and lines[-1].startswith(f"{DOCS - 1},{DOCS - 1},fila-{DOCS - 1}")
        elif fmt is ExportFormat.NDJSON:
            lines = path.read_text(encoding="utf-8").splitlines()
            first, last = json.loads(lines[0]), json.loads(lines[-1])
            rows_ok = len(lines) == DOCS and first["_id"] == 0 and last["n"] == DOCS - 1
            rows_ok = (
                rows_ok and first["s"] == "fila-0" and json.loads(last["o"]) == {"k": DOCS - 1}
            )
        else:
            data = json.loads(path.read_text(encoding="utf-8"))
            rows_ok = len(data) == DOCS and data[0]["s"] == "fila-0" and data[-1]["_id"] == DOCS - 1
        metrics[f"{fmt.value}_complete"] = int(
            bool(done and done.status is RunStatus.COMPLETED and fin.error is None and rows_ok)
        )
        metrics[f"{fmt.value}_rows_reported"] = fin.rows
        metrics[f"{fmt.value}_mode_0600"] = int((path.stat().st_mode & 0o777) == 0o600)
    target = tmp_path / "existe.csv"
    target.write_text("intacto", encoding="utf-8")
    done = session.export(
        session.plan("db.small.find()", Scope.ALL), path=target, fmt=ExportFormat.CSV
    ).wait(60)
    metrics["existing_untouched"] = int(
        target.read_text(encoding="utf-8") == "intacto"
        and bool(done)
        and done.status is RunStatus.FAILED
    )
    # cancelación a medio camino: al primer ExportProgress, sin archivo parcial ni temporal
    cdir = tmp_path / "cancel"
    holder: dict[str, Any] = {}

    def on_progress(event: Any) -> None:
        if isinstance(event, ExportProgress) and "h" in holder and not holder.get("fired"):
            holder["fired"] = time.monotonic()
            holder["h"].cancel()

    mid = opener(via, tag="expmid", on_event=on_progress)
    handle = mid.export(mid.plan(SLOW_FIND, Scope.ALL), path=cdir / "big.csv", fmt=ExportFormat.CSV)
    holder["h"] = handle
    fin_run = handle.wait(120)
    seconds = time.monotonic() - holder["fired"] if "fired" in holder else 99.0
    metrics["cancel_mid_fired"] = int("fired" in holder)
    metrics["cancel_mid_cancelled"] = int(bool(fin_run and fin_run.status is RunStatus.CANCELLED))
    metrics["cancel_mid_seconds"] = round(seconds, 2)
    metrics["cancel_mid_no_files"] = int(not cdir.exists() or not list(cdir.glob("*")))
    after = run_text(mid, "db.small.countDocuments()")
    metrics["session_usable_after_cancel"] = int(
        after.status is RunStatus.COMPLETED and mid.state.value == "ready"
    )
    # cancelación mientras el servidor calcula (aggregate pesado): tampoco deja archivos
    hdir = tmp_path / "heavy"
    heavy = mid.export(mid.plan(HEAVY, Scope.ALL), path=hdir / "h.ndjson", fmt=ExportFormat.NDJSON)
    time.sleep(2.0)
    t0 = time.monotonic()
    heavy.cancel()
    heavy_done = heavy.wait(60)
    metrics["cancel_heavy_cancelled"] = int(
        bool(heavy_done and heavy_done.status is RunStatus.CANCELLED)
    )
    metrics["cancel_heavy_seconds"] = round(time.monotonic() - t0, 2)
    metrics["cancel_heavy_no_files"] = int(not hdir.exists() or not list(hdir.glob("*")))
    thresholds = {k: ("==", 1) for k in metrics if k.endswith(("_complete", "_0600", "untouched"))}
    thresholds.update(
        {
            "csv_rows_reported": ("==", DOCS),
            "json_rows_reported": ("==", DOCS),
            "ndjson_rows_reported": ("==", DOCS),
            "rss_growth_mb": ("<", RSS_GROWTH_MAX_MB),
            "cancel_mid_fired": ("==", 1),
            "cancel_mid_cancelled": ("==", 1),
            "cancel_mid_seconds": ("<", 10.0),
            "cancel_mid_no_files": ("==", 1),
            "session_usable_after_cancel": ("==", 1),
            "cancel_heavy_cancelled": ("==", 1),
            "cancel_heavy_seconds": ("<", 10.0),
            "cancel_heavy_no_files": ("==", 1),
        }
    )
    record.check(f"mongo_session_export_{via}", metrics, thresholds)


@pytest.mark.timeout(180)
def test_mongo_session_export_late_keys_by_format(opener, mongo_client, dbname, tmp_path, record):
    """El driver amplía columnas por página: NDJSON y JSON conservan la clave tardía, CSV falla."""
    coll = mongo_client[dbname]["mgo_hetero"]
    coll.drop()
    coll.insert_many([{"_id": i, "a": i} for i in range(1500)])
    coll.update_one({"_id": 1400}, {"$set": {"late": "x"}})
    s = opener("direct", tag="hetero")
    out = tmp_path / "hetero"
    out.mkdir()
    metrics: dict[str, float] = {}
    text = "db.mgo_hetero.find().sort({_id: 1})"
    try:
        for fmt in (ExportFormat.NDJSON, ExportFormat.JSON):
            path = out / f"h.{fmt.value}"
            done = s.export(s.plan(text, Scope.ALL), path=path, fmt=fmt).wait(60)
            metrics[f"{fmt.value}_completed"] = int(
                bool(done and done.status is RunStatus.COMPLETED)
            )
            body = path.read_text(encoding="utf-8")
            docs = (
                [json.loads(x) for x in body.splitlines()]
                if fmt is ExportFormat.NDJSON
                else json.loads(body)
            )
            keyed = [i for i, d in enumerate(docs) if "late" in d]
            first = keyed[0] if keyed else -1
            valued = [(d["_id"], d["late"]) for d in docs if d.get("late") is not None]
            metrics[f"{fmt.value}_documents"] = len(docs)
            metrics[f"{fmt.value}_ids_in_order"] = int(
                [d["_id"] for d in docs] == list(range(1500))
            )
            metrics[f"{fmt.value}_late_first_row"] = first
            metrics[f"{fmt.value}_late_in_every_row_from_then_on"] = int(
                first >= 0 and keyed == list(range(first, 1500))
            )
            metrics[f"{fmt.value}_earlier_rows_have_no_late"] = int(
                first > 0 and all("late" not in d for d in docs[:first])
            )
            metrics[f"{fmt.value}_late_value_only_on_id_1400"] = int(valued == [(1400, "x")])
            metrics[f"{fmt.value}_late_key_not_after_its_value"] = int(0 <= first <= 1400)
            metrics[f"{fmt.value}_every_doc_has_a"] = int(all(d["a"] == d["_id"] for d in docs))
        csv_path = out / "h.csv"
        done = s.export(s.plan(text, Scope.ALL), path=csv_path, fmt=ExportFormat.CSV).wait(60)
        metrics["csv_failed"] = int(bool(done and done.status is RunStatus.FAILED))
        metrics["csv_says_new_columns"] = int(bool(done and "columnas nuevas" in done.message))
        metrics["csv_no_file"] = int(not csv_path.exists())
        metrics["csv_no_temp_left"] = int(
            sorted(p.name for p in out.iterdir()) == ["h.json", "h.ndjson"]
        )
    finally:
        coll.drop()
    thresholds: dict[str, tuple[str, float]] = {k: ("==", 1) for k in metrics}
    for fmt in ("ndjson", "json"):
        thresholds[f"{fmt}_documents"] = ("==", 1500)
        thresholds[f"{fmt}_late_first_row"] = (">", 0)
    record.check("mongo_session_export_late_keys", metrics, thresholds)


# ----------------------------------------------------------------------------- EXPLAIN


@pytest.mark.parametrize("via", VIAS)
@pytest.mark.timeout(240)
def test_mongo_session_explain_is_a_read_under_guard(via, opener, mongo_client, dbname, record):
    metrics: dict[str, float] = {}
    s = opener(via, PROD_ENV, PROD, tag="explain")
    forms = {
        "find_chain": "db.big.find({n: 5}).explain('executionStats')",
        "explain_first": "db.small.explain().find({_id: 1})",
        "aggregate": "db.big.aggregate([{$match: {n: 5}}]).explain()",
        "count": "db.small.explain().count()",
        "distinct": "db.small.explain().distinct('v')",
    }
    for name, text in forms.items():
        plan = s.plan(text, Scope.ALL)
        st = plan.statements[0]
        done = s.run(plan).wait(60)
        metrics[f"{name}_allowed_without_confirm"] = int(plan.action.value == "allow")
        metrics[f"{name}_no_write_risk"] = int(
            st.kind is StatementKind.SELECT and Risk.WRITE not in st.risks
        )
        metrics[f"{name}_ok"] = int(bool(done and done.status is RunStatus.COMPLETED))
    stats = rows_of(s, forms["find_chain"])
    metrics["find_has_execution_stats"] = int(bool(stats))
    cols = [e for e in s.m_events if isinstance(e, StatementFinished) and e.result is not None]
    metrics["columns_have_executionStats"] = int(
        "executionStats" in [c.name for c in cols[-1].result.fetch(1).columns] if cols else 0
    )
    # explain con $out: el servidor decide; no debe crear la colección destino
    out = s.plan("db.small.explain().aggregate([{$out: 'mgo_ex_out'}])", Scope.ALL)
    metrics["explain_out_flagged_write"] = int(Risk.WRITE in out.statements[0].risks)
    metrics["explain_out_needs_confirm"] = int(out.needs_confirmation or out.blocked)
    local = opener(via, tag="explainlocal")
    run_text(local, "db.small.explain().aggregate([{$out: 'mgo_ex_out'}])")
    metrics["explain_out_created_nothing"] = int(
        "mgo_ex_out" not in mongo_client[dbname].list_collection_names()
    )
    run_text(local, "db.small.explain().deleteMany({})")
    metrics["explain_delete_did_not_delete"] = int(
        mongo_client[dbname]["small"].count_documents({}) == 10
    )
    record.check(f"mongo_session_explain_{via}", metrics, {k: ("==", 1) for k in metrics})


# ----------------------------------------------------------------------------- contraseñas


@pytest.mark.parametrize("via", VIAS)
@pytest.mark.timeout(240)
def test_mongo_session_wrong_and_rotated_password(via, opener, record):
    ref = SecretRef(f"tdb/mgo-sess-{via}-rot")
    metrics: dict[str, float] = {}
    wrong = "contrasena-incorrecta-xyz"
    events: list[Any] = []
    prompts: list[int] = []
    # contraseña guardada rotada: reprompt una sola vez y sobrescribe el llavero
    store = SecretStore(MemoryKeyring())
    store.set(ref, "contrasena_vieja_rotada")

    def prompt() -> PasswordAnswer:
        prompts.append(1)
        return PasswordAnswer(PASSWORD, remember=True)

    s = opener(via, tag="rot", store=store, password_prompt=prompt, on_event=events.append)
    metrics["ready_after_reprompt"] = int(s.state.value == "ready")
    metrics["prompts_once"] = int(len(prompts) == 1)
    metrics["rejected_events"] = sum(isinstance(e, StoredPasswordRejected) for e in events)
    stored = store.get(ref)
    metrics["stored_replaced"] = int(bool(stored and stored.reveal() == PASSWORD))
    metrics["usable"] = int(rows_of(s, "db.small.countDocuments()") == [(10,)])
    s.close()
    prompts.clear()
    s2 = opener(via, tag="rot", store=store, password_prompt=prompt)
    metrics["second_open_prompts"] = len(prompts)
    metrics["second_open_ready"] = int(s2.state.value == "ready")
    blob = repr(events)
    metrics["old_password_in_events"] = int("contrasena_vieja_rotada" in blob)
    metrics["new_password_in_events"] = int(PASSWORD in blob)
    # el prompt también falla: un solo reintento y error limpio
    store2 = SecretStore(MemoryKeyring())
    store2.set(ref, wrong)
    again: list[int] = []

    def prompt_bad() -> PasswordAnswer:
        again.append(1)
        return PasswordAnswer(wrong + "2", remember=True)

    msg = ""
    try:
        opener(via, tag="rot2", store=store2, password_prompt=prompt_bad)
        failed = 0
    except ConnectFailed as exc:
        failed = 1
        msg = str(exc) + repr(exc.__cause__)
    metrics["retry_failed_cleanly"] = failed
    metrics["retry_prompted_once"] = int(len(again) == 1)
    metrics["wrong_password_in_message"] = int(wrong in msg or wrong + "2" in msg)
    stored2 = store2.get(ref)
    metrics["bad_retry_does_not_overwrite"] = int(bool(stored2 and stored2.reveal() == wrong))
    # sin llavero ni prompt útil: contraseña incorrecta directa
    store3 = SecretStore(MemoryKeyring())
    store3.set(ref, wrong)
    try:
        opener(via, tag="rot3", store=store3)
        direct_failed = 0
        msg3 = ""
    except ConnectFailed as exc:
        direct_failed = 1
        msg3 = str(exc)
    metrics["no_prompt_fails"] = direct_failed
    metrics["no_prompt_leaks_password"] = int(wrong in msg3)
    thresholds = {k: ("==", 1) for k in metrics}
    for zero in (
        "second_open_prompts",
        "old_password_in_events",
        "new_password_in_events",
        "wrong_password_in_message",
        "no_prompt_leaks_password",
    ):
        thresholds[zero] = ("==", 0)
    thresholds["rejected_events"] = ("==", 1)
    record.check(f"mongo_session_password_{via}", metrics, thresholds)


# ----------------------------------------------------------------------------- esquema


@pytest.mark.parametrize("via", VIAS)
@pytest.mark.timeout(240)
def test_mongo_session_schema_snapshot_and_describe(via, opener, dbname, record):
    s = opener(via, tag="schema")
    snap = s.schema_snapshot()
    tables = {t.name: t for t in snap.tables}
    typed = tables.get("typed")
    cols = {c.name: c for c in typed.columns} if typed else {}
    idx = {i.name: i for i in typed.indexes} if typed else {}
    desc = {c.name: c.type_name for c in s.describe("typed")}
    listed = s.list_tables()
    record.check(
        f"mongo_session_schema_{via}",
        {
            "engine_mongodb": int(snap.engine.value == "mongodb"),
            "database": int(snap.database == dbname),
            "tables_exact": int(set(tables) == {"big", "small", "typed", "empty"}),
            "view_excluded": int("vista" not in tables and "vista" not in listed),
            "typed_primary_key": int(bool(typed and typed.primary_key == ("_id",))),
            "typed_id_first": int(bool(typed and typed.columns[0].name == "_id")),
            "typed_unique_index": int("a_u" in idx and idx["a_u"].columns == ("a",)),
            "typed_unique_flag": int("a_u" in idx and idx["a_u"].unique),
            "typed_nullable_sparse": int(bool(cols.get("c") and cols["c"].nullable)),
            "typed_required_not_nullable": int(bool(cols.get("a") and not cols["a"].nullable)),
            "typed_mixed_type": int("int" in desc.get("b", "") and "string" in desc.get("b", "")),
            "typed_nested_type": int(desc.get("c") == "object" and desc.get("e") == "array"),
            "empty_listed_only_id": int(
                bool(tables.get("empty") and [c.name for c in tables["empty"].columns] == ["_id"])
            ),
            "list_tables_exact": int(listed == ["big", "empty", "small", "typed"]),
            "database_listed": int(dbname in s.list_databases()),
            "describe_missing_fails": int(_raises(lambda: s.describe("no_existe"))),
        },
        {
            k: ("==", 1)
            for k in (
                "engine_mongodb",
                "database",
                "tables_exact",
                "view_excluded",
                "typed_primary_key",
                "typed_id_first",
                "typed_unique_index",
                "typed_unique_flag",
                "typed_nullable_sparse",
                "typed_required_not_nullable",
                "typed_mixed_type",
                "typed_nested_type",
                "empty_listed_only_id",
                "list_tables_exact",
                "database_listed",
                "describe_missing_fails",
            )
        },
    )


def _raises(fn: Any) -> bool:
    try:
        fn()
    except Exception:  # noqa: BLE001
        return True
    return False


# ----------------------------------------------------------------------------- cancelación


@pytest.mark.parametrize("via", VIAS)
@pytest.mark.timeout(120)
def test_mongo_session_cancels_a_heavy_aggregate(via, opener, mongo_client, dbname, record):
    s = opener(via, tag="cancel")
    handle = s.run(s.plan(HEAVY, Scope.ALL))
    deadline = time.monotonic() + 15
    while not heavy_active(mongo_client, dbname) and time.monotonic() < deadline:
        time.sleep(0.1)
    visible = int(heavy_active(mongo_client, dbname) > 0)
    time.sleep(2.0)
    t0 = time.monotonic()
    handle.cancel()
    done = handle.wait(30)
    seconds = round(time.monotonic() - t0, 2)
    gone = 0
    for _ in range(50):
        if not heavy_active(mongo_client, dbname):
            gone = 1
            break
        time.sleep(0.1)
    reuse = rows_of(s, "db.small.countDocuments()")
    record.check(
        f"mongo_session_cancel_aggregate_{via}",
        {
            "visible_before_cancel": visible,
            "status_cancelled": int(bool(done and done.status is RunStatus.CANCELLED)),
            "seconds_after_cancel": seconds,
            "gone_from_server": gone,
            "session_ready": int(s.state.value == "ready"),
            "session_reusable": int(reuse == [(10,)]),
        },
        {
            "visible_before_cancel": ("==", 1),
            "status_cancelled": ("==", 1),
            "seconds_after_cancel": ("<", 5.0),
            "gone_from_server": ("==", 1),
            "session_ready": ("==", 1),
            "session_reusable": ("==", 1),
        },
    )

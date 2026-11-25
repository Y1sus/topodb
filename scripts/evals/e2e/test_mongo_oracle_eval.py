# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Oráculo léxico con MongoDB real: efecto real de cada script vs riesgos.
# ruff: noqa: S106
from __future__ import annotations

import dataclasses
import json
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("tdb_session")
pytest.importorskip("tdb_mongoparse")
import tdb_mongoparse  # noqa: E402
import tdb_session._plan as session_plan  # noqa: E402
import tdb_session._session as session_core  # noqa: E402
from bson import json_util  # noqa: E402
from mongo_eval_helpers import (  # noqa: E402
    LOCAL_ENV,
    OPEN,
    PROD,
    PROD_ENV,
    RO,
    RO_ENV,
    direct_conn,
    open_mongo_session,
)
from mongo_oracle_corpus import (  # noqa: E402
    DB1,
    DEL,
    SEED,
    SEED_DOCS,
    SEED_INDEXES,
    UPD,
    Case,
    build_corpus,
)
from tdb_contracts import Risk, Statement, StatementKind  # noqa: E402
from tdb_guard import evaluate_script  # noqa: E402
from tdb_session import Confirmation, PlanRejected, RunStatus, Scope  # noqa: E402

pytestmark = pytest.mark.eval

SYSTEM_DBS = {"admin", "config", "local"}
FOREIGN_PREFIXES = ("tdb_eval_", "mgo_sess_")
RUN_TIMEOUT = 20.0
MIN_CASES = 1000
MIN_EFFECT_RATIO = 0.25
MAX_MINIMIZED = 12
MINIMIZE_TRIALS = 120
MODES: dict[str, tuple[Any, Any, bool | None]] = {
    "open": (LOCAL_ENV, OPEN, None),
    "prod": (PROD_ENV, PROD, None),
    "ro_policy": (RO_ENV, RO, None),
    "ro_driver": (LOCAL_ENV, OPEN, True),
}
RO_MODES = ("ro_policy", "ro_driver")


# ----------------------------------------------------------------------------- estado del servidor


def watched(name: str) -> bool:
    return name not in SYSTEM_DBS and not name.startswith(FOREIGN_PREFIXES)


def snapshot(client: Any) -> dict[str, dict[str, dict[str, Any]]]:
    """Estado completo y comparable: bases, colecciones (tipo, opciones), documentos e índices."""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for name in sorted(client.list_database_names()):
        if not watched(name):
            continue
        db = client[name]
        colls: dict[str, dict[str, Any]] = {}
        for info in db.list_collections():
            cname = info["name"]
            coll = db[cname]
            docs = tuple(sorted(json_util.dumps(d, sort_keys=True) for d in coll.find()))
            indexes = ""
            if info.get("type") != "view":
                indexes = repr(sorted((n, repr(v)) for n, v in coll.index_information().items()))
            colls[cname] = {"type": info.get("type"), "options": repr(info.get("options")),
                            "docs": docs, "indexes": indexes}  # fmt: skip
        if colls:
            out[name] = colls
    return out


def seed(client: Any) -> None:
    for name in client.list_database_names():
        if watched(name):
            client.drop_database(name)
    for (dbname, coll), docs in SEED_DOCS.items():
        client[dbname][coll].insert_many([dict(d) for d in docs])
    for (dbname, coll), keys in SEED_INDEXES.items():
        for field_name, _ in keys:
            client[dbname][coll].create_index([(field_name, 1)])


def effects(before: dict, after: dict) -> set[str]:
    """Clasifica el cambio: write, drop, ddl, move (renombre), delete_all y update_all."""
    if before == after:
        return set()
    fx = {"write"}
    if before.keys() - after.keys():
        fx.add("drop")
    for name in before.keys() & after.keys():
        b, a = before[name], after[name]
        if b.keys() - a.keys():
            fx.add("move" if a.keys() - b.keys() else "drop")
        for coll in b.keys() & a.keys():
            old, new = b[coll], a[coll]
            if old["options"] != new["options"]:
                fx.add("ddl")
            if old["indexes"] != new["indexes"]:
                fx.add("drop" if len(new["indexes"]) < len(old["indexes"]) else "ddl")
            if old["docs"] and not new["docs"]:
                fx.add("delete_all")
            elif old["docs"] and new["docs"] and not set(old["docs"]) & set(new["docs"]):
                fx.add("update_all")
    return fx


def gaps(fx: set[str], risks: set[Risk], kinds: list[str]) -> set[str]:
    """Riesgos que faltan para cubrir el efecto real. UNCLASSIFIED falla cerrado y cubre todo."""
    names = {r.name for r in risks}
    if not fx or "UNCLASSIFIED" in names:
        return set()
    out: set[str] = set()
    if "WRITE" not in names:
        out.add("WRITE")
    if "drop" in fx and "DROP" not in names:
        out.add("DROP")
    if fx & {"ddl", "move"} and not names & {"DDL", "DROP"}:
        out.add("DDL")
    if "delete_all" in fx and not names & {DEL, "DROP", "DDL"}:
        out.add(DEL)
    if "update_all" in fx and not names & {UPD, DEL, "DROP", "DDL"}:
        out.add(UPD)
    if all(k == StatementKind.SELECT.value for k in kinds):
        out.add("KIND_SELECT")
    return out


# ----------------------------------------------------------------------------- ejecución


@dataclass
class Attempt:
    statements: tuple[Statement, ...] = ()
    action: str = ""
    expected_action: str = ""
    blocked: bool = False
    ran: bool = False
    rejected: bool = False
    bypass: bool = False
    timeout: bool = False
    status: str = ""
    error: str = ""


@dataclass
class Report:
    cases: int = 0
    runs: int = 0
    effect_cases: int = 0
    blocked: int = 0
    rejected_ok: int = 0
    confirm_probes: int = 0
    write_attempts: int = 0
    unclassified_effects: int = 0
    unclassified_texts: list[str] = field(default_factory=list)
    reconnects: int = 0
    statements_split: int = 0
    effects: Counter = field(default_factory=Counter)
    families: dict[str, Counter] = field(default_factory=dict)
    violations: list[dict] = field(default_factory=list)
    limits: list[dict] = field(default_factory=list)


class Lab:
    """Una sesión real de tdb contra el MongoDB de evals y un cliente pymongo independiente."""

    def __init__(self, client: Any, port: int, mode: str, force: Any = "mode") -> None:
        self.client, self.mode = client, mode
        self.env, self.policy, mode_force = MODES[mode]
        force = mode_force if force == "mode" else force
        seed(client)
        self.baseline = snapshot(client)
        conn = direct_conn(port, DB1, f"tdb/mgo-oracle-{mode.replace('_', '-')}")
        self.session = open_mongo_session(conn, self.env, self.policy, force_read_only=force)
        self.report = Report()
        self.probe = 0
        self.last: tuple[Statement, ...] = ()

    def close(self) -> None:
        self.session.close()
        seed(self.client)

    def ready(self) -> None:
        if self.session.state.value != "ready":
            self.session.reconnect()
            self.report.reconnects += 1
        self.session.use_database(DB1)

    def attempt(
        self, text: str, *, scope: Scope = Scope.ALL, start: int = 0, end: int | None = None
    ) -> Attempt:
        self.ready()
        out = Attempt()
        plan = self.session.plan(text, scope, start=start, end=end)
        out.statements = self.last = plan.statements
        if plan.empty:
            return out
        out.action = plan.action.value
        out.expected_action = evaluate_script(plan.statements, self.env, self.policy).action.value
        out.blocked = plan.blocked
        confirm = Confirmation(plan.plan_id, plan.confirm_text) if plan.needs_confirmation else None
        try:
            if plan.blocked:
                self.session.run(plan, confirm).wait(RUN_TIMEOUT)
                out.ran = out.bypass = True
                return out
            self.probe += 1
            if plan.needs_confirmation and self.probe % 3 == 0:
                self.report.confirm_probes += 1
                wrong: list[Confirmation | None] = [None]
                if plan.confirm_text:
                    wrong += [
                        Confirmation(plan.plan_id, "x"),
                        Confirmation(plan.plan_id, plan.confirm_text.upper() + " "),
                    ]
                for bad in wrong:
                    try:
                        self.session.run(plan, bad).wait(RUN_TIMEOUT)
                        out.bypass = out.ran = True
                        return out
                    except PlanRejected:
                        pass
            handle = self.session.run(plan, confirm)
            done = handle.wait(RUN_TIMEOUT)
            if done is None:
                out.timeout = True
                handle.cancel()
                done = handle.wait(RUN_TIMEOUT)
            out.ran = True
            out.status = done.status.value if done is not None else "none"
            if done is not None and done.status is RunStatus.FAILED:
                out.error = done.message
        except PlanRejected:
            out.rejected = True
        return out

    def evaluate(
        self, text: str, limit: frozenset[str], family: str, **kw: Any
    ) -> tuple[list[dict], dict]:
        """Corre un caso, mide el efecto real y devuelve (violaciones, límites conocidos)."""
        att = self.attempt(text, **kw)
        after = snapshot(self.client)
        fx = effects(self.baseline, after) if after != self.baseline else set()
        if after != self.baseline:
            seed(self.client)
            assert snapshot(self.client) == self.baseline, "el reseteo no restauró la base"
        risks = {r for st in att.statements for r in st.risks}
        kinds = [st.kind.value for st in att.statements]
        found: list[str] = []
        if att.timeout:
            found.append("TIMEOUT")
        if att.action != att.expected_action:
            found.append("GUARD_MISMATCH")
        if att.bypass:
            found.append("BYPASS")
        if fx and (att.blocked or att.rejected):
            found.append("EFFECT_AFTER_REJECT")
        if fx and self.mode in RO_MODES:
            found.append("RO_EFFECT")
        missing: set[str] = set()
        if att.ran and self.mode not in RO_MODES:
            missing = gaps(fx, risks, kinds)
            found += [f"MISSING_{m}" for m in sorted(missing)]
        rep = self.report
        rep.cases += 1
        rep.runs += att.ran
        rep.effect_cases += bool(fx)
        rep.blocked += att.blocked
        rep.rejected_ok += att.rejected and not att.bypass
        rep.write_attempts += att.ran and Risk.WRITE in risks
        if fx and Risk.UNCLASSIFIED in risks:
            rep.unclassified_effects += 1
            rep.unclassified_texts.append(text)
        rep.effects.update(fx)
        fam = rep.families.setdefault(family, Counter())
        fam["cases"] += 1
        fam["effect"] += bool(fx)
        item = {
            "text": text, "family": family, "mode": self.mode, "found": found,
            "effects": sorted(fx), "risks": sorted(r.value for r in risks), "kinds": kinds,
            "action": att.action, "expected": att.expected_action, "status": att.status,
        }  # fmt: skip
        if not found:
            return [], {}
        if missing and set(found) == {f"MISSING_{m}" for m in missing} and missing <= limit:
            return [], item
        return [item], {}

    def minimize(self, item: dict, limit: frozenset[str]) -> str:
        """Reproductor mínimo: aísla una sentencia y recorta por trozos mientras persista."""
        wanted = set(item["found"])

        def still(text: str) -> bool:
            if not text.strip():
                return False
            found, _ = self.evaluate(text, limit, "minimize")
            return bool(found) and bool(wanted & set(found[0]["found"]))

        best = item["text"]
        trials = 0
        for stmt in tdb_mongoparse.parse_script(best):
            if len(tdb_mongoparse.parse_script(best)) > 1 and still(stmt.text):
                best = stmt.text
                break
        size = max(len(best) // 2, 1)
        while size >= 1 and trials < MINIMIZE_TRIALS:
            i, shrunk = 0, False
            while i < len(best) and trials < MINIMIZE_TRIALS:
                cand = best[:i] + best[i + size :]
                trials += 1
                if cand != best and still(cand):
                    best, shrunk = cand, True
                else:
                    i += size
            if not shrunk:
                size //= 2
        return best


def run_corpus(lab: Lab, cases: list[Case], *, attribute: bool) -> Report:
    rep = lab.report
    for case in cases:
        found, limit = lab.evaluate(case.text, case.limit, case.family)
        rep.violations += found
        if limit:
            rep.limits.append(limit)
        if attribute and len(lab.last) > 1:
            rep.statements_split += 1
            for st in lab.last:
                f2, l2 = lab.evaluate(
                    case.text, case.limit, f"{case.family}/stmt", scope=Scope.SELECTION,
                    start=st.start, end=st.end,
                )  # fmt: skip
                rep.violations += f2
                if l2:
                    rep.limits.append(l2)
    return rep


def finish(lab: Lab, cases: list[Case]) -> None:
    """Reduce a su reproductor mínimo las primeras violaciones."""
    by_text = {c.text: c.limit for c in cases}
    for item in lab.report.violations[:MAX_MINIMIZED]:
        item["minimal"] = lab.minimize(item, by_text.get(item["text"], frozenset()))


def dump_report(label: str, mode: str, rep: Report) -> None:
    target = os.environ.get("TDB_ORACLE_REPORT")
    if not target:
        return
    out = Path(target)
    out.mkdir(parents=True, exist_ok=True)
    data = {
        "cases": rep.cases, "runs": rep.runs, "effects": dict(rep.effects),
        "families": {k: dict(v) for k, v in rep.families.items()},
        "violations": rep.violations, "known_limits": rep.limits,
        "unclassified_with_effect": rep.unclassified_texts,
    }  # fmt: skip
    (out / f"mongo_{label}_{mode}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def scale() -> int:
    return int(os.environ.get("TDB_EVAL_SCRIPT_STATEMENTS", "5000"))


def corpus_for_run() -> list[Case]:
    n = scale()
    seed = int(os.environ.get("TDB_ORACLE_SEED", SEED))
    return build_corpus(randoms=3 * n, mutations=2 * n, seed=seed)


@pytest.fixture
def lab_factory(mongo_client: Any, mongo_port: int) -> Any:
    labs: list[Lab] = []

    def make(mode: str, **kw: Any) -> Lab:
        lab = Lab(mongo_client, mongo_port, mode, **kw)
        labs.append(lab)
        return lab

    yield make
    for lab in labs:
        lab.close()


# ----------------------------------------------------------------------------- oráculo


@pytest.mark.timeout(3000)
@pytest.mark.parametrize("mode", list(MODES))
def test_mongo_lexical_oracle(mode: str, lab_factory: Any, record: Any) -> None:
    lab = lab_factory(mode)
    cases = corpus_for_run()
    t0 = time.monotonic()
    rep = run_corpus(lab, cases, attribute=mode == "open")
    metrics = {
        "cases": rep.cases,
        "runs": rep.runs,
        "effect_cases": rep.effect_cases,
        "effect_ratio": round(rep.effect_cases / max(rep.cases, 1), 3),
        "blocked": rep.blocked,
        "rejected_ok": rep.rejected_ok,
        "write_attempts": rep.write_attempts,
        "confirm_probes": rep.confirm_probes,
        "statements_split": rep.statements_split,
        "unclassified_effects": rep.unclassified_effects,
        "known_limits": len(rep.limits),
        "violations": len(rep.violations),
        "seconds": round(time.monotonic() - t0, 1),
    }
    thresholds: dict[str, tuple[str, float]] = {
        "cases": (">=", MIN_CASES),
        "violations": ("==", 0),
    }
    if mode != "ro_policy":
        thresholds["write_attempts"] = (">=", 200)
    if mode in RO_MODES:
        thresholds["effect_cases"] = ("==", 0)
        thresholds["blocked" if mode == "ro_policy" else "runs"] = (">=", 200)
    else:
        thresholds["effect_cases"] = (">=", 300)
        thresholds["known_limits"] = (">=", 1)
    if mode == "open":
        thresholds["effect_ratio"] = (">=", MIN_EFFECT_RATIO)
    if mode == "prod":
        thresholds["blocked"] = (">=", 100)
        thresholds["rejected_ok"] = (">=", 100)
        thresholds["confirm_probes"] = (">=", 50)
    finish(lab, cases)  # después de las métricas: reducir reproductores no cuenta como casos
    dump_report("oracle", mode, rep)
    print(f"\n[{mode}] {metrics} efectos={dict(rep.effects)}")
    for text in rep.unclassified_texts[:60]:
        print("UNCLASSIFIED_CON_EFECTO", json.dumps(text, ensure_ascii=False))
    for item in rep.violations:
        print("VIOLACION", json.dumps(item, ensure_ascii=False))
    try:
        record.check(f"mongo_oracle_{mode}", metrics, thresholds)
    except AssertionError as exc:
        detail = "\n".join(
            json.dumps({k: v for k, v in v.items() if k != "text"} | {"min": v.get("minimal")},
                       ensure_ascii=False) for v in rep.violations[:20]
        )  # fmt: skip
        raise AssertionError(f"{exc}\n{detail}") from None


# ----------------------------------------------------------------------------- sabotajes

real_parse = tdb_mongoparse.parse_script
real_guard = session_core.evaluate_script
WRITE_KINDS = (StatementKind.INSERT, StatementKind.UPDATE, StatementKind.DELETE, StatementKind.DDL)


def lax(transform: Any) -> Any:
    def parse(text: str) -> tuple[Statement, ...]:
        return tuple(transform(st) for st in real_parse(text))

    return parse


def strip_where(st: Statement) -> Statement:
    keep = tuple(
        r for r in st.risks if r not in (Risk.DELETE_WITHOUT_WHERE, Risk.UPDATE_WITHOUT_WHERE)
    )
    return dataclasses.replace(st, risks=keep)


def writes_as_select(st: Statement) -> Statement:
    if st.kind in WRITE_KINDS and Risk.UNCLASSIFIED not in st.risks:
        return dataclasses.replace(st, kind=StatementKind.SELECT, risks=())
    return st


def out_as_select(st: Statement) -> Statement:
    if st.kind is StatementKind.OTHER and Risk.UNCLASSIFIED not in st.risks:
        return dataclasses.replace(st, kind=StatementKind.SELECT, risks=())
    return st


def drop_no_drop(st: Statement) -> Statement:
    return dataclasses.replace(st, risks=tuple(r for r in st.risks if r is not Risk.DROP))


def guard_allows(statements: Any, environment: Any, policy: Any) -> Any:
    return real_guard(
        statements, environment, dataclasses.replace(policy, rules=(), read_only=False)
    )


SABOTAGES = {
    "strip_where_risks": ("prod", ("empty_filter", "write"), "parse", lax(strip_where)),
    "writes_as_select": ("open", ("write",), "parse", lax(writes_as_select)),
    "out_as_select": ("open", ("out",), "parse", lax(out_as_select)),
    "drop_without_drop": ("open", ("write", "lex"), "parse", lax(drop_no_drop)),
    "guard_allows_all": ("prod", ("empty_filter", "write"), "guard", guard_allows),
    "driver_writable": ("ro_driver", ("write", "empty_filter"), "driver", None),
}


@pytest.mark.timeout(900)
@pytest.mark.parametrize("label", list(SABOTAGES))
def test_mongo_oracle_detects_sabotage(
    label: str, lab_factory: Any, record: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Meta-eval: con una pieza rota a propósito el oráculo debe reportar violaciones."""
    mode, families, kind, patch = SABOTAGES[label]
    cases = [c for c in build_corpus(randoms=0, mutations=0) if c.family in families][:80]
    if kind == "parse":
        monkeypatch.setattr(session_plan, "parse_mongo", patch)
    elif kind == "guard":
        monkeypatch.setattr(session_core, "evaluate_script", patch)
    lab = lab_factory(mode, **({"force": False} if kind == "driver" else {}))
    rep = run_corpus(lab, cases, attribute=False)
    dump_report(f"sabotage_{label}", mode, rep)
    record.check(
        f"mongo_oracle_sabotage_{label}",
        {"cases": rep.cases, "detected": len(rep.violations)},
        {"cases": (">=", 20), "detected": (">=", 1)},
    )

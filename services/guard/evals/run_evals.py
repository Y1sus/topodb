# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval del guard: matriz exhaustiva contra un oráculo independiente, propiedades y scripts.
# ruff: noqa: S311
from __future__ import annotations

import json
import random
import sys
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))

from tdb_contracts import (  # noqa: E402
    SCHEMA_VERSION,
    Action,
    Environment,
    Policy,
    Risk,
    Statement,
    StatementKind,
)
from tdb_guard import evaluate, evaluate_script  # noqa: E402

THRESHOLD = 1.0
SEED = 20260202
GENERATED_POLICIES = 36
PROPERTY_CASES = 5000
SCRIPT_CASES = 300

ACTIONS = list(Action)
RISKS = list(Risk)
KINDS = list(StatementKind)
SUBSETS = [c for n in range(len(RISKS) + 1) for c in combinations(RISKS, n)]

# Oráculo: tabla explícita con enteros (0 allow, 1 confirm, 2 typing, 3 block) y cadenas.
RANK = {"allow": 0, "confirm": 1, "confirm_typing_name": 2, "block": 3}
DESTRUCTIVE = {"delete_without_where", "update_without_where", "drop", "truncate"}
PURE_READ = {"select_without_where_or_limit"}


def oracle(kind: str, risks: set[str], read_only: bool, rules: dict[str, str]) -> int:
    nums = {name: RANK[action] for name, action in rules.items()}
    if read_only and (kind != "select" or not risks <= PURE_READ):
        return 3
    votes = [0]
    for risk in risks:
        if risk == "unclassified":
            votes.append(max([1, *nums.values()]))
            votes.append(nums.get("unclassified", 0))
            if read_only:
                votes.append(3)
        elif risk in DESTRUCTIVE:
            votes.append(nums.get(risk, 1))
        else:
            votes.append(nums.get(risk, 0))
    return max(votes)


def _policy(name: str, read_only: bool, rules: dict[Risk, Action]) -> Policy:
    return Policy(name, read_only, tuple(rules.items()))


def _env(policy: Policy, name: str = "production") -> Environment:
    return Environment(name=name, color="red", policy=policy.name)


def _random_rules(rng: random.Random) -> dict[Risk, Action]:
    return {r: rng.choice(ACTIONS) for r in RISKS if rng.random() < 0.5}


def policy_set() -> list[Policy]:
    prod = {
        Risk.DELETE_WITHOUT_WHERE: Action.BLOCK,
        Risk.UPDATE_WITHOUT_WHERE: Action.BLOCK,
        Risk.DROP: Action.BLOCK,
        Risk.TRUNCATE: Action.BLOCK,
        Risk.DDL: Action.CONFIRM_TYPING_NAME,
        Risk.SELECT_WITHOUT_WHERE_OR_LIMIT: Action.CONFIRM,
    }
    fixed = [
        {},
        {Risk.DELETE_WITHOUT_WHERE: Action.CONFIRM},
        {Risk.DROP: Action.CONFIRM, Risk.DDL: Action.CONFIRM},
        prod,
    ]
    rng = random.Random(SEED)
    rules = fixed + [_random_rules(rng) for _ in range(GENERATED_POLICIES)]
    return [_policy(f"p{i}", ro, r) for i, r in enumerate(rules) for ro in (False, True)]


def _case_ok(statement: Statement, policy: Policy) -> bool:
    expected = oracle(
        statement.kind.value,
        {r.value for r in statement.risks},
        policy.read_only,
        {r.value: a.value for r, a in policy.rules},
    )
    d = evaluate(statement, _env(policy), policy)
    return (
        d.action.rank == expected
        and set(d.risks) == set(statement.risks)
        and (d.confirm_text == "production") == (d.action is Action.CONFIRM_TYPING_NAME)
        and bool(d.reason)
    )


def run_matrix() -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    statements = [
        (Statement("x", kind, risks=risks), kind, risks) for kind in KINDS for risks in SUBSETS
    ]
    for policy in policy_set():
        for statement, kind, risks in statements:
            ok = _case_ok(statement, policy)
            name = "" if ok else f"matriz/{policy.name}/ro={policy.read_only}/{kind.value}/{risks}"
            out.append((name, ok))
    return out


def _act(kind: StatementKind, risks: tuple[Risk, ...], policy: Policy) -> Action:
    return evaluate(Statement("x", kind, risks=risks), _env(policy), policy).action


def _random_statement(rng: random.Random) -> tuple[StatementKind, tuple[Risk, ...]]:
    risks = tuple(r for r in RISKS if rng.random() < 0.3)
    return rng.choice(KINDS), risks


def _property_case(rng: random.Random) -> bool:
    kind, risks = _random_statement(rng)
    rules = _random_rules(rng)
    read_only = rng.random() < 0.4
    policy = _policy("prop", read_only, rules)
    action = _act(kind, risks, policy)
    ok = True
    # Más riesgos nunca bajan la acción.
    extra = rng.choice(RISKS)
    ok &= _act(kind, tuple({*risks, extra}), policy) >= action
    # Endurecer una regla (a una acción >= piso) nunca baja la acción.
    risk = rng.choice(RISKS)
    floor = rules.get(risk, Action.CONFIRM if risk.value in DESTRUCTIVE else Action.ALLOW)
    harder = rng.choice([a for a in ACTIONS if a >= floor])
    ok &= _act(kind, risks, _policy("prop", read_only, {**rules, risk: harder})) >= action
    # UNCLASSIFIED nunca es ALLOW, ni con regla explícita allow.
    ok &= _act(kind, tuple({*risks, Risk.UNCLASSIFIED}), policy) >= Action.CONFIRM
    ok &= (
        _act(
            kind,
            (Risk.UNCLASSIFIED,),
            _policy("prop", read_only, {**rules, Risk.UNCLASSIFIED: Action.ALLOW}),
        )
        >= Action.CONFIRM
    )
    # read_only: solo pasa lectura pura.
    if read_only and action is not Action.BLOCK:
        ok &= kind is StatementKind.SELECT and set(risks) <= {Risk.SELECT_WITHOUT_WHERE_OR_LIMIT}
    # Destructivo sin regla nunca es ALLOW.
    for r in risks:
        if r.value in DESTRUCTIVE and r not in rules:
            ok &= action >= Action.CONFIRM
    return bool(ok)


def run_properties() -> list[tuple[str, bool]]:
    rng = random.Random(SEED + 1)
    return [(f"propiedad/{i}", _property_case(rng)) for i in range(PROPERTY_CASES)]


def _script_case(rng: random.Random) -> bool:
    policy = _policy("scr", rng.random() < 0.3, _random_rules(rng))
    statements = [
        Statement("x", *(_random_statement(rng)[:1]), risks=_random_statement(rng)[1])
        for _ in range(rng.randint(0, 8))
    ]
    result = evaluate_script(statements, _env(policy), policy)
    singles = [evaluate(s, _env(policy), policy) for s in statements]
    expected = max((d.action for d in singles), default=Action.ALLOW)
    return (
        result.action is expected
        and result.decisions == tuple(singles)
        and (bool(statements) or result.action is Action.ALLOW)
    )


def run_scripts() -> list[tuple[str, bool]]:
    rng = random.Random(SEED + 2)
    return [(f"script/{i}", _script_case(rng)) for i in range(SCRIPT_CASES)]


def _safe(fn: Any) -> list[tuple[str, bool]]:
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        return [(f"{fn.__name__}/excepcion/{type(exc).__name__}", False)]


def summarize(cases: list[tuple[str, bool]]) -> dict[str, Any]:
    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "schema_version": SCHEMA_VERSION,
        "total": len(cases),
        "passed": passed,
        "rate": passed / len(cases) if cases else 0.0,
        "threshold": THRESHOLD,
        "failed": [name for name, ok in cases if not ok],
    }


def run() -> dict[str, Any]:
    return summarize(_safe(run_matrix) + _safe(run_properties) + _safe(run_scripts))


def main() -> int:
    report = run()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(f"guard evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())

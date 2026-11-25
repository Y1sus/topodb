# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Utilidades de prueba del guard: políticas del PLAN, constructores y subconjuntos de riesgos.
from __future__ import annotations

from itertools import combinations

from tdb_contracts import Action, Environment, Policy, Risk, Statement, StatementKind

A = Action
R = Risk
K = StatementKind

PRODUCTION = Policy(
    "production",
    False,
    (
        (R.DELETE_WITHOUT_WHERE, A.BLOCK),
        (R.UPDATE_WITHOUT_WHERE, A.BLOCK),
        (R.DROP, A.BLOCK),
        (R.TRUNCATE, A.BLOCK),
        (R.DDL, A.CONFIRM_TYPING_NAME),
        (R.SELECT_WITHOUT_WHERE_OR_LIMIT, A.CONFIRM),
    ),
)
LOCAL = Policy("local", False, ((R.DELETE_WITHOUT_WHERE, A.CONFIRM),))
EMPTY = Policy("empty")
READ_ONLY_EMPTY = Policy("ro", True)
READ_ONLY_PROD = Policy("ro", True, PRODUCTION.rules)

DESTRUCTIVE = (R.DELETE_WITHOUT_WHERE, R.UPDATE_WITHOUT_WHERE, R.DROP, R.TRUNCATE)
NON_DESTRUCTIVE = (R.DDL, R.WRITE, R.SELECT_WITHOUT_WHERE_OR_LIMIT)
REPRESENTATIVE = (EMPTY, LOCAL, PRODUCTION, READ_ONLY_EMPTY, READ_ONLY_PROD)


def env_for(policy: Policy, name: str = "production") -> Environment:
    return Environment(name=name, color="red", policy=policy.name)


def stmt(kind: StatementKind = K.OTHER, *risks: Risk, text: str = "x") -> Statement:
    return Statement(text=text, kind=kind, risks=tuple(risks))


def all_subsets() -> list[tuple[Risk, ...]]:
    items = list(Risk)
    return [c for n in range(len(items) + 1) for c in combinations(items, n)]

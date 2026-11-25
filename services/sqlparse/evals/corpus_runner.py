# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Carga y evalúa el corpus etiquetado a mano (evals/corpus/*.toml) contra parse_script.
from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from tdb_contracts import Engine
from tdb_sqlparse import parse_script

CORPUS_DIR = Path(__file__).parent / "corpus"
ENGINES = {
    "all": [Engine.MYSQL, Engine.MARIADB, Engine.POSTGRESQL],
    "my": [Engine.MYSQL, Engine.MARIADB],
    "pg": [Engine.POSTGRESQL],
    "mysql": [Engine.MYSQL],
    "mariadb": [Engine.MARIADB],
    "postgresql": [Engine.POSTGRESQL],
}


def corpus_files() -> list[Path]:
    return sorted(CORPUS_DIR.glob("*.toml"))


def load(path: Path) -> list[dict[str, Any]]:
    with path.open("rb") as fh:
        return tomllib.load(fh)["case"]


def parse_expect(spec: str) -> tuple[str, frozenset[str], tuple[str, ...] | None]:
    head, _, tables = spec.partition("|")
    kind, _, risks = head.partition(":")
    names = tuple(sorted(tables.split())) if "|" in spec else None
    return kind.strip(), frozenset(risks.split()), names


def check_case(case: dict[str, Any], engine: Engine) -> str | None:
    """None si el caso pasa; si no, descripción del desacuerdo."""
    stmts = parse_script(case["sql"], engine)
    want = [parse_expect(x) for x in case["x"]]
    if len(stmts) != len(want):
        return f"{len(stmts)} sentencias, se esperaban {len(want)}"
    texts = case.get("t")
    for i, (s, (kind, risks, tables)) in enumerate(zip(stmts, want, strict=True)):
        got = (s.kind.value, frozenset(r.value for r in s.risks))
        if got != (kind, risks):
            return f"#{i}: {got[0]} {sorted(got[1])} != {kind} {sorted(risks)}"
        if tables is not None and s.tables != tables:
            return f"#{i}: tablas {s.tables} != {tables}"
        if texts is not None and s.text != texts[i]:
            return f"#{i}: texto {s.text!r} != {texts[i]!r}"
        if s.text != case["sql"][s.start : s.end]:
            return f"#{i}: text != sql[start:end]"
    return None


def run_file(path: Path) -> list[tuple[str, bool]]:
    results: list[tuple[str, bool]] = []
    for idx, case in enumerate(load(path)):
        for engine in ENGINES[case["e"]]:
            problem = check_case(case, engine)
            label = f"{path.stem}#{idx}/{engine.value}: {case['sql'][:50]!r}"
            results.append((label + (f" -> {problem}" if problem else ""), problem is None))
    return results

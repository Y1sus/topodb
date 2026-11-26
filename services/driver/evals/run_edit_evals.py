# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de driver (P5): el SQL de edición con nombres y valores hostiles re-parsea exacto.
# ruff: noqa: S311
from __future__ import annotations

import json
import random
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))

from tdb_contracts import ChangeSet, EditKind, Engine, RowChange  # noqa: E402
from tdb_driver import render_changes  # noqa: E402
from tdb_driver.edits import sql_step  # noqa: E402

THRESHOLD = 1.0
SEED = 20260726
CASES = 150
DIALECTS = {Engine.MYSQL: "mysql", Engine.POSTGRESQL: "postgres"}
NAME_TOKENS = [
    "`",
    '"',
    "'",
    ";",
    "\\",
    "--",
    "/*",
    "#",
    "%",
    "%s",
    "(",
    " ",
    "ñ",
    "日本",
    "😀",
    "a",
    "Z9",
]
VALUE_TOKENS = [*NAME_TOKENS, "\n", "\t", "DROP TABLE x", "'; DROP TABLE x; --", "$$", "%%"]
KINDS = (EditKind.UPDATE, EditKind.INSERT, EditKind.DELETE)
STMT = {EditKind.UPDATE: exp.Update, EditKind.INSERT: exp.Insert, EditKind.DELETE: exp.Delete}


def _text(rng: random.Random, tokens: list[str], *, backslash: bool) -> str:
    pool = tokens if backslash else [t for t in tokens if "\\" not in t]
    return "".join(rng.choice(pool) for _ in range(rng.randint(1, 5)))[:100] or "a"


def _names(rng: random.Random, n: int) -> list[str]:
    out: list[str] = []
    while len(out) < n:
        name = _text(rng, NAME_TOKENS, backslash=True)
        if name not in out:
            out.append(name)
    return out


def _case(rng: random.Random, engine: Engine) -> tuple[ChangeSet, RowChange]:
    kind = rng.choice(KINDS)
    table, database, *cols = _names(rng, 7)
    backslash = engine is Engine.MYSQL
    key = {c: _text(rng, VALUE_TOKENS, backslash=backslash) for c in cols[:2]}
    values = {c: _text(rng, VALUE_TOKENS, backslash=backslash) for c in cols[2:]}
    change = RowChange(
        kind,
        {} if kind is EditKind.INSERT else key,
        {} if kind is EditKind.DELETE else values,
    )
    return ChangeSet(table, database, (change,)), change


def _identifier(node: Any) -> str:
    return str(node.name)


def check(engine: Engine, cs: ChangeSet, change: RowChange) -> bool:
    (text,) = render_changes(engine, cs)
    step = sql_step(engine, cs, change)
    expected = [*change.values.values(), *change.key.values()]
    if step.params != tuple(expected):
        return False
    stmts = sqlglot.parse(text, read=DIALECTS[engine])
    if len(stmts) != 1 or not isinstance(stmts[0], STMT[change.kind]):
        return False
    tree = stmts[0]
    table = tree.this.this if change.kind is EditKind.INSERT else tree.this
    if _identifier(table) != cs.table or table.args["db"].name != cs.database:
        return False
    literals = sorted(lit.name for lit in tree.find_all(exp.Literal))
    return literals == sorted(expected)


def part_render(cases: int = CASES) -> list[tuple[str, bool]]:
    rng = random.Random(SEED)
    out: list[tuple[str, bool]] = []
    for i in range(cases):
        for engine in DIALECTS:
            cs, change = _case(rng, engine)
            try:
                ok = check(engine, cs, change)
            except Exception:  # noqa: BLE001
                ok = False
            out.append((f"{engine.value}-edit#{i}", ok))
    return out


def run(cases: int = CASES) -> dict[str, Any]:
    results = part_render(cases)
    failed = [name for name, ok in results if not ok]
    total = len(results)
    return {
        "ts": datetime.now(UTC).isoformat(),
        "eval": "driver_edits",
        "total": total,
        "passed": total - len(failed),
        "failed": failed,
        "rate": (total - len(failed)) / total,
        "threshold": THRESHOLD,
    }


def main() -> int:
    report = run()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(f"driver edit evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())

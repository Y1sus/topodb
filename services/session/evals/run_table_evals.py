# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de session (Fase 7.3): SELECT/COUNT/TRUNCATE/DROP de tabla con nombres hostiles re-parseados.
# ruff: noqa: S311
from __future__ import annotations

import json
import random
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
for _p in (
    HERE.parent / "src",
    HERE.parent / "tests",
    ROOT / "contracts" / "src",
    *(ROOT / "services" / s / "src" for s in ("driver", "guard", "mongoparse", "sqlparse")),
):
    sys.path.insert(0, str(_p))

from table_fakes import RigT  # noqa: E402
from tdb_contracts import Engine, Risk, StatementKind  # noqa: E402
from tdb_driver import parse_mongo_plan  # noqa: E402
from tdb_mongoparse import parse_script as parse_mongo  # noqa: E402
from tdb_session import DatabaseError, _table  # noqa: E402
from tdb_sqlparse import parse_script as parse_sql  # noqa: E402

THRESHOLD = 1.0
SEED = 20260724
CASES = 300
MONGO_CASES = 420  # ~75 % válidos: >= 300 nombres hostiles aceptados
DIALECT = {Engine.MYSQL: "mysql", Engine.MARIADB: "mysql", Engine.POSTGRESQL: "postgres"}
TOKENS = [
    "`", '"', "'", ";", "\\", "--", "/*", "*/", "#", "$$", "%", "%s", "(", ")", "[", "]", "{", "}",
    ".", ",", " ", "\t", "\n", "\r", " ", " ", "\x7f", "\x85", "ñ", "日本", "😀", "é",
    "select", "DROP TABLE x", "`; DROP TABLE x; --", '"; DROP TABLE x; --', "a", "Z9", "_",
]  # fmt: skip
WHERE_OK = ["a = 1", "a = ';'", "a = 'x;y' AND b = 'it''s'", "a = 1 -- c; d", "a = 1 /* ; */"]
WHERE_BAD = ["a = 1; drop table x", "a = 1;", "1=1 /* sin cerrar", "a = 'sin cerrar"]
WHERE_BAD += ["a = 1 -- x\n; drop table t"]
MONGO_OK = ["{a: 1}", '{"a": {"$gt": 1}}', "{}", '{s: "x;y"}']
MONGO_BAD = ["{}); db.x.drop(", "{}); db.dropDatabase(); (", "{a: 1", "x", "{}).hint({a:1}"]
BAD_BOUNDS = [("limit", 0), ("limit", 100_001), ("limit", True), ("limit", "5"), ("limit", 1.0)]
BAD_BOUNDS += [("offset", -1), ("offset", 10**10), ("offset", False)]
DB_FORBIDDEN = re.compile(r'[/\\. "$*<>:|?\x00]')


def hostile(rng: random.Random, *, max_len: int = 128) -> str:
    if rng.random() < 0.08:
        return "".join(rng.choice('aé`"') for _ in range(max_len))
    name = "".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 8)))
    return name[:max_len] or "a"


def _expect_rejected(fn: Any, *args: Any, **kw: Any) -> bool:
    try:
        fn(*args, **kw)
    except ValueError:
        return True
    return False


def _sql_checks(engine: Engine, text: str, name: str, db: str | None, limit: int | None) -> bool:
    stmts = parse_sql(text, engine)
    if len(stmts) != 1 or stmts[0].kind is not StatementKind.SELECT:
        return False
    tree = sqlglot.parse_one(text, read=DIALECT[engine])
    table = tree.find(exp.Table)
    if table is None or table.name != name or (db is not None and table.db != db):
        return False
    if db is None and table.db:
        return False
    if limit is not None:
        node = tree.args.get("limit")
        if node is None or node.expression.name != str(limit):
            return False
        if stmts[0].risks != ():
            return False
    return True


def _sql_case(rng: random.Random, engine: Engine, i: int) -> list[tuple[str, bool]]:
    name = hostile(rng)
    db = hostile(rng) if rng.random() < 0.5 else None
    limit, offset = rng.choice([1, 50, 200, 100_000]), rng.choice([0, 0, 5, 1_000_000_000])
    label = f"{engine.value}#{i}"
    out: list[tuple[str, bool]] = []
    fn = _table.select_table_sql
    where = rng.choice(WHERE_OK) if rng.random() < 0.6 else ""
    order = "a DESC" if rng.random() < 0.4 else ""
    try:
        text = fn(engine, name, db, where=where, order_by=order, limit=limit, offset=offset)
        good = _sql_checks(engine, text, name, db, limit)
        if offset:
            good = good and f"OFFSET {offset}" in text
        if where:
            good = good and f"WHERE {where}\n" in text
    except Exception:  # noqa: BLE001
        good = False
    out.append((f"{label}:select", good))
    try:
        count = _table.count_rows_sql(engine, name, db)
        stmts = parse_sql(count, engine)
        good = (
            _sql_checks(engine, count, name, db, None)
            and stmts[0].risks == (Risk.SELECT_WITHOUT_WHERE_OR_LIMIT,)
            and "COUNT(*)" in count
        )
    except Exception:  # noqa: BLE001
        good = False
    out.append((f"{label}:count", good))
    bad = rng.choice(WHERE_BAD)
    out.append((f"{label}:where-rechazado", _expect_rejected(fn, engine, name, db, where=bad)))
    out.append((f"{label}:order-rechazado", _expect_rejected(fn, engine, name, db, order_by=bad)))
    if i % 7 == 0:
        out.append((f"{label}:nul", _expect_rejected(fn, engine, name + "\x00", db)))
        out.append((f"{label}:vacio", _expect_rejected(fn, engine, "", db)))
        out.append((f"{label}:largo", _expect_rejected(fn, engine, "x" * 129, db)))
    return out


def part_sql(engine: Engine, cases: int = CASES) -> list[tuple[str, bool]]:
    rng = random.Random(f"{SEED}-{engine.value}")
    out: list[tuple[str, bool]] = []
    for i in range(cases):
        out.extend(_sql_case(rng, engine, i))
    return out


def _mongo_db(rng: random.Random) -> tuple[str | None, bool]:
    r = rng.random()
    if r < 0.4:
        return None, True
    if r < 0.75:
        return "".join(rng.choice("abcXYZ019_-") for _ in range(rng.randint(1, 20))), True
    db = hostile(rng, max_len=70)
    return db, not (DB_FORBIDDEN.search(db) or len(db) > 63)


def _mongo_case(rng: random.Random, i: int) -> list[tuple[str, bool]]:
    name = hostile(rng)
    db, db_ok = _mongo_db(rng)
    label = f"mongodb#{i}"
    out: list[tuple[str, bool]] = []
    fn = _table.select_table_sql
    valid = db_ok and not name.startswith("$")
    limit, offset = rng.choice([1, 50, 200, 100_000]), rng.choice([0, 0, 5, 1_000_000_000])
    where = rng.choice(MONGO_OK) if rng.random() < 0.6 else ""
    order = "{a: -1}" if rng.random() < 0.4 else ""
    if not valid:
        out.append((f"{label}:invalido", _expect_rejected(fn, Engine.MONGODB, name, db)))
        out.append(
            (
                f"{label}:invalido-count",
                _expect_rejected(_table.count_rows_sql, Engine.MONGODB, name, db),
            )
        )
        return out
    try:
        text = fn(Engine.MONGODB, name, db, where=where, order_by=order, limit=limit, offset=offset)
        plan = parse_mongo_plan(text)
        stmts = parse_mongo(text)
        args = plan.args
        good = (
            plan.op == "find" and plan.collection == name and plan.database == db and not plan.write
            and args["limit"] == limit and args.get("skip", 0) == offset
            and ("sort" in args) == bool(order)
            and len(stmts) == 1 and stmts[0].risks == ()
        )  # fmt: skip
    except Exception:  # noqa: BLE001
        good = False
    out.append((f"{label}:find", good))
    try:
        count = _table.count_rows_sql(Engine.MONGODB, name, db)
        plan = parse_mongo_plan(count)
        good = plan.op == "count_documents" and plan.collection == name and plan.database == db
    except Exception:  # noqa: BLE001
        good = False
    out.append((f"{label}:count", good))
    bad = rng.choice(MONGO_BAD)
    out.append(
        (f"{label}:where-rechazado", _expect_rejected(fn, Engine.MONGODB, name, db, where=bad))
    )
    out.append(
        (f"{label}:order-rechazado", _expect_rejected(fn, Engine.MONGODB, name, db, order_by=bad))
    )
    return out


def part_mongo(cases: int = MONGO_CASES) -> list[tuple[str, bool]]:
    rng = random.Random(f"{SEED}-mongodb")
    out: list[tuple[str, bool]] = []
    for i in range(cases):
        out.extend(_mongo_case(rng, i))
    return out


RISKS = {
    "truncate": {Risk.TRUNCATE, Risk.DDL, Risk.WRITE},
    "drop": {Risk.DROP, Risk.DDL, Risk.WRITE},
}
SQL_VERBS = (
    ("truncate", "truncate_table_sql", "TRUNCATE TABLE"),
    ("drop", "drop_table_sql", "DROP TABLE"),
    ("drop", "drop_view_sql", "DROP VIEW"),
)


def _destructive_sql(engine: Engine, i: int, rng: random.Random) -> list[tuple[str, bool]]:
    name = hostile(rng)
    db = hostile(rng) if rng.random() < 0.5 else None
    out: list[tuple[str, bool]] = []
    for risk, fname, prefix in SQL_VERBS:
        label = f"{engine.value}#{i}:{fname}"
        try:
            text = getattr(_table, fname)(engine, name, db)
            stmts = parse_sql(text, engine)
            tree = sqlglot.parse_one(text, read=DIALECT[engine])
            node = tree.find(exp.Table)
            good = (
                text.startswith(prefix + " ")
                and len(stmts) == 1
                and stmts[0].kind is StatementKind.DDL
                and set(stmts[0].risks) == RISKS[risk]
                and node is not None
                and node.name == name
                and (node.db == db if db is not None else not node.db)
            )
        except Exception:  # noqa: BLE001
            good = False
        out.append((label, good))
        out.append(
            (f"{label}-nul", _expect_rejected(getattr(_table, fname), engine, name + "\x00"))
        )
    return out


def part_destructive_sql(engine: Engine, cases: int = CASES) -> list[tuple[str, bool]]:
    rng = random.Random(f"{SEED}-destructive-{engine.value}")
    out: list[tuple[str, bool]] = []
    for i in range(cases):
        out.extend(_destructive_sql(engine, i, rng))
    return out


def _destructive_mongo(rng: random.Random, i: int) -> list[tuple[str, bool]]:
    name = hostile(rng)
    db, db_ok = _mongo_db(rng)
    valid = db_ok and not name.startswith("$")
    out: list[tuple[str, bool]] = []
    for fname, op, risks, kind in (
        ("truncate_table_sql", "delete_many", {Risk.DELETE_WITHOUT_WHERE, Risk.WRITE}, "delete"),
        ("drop_table_sql", "drop", RISKS["drop"], "ddl"),
        ("drop_view_sql", "drop", RISKS["drop"], "ddl"),
    ):
        label = f"mongodb#{i}:{fname}"
        fn = getattr(_table, fname)
        if not valid:
            out.append((f"{label}-invalido", _expect_rejected(fn, Engine.MONGODB, name, db)))
            continue
        try:
            text = fn(Engine.MONGODB, name, db)
            plan = parse_mongo_plan(text)
            stmts = parse_mongo(text)
            good = (
                plan.op == op and plan.write and plan.collection == name and plan.database == db
                and len(stmts) == 1 and stmts[0].kind.value == kind
                and set(stmts[0].risks) == risks
            )  # fmt: skip
        except Exception:  # noqa: BLE001
            good = False
        out.append((label, good))
    return out


def part_destructive_mongo(cases: int = MONGO_CASES) -> list[tuple[str, bool]]:
    rng = random.Random(f"{SEED}-destructive-mongodb")
    out: list[tuple[str, bool]] = []
    for i in range(cases):
        out.extend(_destructive_mongo(rng, i))
    return out


def part_no_limit() -> list[tuple[str, bool]]:
    """`limit=None` omite LIMIT en SQL y `.limit()` en Mongo; con offset se rechaza."""
    out: list[tuple[str, bool]] = []
    for engine in (Engine.MYSQL, Engine.MARIADB, Engine.POSTGRESQL):
        text = _table.select_table_sql(engine, "t", "d", where="a = 1", order_by="b", limit=None)
        tree = sqlglot.parse_one(text, read=DIALECT[engine])
        stmts = parse_sql(text, engine)
        good = "LIMIT" not in text and tree.args.get("limit") is None and len(stmts) == 1
        out.append((f"{engine.value}:sin-limit", good))
        out.append(
            (
                f"{engine.value}:sin-limit-offset",
                _expect_rejected(_table.select_table_sql, engine, "t", limit=None, offset=1),
            )
        )
        bad = _expect_rejected(_table.select_table_sql, engine, "t", limit=None, where="1; x")
        out.append((f"{engine.value}:sin-limit-where", bad))
    text = _table.select_table_sql(Engine.MONGODB, "t", "d", where="{a: 1}", limit=None)
    plan = parse_mongo_plan(text)
    out.append(("mongodb:sin-limit", "limit" not in plan.args and plan.args["filter"] == {"a": 1}))
    bad = _expect_rejected(_table.select_table_sql, Engine.MONGODB, "t", limit=None, offset=1)
    out.append(("mongodb:sin-limit-offset", bad))
    return out


def part_limits() -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    for engine in (Engine.MYSQL, Engine.POSTGRESQL, Engine.MONGODB):
        for key, value in BAD_BOUNDS:
            args = (engine, "t")
            ok = _expect_rejected(_table.select_table_sql, *args, **{key: value})
            out.append((f"{engine.value}:{key}={value!r}", ok))
    return out


def part_schemas(cases: int = CASES) -> list[tuple[str, bool]]:
    """list_schemas: PostgreSQL solo acepta la base activa (otra: DatabaseError y sin llegar al
    driver); MySQL/MariaDB/MongoDB delegan sin comparar. El esquema hostil de las lecturas
    llega intacto al driver y se cita en el texto (el re-parseo está en part_sql)."""
    rng = random.Random(f"{SEED}-schemas")
    out: list[tuple[str, bool]] = []
    for i in range(cases):
        active, other, schema = hostile(rng), hostile(rng) + "x", hostile(rng)
        for engine in ("postgresql", "mysql", "mongodb"):
            rig = RigT(engine=engine, driver_kwargs={"database": active})
            s = rig.open()
            calls = rig.driver.calls
            ok = s.list_schemas() == ["public", "ventas"] and s.list_schemas(active)
            ok = ok and s.list_tables(schema) == ["t1"] and f"list_tables:{schema}" in calls
            n = len(calls)
            try:
                s.list_schemas(other)
                crossed = True
            except DatabaseError as exc:
                crossed = False
                ok = ok and "use_database" in str(exc)
            if engine == "postgresql":
                ok = ok and not crossed and len(calls) == n
            else:
                ok = ok and crossed and calls[-1] == f"list_schemas:{other}"
            out.append((f"{engine}-schemas#{i}", bool(ok)))
            s.close()
    return out


def run(cases: int = CASES) -> dict[str, Any]:
    results = (
        part_limits()
        + part_schemas(cases)
        + part_no_limit()
        + part_mongo(cases + MONGO_CASES - CASES)
    )
    results += part_destructive_mongo(cases + MONGO_CASES - CASES)
    for engine in (Engine.MYSQL, Engine.MARIADB, Engine.POSTGRESQL):
        results += part_sql(engine, cases) + part_destructive_sql(engine, cases)
    failed = [name for name, ok in results if not ok]
    total = len(results)
    return {
        "ts": datetime.now(UTC).isoformat(),
        "eval": "session_table",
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
    print(f"session table evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())

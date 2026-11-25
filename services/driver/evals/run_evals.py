# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de driver: paginación, escape de nombres y snapshot de esquema con filas sintéticas.
# ruff: noqa: S311
from __future__ import annotations

import json
import random
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))
sys.path.insert(0, str(HERE.parent / "tests"))

from driver_fakes import (  # noqa: E402
    PASSWORD,
    FakeMySqlServer,
    FakePgServer,
    Result,
    make_conn,
)
from driver_schema_rows import (  # noqa: E402
    mysql_script,
    pg_script,
    random_tables,
    shuffle_rows,
    sorted_expected,
)
from tdb_contracts import (  # noqa: E402
    SCHEMA_VERSION,
    Engine,
    SchemaSnapshot,
    Statement,
    StatementKind,
)
from tdb_driver import InvalidDatabaseName, open_driver, quote_mysql, quote_pg  # noqa: E402

THRESHOLD = 1.0
SEED = 20260101
PAGING_CASES = 200
IDENT_CASES = 100
SCHEMA_CASES = 240
MAX_SCHEMA_QUERIES = 6
SELECT = Statement("SELECT * FROM t", StatementKind.SELECT)
COLS = [("id", 3, "int4"), ("name", 253, "text")]
TOKENS = ["`", '"', ";", " ", "'", "\\", "--", "/*", "*/", "ñ", "日本", "\n", "\t", "%s", ")", "("]
TOKENS += ["DROP TABLE x", ".", "a", "Z9", "`;", '";', "``", '""']


def _rows(rng: random.Random, n: int) -> list[tuple[Any, ...]]:
    return [
        (i, "".join(rng.choice("abcxyz é") for _ in range(rng.randint(0, 6)))) for i in range(n)
    ]


def _totals(rng: random.Random, fetch_size: int) -> int:
    pool = [0, 1, fetch_size, fetch_size + 1, fetch_size - 1, 2 * fetch_size, 3 * fetch_size]
    return rng.choice([max(0, x) for x in pool] + [rng.randint(0, 200)])


def _paging_case(rng: random.Random, i: int) -> tuple[str, bool]:
    engine = "postgresql" if i % 2 else "mysql"
    fetch_size = rng.choice([1, 2, 3, 5, 10, 50, rng.randint(1, 60)])
    rows = _rows(rng, _totals(rng, fetch_size))
    srv = FakePgServer() if engine == "postgresql" else FakeMySqlServer()
    srv.on(SELECT.text, Result(COLS, rows))
    drv = open_driver(make_conn(engine), PASSWORD, connect_factory=srv.connect)
    cur = drv.execute(SELECT, fetch_size=fetch_size)
    got: list[tuple[Any, ...]] = []
    ok, ids, first = True, set(), True
    for _ in range(len(rows) + 3):
        req = rng.choice([None, fetch_size, rng.randint(1, 3 * fetch_size)])
        left = len(rows) - len(got)
        page = cur.fetch(req)
        want = min(req or fetch_size, left)
        got.extend(page.rows)
        ok &= len(page.rows) == want
        ok &= page.has_more is (len(rows) - len(got) > 0)
        ok &= (page.cursor is not None) is page.has_more
        ok &= first or left > 0 or not page.rows
        if page.cursor:
            ids.add(page.cursor)
        first = False
        if not page.has_more:
            break
    ok &= got == [tuple(r) for r in rows]
    ok &= len(ids) <= 1
    ok &= all(s <= fetch_size for s in srv.fetch_sizes)
    ok &= not cur.has_more
    after = cur.fetch()
    ok &= after.rows == () and after.has_more is False
    cur.close()
    drv.close()
    return f"paging/{i}", bool(ok)


def _name(rng: random.Random, i: int) -> str:
    fixed = ["x`; DROP TABLE users; --", '"; DROP TABLE users; --', "`", '"', "``", '""']
    if i < len(fixed):
        return fixed[i]
    return "".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 8)))


def _unquote(text: str, q: str) -> str | None:
    if len(text) < 2 or text[0] != q:
        return None
    out, k = [], 1
    while k < len(text):
        ch = text[k]
        if ch != q:
            out.append(ch)
            k += 1
        elif k + 1 < len(text) and text[k + 1] == q:
            out.append(q)
            k += 2
        else:
            return "".join(out) if k == len(text) - 1 else None
    return None


def _ident_case(rng: random.Random, i: int) -> tuple[str, bool]:
    name = _name(rng, i)
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    rejected = len(name) > 64 or any(ord(c) < 32 for c in name)
    try:
        drv.use_database(name)
        used = not rejected
    except InvalidDatabaseName:
        used = rejected
    sent = [e for e in srv.log if e[1] == "SELECT_DB"]
    checks = [
        _unquote(quote_mysql(name), "`") == name,
        _unquote(quote_pg(name), '"') == name,
        used,
        (len(sent) == 0) if rejected else (sent[-1][2] == name),
        not any(q.upper().startswith("USE ") for q in srv.queries()),
    ]
    drv.close()
    return f"ident/{i}", all(checks)


def _schema_case(rng: random.Random, i: int) -> tuple[str, bool]:
    engine = (Engine.MYSQL, Engine.MARIADB, Engine.POSTGRESQL)[i % 3]
    pg = engine is Engine.POSTGRESQL
    tables = random_tables(rng, engine, rng.choice([0, 1, 2, 5, 12]))
    srv = FakePgServer() if pg else FakeMySqlServer()
    drv = open_driver(make_conn(engine.value), PASSWORD, connect_factory=srv.connect)
    if engine is Engine.MARIADB:
        drv._raw.get_server_info = lambda: "10.11.6-MariaDB"
    if pg:
        pg_script(srv, drv, "app", tables)
    else:
        mysql_script(srv, drv, "app", tables, views=("una_vista", "otra_vista"))
    shuffle_rows(rng, srv)
    before = len(srv.log)
    got = drv.schema_snapshot("app")
    used = len(srv.log) - before
    want = SchemaSnapshot(engine, "app", tuple(sorted_expected(tables)))
    names = [t.name for t in got.tables]
    ok = got == want
    ok &= names == sorted(names) and len(set(names)) == len(names)
    ok &= all(
        len({c.name for c in t.columns}) == len(t.columns)
        and len({x.name for x in t.indexes}) == len(t.indexes)
        and len({f.name for f in t.foreign_keys}) == len(t.foreign_keys)
        for t in got.tables
    )
    ok &= 0 < used <= MAX_SCHEMA_QUERIES
    ok &= SchemaSnapshot.from_dict(got.to_dict()) == got
    drv.close()
    return f"schema/{i}", bool(ok)


def _safe(case: Any, rng: random.Random, i: int) -> tuple[str, bool]:
    try:
        return case(rng, i)
    except Exception:  # noqa: BLE001
        return f"{case.__name__}/{i}", False


def run() -> dict[str, Any]:
    rng = random.Random(SEED)
    cases = [_safe(_paging_case, rng, i) for i in range(PAGING_CASES)]
    cases += [_safe(_ident_case, rng, i) for i in range(IDENT_CASES)]
    cases += [_safe(_schema_case, rng, i) for i in range(SCHEMA_CASES)]
    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "schema_version": SCHEMA_VERSION,
        "total": len(cases),
        "passed": passed,
        "rate": passed / len(cases),
        "threshold": THRESHOLD,
        "failed": [name for name, ok in cases if not ok],
    }


def main() -> int:
    report = run()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(f"driver evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())

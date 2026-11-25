# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de use_database: nombres hostiles y fallos en MySQL, PostgreSQL y MongoDB, sin red ni Docker.
# ruff: noqa: S311
from __future__ import annotations

import json
import random
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pymysql

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))
sys.path.insert(0, str(HERE.parent / "tests"))

from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, make_conn  # noqa: E402
from driver_mongo_fakes import FakeMongoServer  # noqa: E402
from tdb_contracts import SCHEMA_VERSION, Statement  # noqa: E402
from tdb_driver import DriverError, open_driver  # noqa: E402

THRESHOLD = 1.0
SEED = 20260707
CASES_PER_ENGINE = 120
TOKENS = ["`", '"', ";", " ", "'", "\\", "--", "/*", "*/", "ñ", "日本", "\n", "\t", "%s", "\x00"]
TOKENS += ["DROP TABLE x", ".", "a", "Z9", "host=evil", "postgresql://u@h/x", "$", "-c x=1"]
FIXED = ["x`; DROP DATABASE a; --", '"; DROP DATABASE a; --', "", "  ", "a\x00b", "a" * 65]


def _name(rng: random.Random, i: int) -> str:
    if i < len(FIXED):
        return FIXED[i]
    return "".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 8)))


def _must_reject(name: str) -> bool:
    return not name.strip() or len(name) > 64 or any(ord(c) < 32 or ord(c) == 127 for c in name)


def _mysql(name: str, i: int) -> bool:
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect, database="orig")
    if i % 5 == 4:
        srv.select_db_error = pymysql.err.OperationalError(1049, f"Unknown database {name!r}")
    mark = len(srv.log)
    ok_expected = not _must_reject(name) and srv.select_db_error is None
    try:
        drv.use_database(name)
        done = True
    except DriverError:
        done = False
    except BaseException:  # noqa: BLE001
        return False
    sent = [e for e in srv.log[mark:] if e[1] == "SELECT_DB"]
    sql_leak = any(name and name in q for q in srv.queries()[mark:] if q != "SELECT_DB")
    expected_db = name if ok_expected else "orig"
    out = done == ok_expected and drv.current_database() == expected_db
    out &= not sql_leak and len(srv.connections) == 1
    out &= (sent[-1][2] == name) if ok_expected else (not sent or srv.select_db_error is not None)
    srv.select_db_error = None
    out &= drv.ping()
    drv.close()
    return bool(out)


def _pg(name: str, i: int) -> bool:
    srv = FakePgServer()
    drv = open_driver(
        make_conn("postgresql"), PASSWORD, ("127.0.0.1", 6000), connect_factory=srv.connect,
        database="orig", read_only=True,
    )  # fmt: skip
    if i % 5 == 4:
        srv.connect_error = psycopg.OperationalError(f'database "{name}" does not exist {PASSWORD}')
    ok_expected = not _must_reject(name) and srv.connect_error is None
    msg = ""
    try:
        drv.use_database(name)
        done = True
    except DriverError as exc:
        done, msg = False, str(exc)
    except BaseException:  # noqa: BLE001
        return False
    srv.connect_error = None
    out = done == ok_expected and PASSWORD not in msg
    out &= drv.current_database() == (name if ok_expected else "orig")
    if ok_expected:
        kw = srv.connect_kwargs[-1]
        out &= (kw["database"], kw["host"], kw["port"], kw["password"], kw["read_only"]) == (
            name, "127.0.0.1", 6000, PASSWORD, True,
        )  # fmt: skip
        out &= srv.connections[0].closed and not srv.connections[-1].closed
    else:
        out &= len(srv.connections) == 1 and not srv.connections[0].closed
    out &= drv.ping()
    drv.close()
    return bool(out)


def _mongo(name: str, i: int) -> bool:
    srv = FakeMongoServer()
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, ("127.0.0.1", 40001), database="orig",
        connect_factory=srv.connect,
    )  # fmt: skip
    forbidden = any(c in name for c in '/\\. "$*<>:|?') or len(name) > 63
    ok_expected = not _must_reject(name) and not forbidden
    try:
        drv.use_database(name)
        done = True
    except DriverError:
        done = False
    except BaseException:  # noqa: BLE001
        return False
    out = done == ok_expected and drv.current_database() == (name if ok_expected else "orig")
    if ok_expected:
        cur = drv.execute(Statement("db.c.find()"))
        cur.fetch()
        cur.close()
        out &= srv.names("find")[-1][1] == name
    drv.close()
    return bool(out)


def _safe(fn: Any, name: str, i: int) -> bool:
    try:
        return fn(name, i)
    except Exception:  # noqa: BLE001
        return False


def run() -> dict[str, Any]:
    rng = random.Random(SEED)
    cases: list[tuple[str, bool]] = []
    for label, fn in (("mysql", _mysql), ("pg", _pg), ("mongo", _mongo)):
        for i in range(CASES_PER_ENGINE):
            name = _name(rng, i)
            cases.append((f"{label}/{i}", _safe(fn, name, i)))
    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "schema_version": SCHEMA_VERSION,
        "total": len(cases),
        "passed": passed,
        "rate": passed / len(cases),
        "threshold": THRESHOLD,
        "failed": [n for n, ok in cases if not ok],
    }


def main() -> int:
    report = run()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(f"driver database evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())

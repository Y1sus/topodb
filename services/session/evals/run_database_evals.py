# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de use_database de session con drivers reales y servidores falsos: nombres hostiles.
# ruff: noqa: S311, S105, S106
from __future__ import annotations

import functools
import json
import random
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pymysql

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
for _p in (
    HERE.parent / "tests",
    HERE.parent / "src",
    ROOT / "contracts" / "src",
    ROOT / "services" / "driver" / "tests",
    *(
        ROOT / "services" / s / "src"
        for s in ("driver", "export", "guard", "secrets", "sqlparse", "tunnel")
    ),
):
    sys.path.insert(0, str(_p))

from driver_fakes import FakeMySqlServer, FakePgServer  # noqa: E402
from driver_mongo_fakes import FakeMongoServer  # noqa: E402
from session_fakes import ENV, PASSWORD, POLICY_OPEN, FakeStore, connection  # noqa: E402
from tdb_contracts import SCHEMA_VERSION  # noqa: E402
from tdb_driver import DriverError, open_driver  # noqa: E402
from tdb_session import (  # noqa: E402
    DatabaseChanged,
    SessionError,
    open_session,
)

THRESHOLD = 1.0
SEED = 20260708
CASES_PER_ENGINE = 120
TOKENS = ["`", '"', ";", " ", "'", "\\", "--", "/*", "*/", "ñ", "日本", "\n", "\t", "%s", "\x00"]
TOKENS += ["DROP TABLE x", ".", "a", "Z9", "host=evil", "postgresql://u@h/x", "$", "-c x=1"]
FIXED = ["x`; DROP DATABASE a; --", '"; DROP DATABASE a; --', "", "  ", "a\x00b", "a" * 65]
ENGINES = {"mysql": "mysql", "pg": "postgresql", "mongo": "mongodb"}


def _name(rng: random.Random, i: int) -> str:
    if i < len(FIXED):
        return FIXED[i]
    return "".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 8)))


def _rejected(name: str, engine: str) -> bool:
    bad = not name.strip() or len(name) > 64 or any(ord(c) < 32 or ord(c) == 127 for c in name)
    if engine == "mongo":
        bad = bad or len(name) > 63 or any(c in name for c in '/\\. "$*<>:|?')
    return bad


def _server(kind: str, name: str, fail: bool) -> Any:
    if kind == "mysql":
        srv = FakeMySqlServer()
        if fail:
            srv.select_db_error = pymysql.err.OperationalError(1049, f"Unknown database {name!r}")
    elif kind == "pg":
        srv = FakePgServer()
    else:
        srv = FakeMongoServer()
    return srv


def _case(kind: str, i: int, name: str) -> bool:
    fail = i % 5 == 4 and kind != "mongo"
    srv = _server(kind, name, fail)
    conn = connection(tunnel="none", engine=ENGINES[kind])
    events: list[Any] = []
    session = open_session(
        conn,
        ENV,
        POLICY_OPEN,
        secrets=FakeStore({"tdb/dev-db": PASSWORD}),
        on_event=events.append,
        driver_factory=functools.partial(open_driver, connect_factory=srv.connect),
    )
    if kind == "pg" and fail:
        srv.connect_error = psycopg.OperationalError(f'database "{name}" no existe {PASSWORD}')
    expected = not _rejected(name, kind) and not fail
    before = session.database
    msg = ""
    try:
        session.use_database(name)
        done = True
    except (SessionError, DriverError) as exc:
        done, msg = False, str(exc)
    except BaseException:  # noqa: BLE001
        return False
    srv.connect_error = None
    if kind == "mysql":
        srv.select_db_error = None
    changed = [e for e in events if isinstance(e, DatabaseChanged)]
    ok = done == expected and PASSWORD not in msg
    ok &= session.database == (name if expected else before)
    ok &= [e.database for e in changed] == ([name] if expected else [])
    if kind == "mysql":
        ok &= all(name not in q for q in srv.queries() if q != "SELECT_DB" and name)
    ok &= isinstance(session.list_databases(), list)
    session.close()
    return bool(ok)


def run() -> dict[str, Any]:
    rng = random.Random(SEED)
    cases: list[tuple[str, bool]] = []
    for kind in ENGINES:
        for i in range(CASES_PER_ENGINE):
            name = _name(rng, i)
            try:
                ok = _case(kind, i, name)
            except Exception:  # noqa: BLE001
                ok = False
            cases.append((f"{kind}/{i}", ok))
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
    print(f"session database evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())

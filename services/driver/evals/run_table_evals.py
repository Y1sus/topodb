# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de driver (Fase 7.3): DDL de PostgreSQL, table_info/table_ddl y list_views hostiles.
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
sys.path.insert(0, str(HERE.parent / "tests"))

from bson import Decimal128, ObjectId  # noqa: E402
from bson.regex import Regex  # noqa: E402
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Result, make_conn  # noqa: E402
from driver_mongo_fakes import FakeMongoServer  # noqa: E402
from tdb_contracts import ColumnSchema, ForeignKeySchema, IndexSchema  # noqa: E402
from tdb_driver import QueryError, ddl, open_driver, quote_mysql, quote_pg  # noqa: E402
from tdb_driver.schema import TableDetail  # noqa: E402

THRESHOLD = 1.0
SEED = 20260725
CASES = 300
IO_CASES = 150
TOKENS = [
    "`", '"', "'", ";", "\\", "--", "/*", "*/", "#", "%", "%s", "(", ")", ".", ",", " ", "\t",
    "\n", "\r", " ", "ñ", "日本", "😀", "select", "DROP TABLE x", '"; DROP TABLE x; --', "a", "Z9",
]  # fmt: skip
TYPES = ["integer", "bigint", "character varying(120)", "numeric(10,2)", "text", "boolean"]
DEFAULTS = [
    None,
    None,
    "0",
    "''",
    "now()",
    "'it''s'",
    "'x; DROP TABLE t'",
    "nextval('s'::regclass)",
]
EXTRAS = ["", "", "", "identity always", "identity by default", "generated stored"]
ACTIONS = ["CASCADE", "SET NULL", "RESTRICT", "NO ACTION", "SET DEFAULT", None]


def hostile(rng: random.Random, max_len: int = 128) -> str:
    return ("".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 6))))[:max_len] or "a"


def _unique(rng: random.Random, n: int) -> list[str]:
    out: list[str] = []
    while len(out) < n:
        name = hostile(rng)
        if name not in out:
            out.append(name)
    return out


def random_detail(rng: random.Random) -> TableDetail:
    names = _unique(rng, rng.randint(1, 6))
    cols = []
    for n in names:
        extra = rng.choice(EXTRAS)
        default = rng.choice(DEFAULTS)
        if extra == "generated stored":
            default = "(1 + 1)"
        if extra.startswith("identity"):
            default = None
        cols.append(ColumnSchema(n, rng.choice(TYPES), rng.random() < 0.5, default, extra))
    pk = tuple(rng.sample(names, rng.randint(0, min(3, len(names)))))
    indexes = tuple(
        IndexSchema(
            hostile(rng) + str(k),
            (
                *rng.sample(names, rng.randint(1, min(3, len(names)))),
                *(["(lower(x))"] * rng.randint(0, 1)),
            ),
            rng.random() < 0.4,
        )
        for k in range(rng.randint(0, 3))
    )
    fks = tuple(
        ForeignKeySchema(
            hostile(rng) + str(k),
            (c := tuple(rng.sample(names, rng.randint(1, min(2, len(names)))))),
            rng.choice(["other", "sch.other"]),
            tuple(f"r{j}" for j in range(len(c))),
            rng.choice(ACTIONS),
            rng.choice(ACTIONS),
        )
        for k in range(rng.randint(0, 2))
    )
    return TableDetail(hostile(rng), tuple(cols), pk, indexes, fks)


def _pg_ddl_case(rng: random.Random, i: int) -> list[tuple[str, bool]]:
    t, schema = random_detail(rng), hostile(rng)
    label = f"pg-ddl#{i}"
    try:
        text = ddl.pg_table_ddl(schema, t)
        trees = sqlglot.parse(text, read="postgres")
        create = trees[0]
        table = create.find(exp.Table)
        cols = [c.name for c in create.find_all(exp.ColumnDef)]
        pk = create.find(exp.PrimaryKey)
        pk_cols = [e.name for e in pk.expressions] if pk else []
        structure = (
            len(trees) == 1 + len(t.indexes) + len(t.foreign_keys)
            and table is not None
            and (table.name, table.db) == (t.name, schema)
            and cols == [c.name for c in t.columns]
            and pk_cols == list(t.primary_key)
        )
        literal = all(quote_pg(c.name) in text for c in t.columns)
        literal = literal and (not t.primary_key or "PRIMARY KEY (" in text)
        good = structure and literal
    except Exception:  # noqa: BLE001
        good = False
    return [(label, good)]


def part_pg_ddl(cases: int = CASES) -> list[tuple[str, bool]]:
    rng = random.Random(f"{SEED}-ddl")
    out: list[tuple[str, bool]] = []
    for i in range(cases):
        out.extend(_pg_ddl_case(rng, i))
    return out


def _mysql_io(rng: random.Random, i: int) -> list[tuple[str, bool]]:
    name, db = hostile(rng), (hostile(rng) if rng.random() < 0.5 else None)
    srv = FakeMySqlServer()
    drv = open_driver(make_conn("mysql"), PASSWORD, connect_factory=srv.connect)
    target = quote_mysql(name) if db is None else f"{quote_mysql(db)}.{quote_mysql(name)}"
    srv.on(f"SHOW CREATE TABLE {target}", Result(rows=[(name, "CREATE TABLE x")]))
    srv.on(drv.SQL_TABLE_NAME, Result(rows=[(db or "app", name, "BASE TABLE")]))
    got = drv.table_ddl(name, db)
    logged = [e for e in srv.log if e[1].startswith("SHOW CREATE TABLE")]
    ok_ddl = got == "CREATE TABLE x" and len(logged) == 1 and logged[0][2] is None
    srv.log.clear()
    detail = drv.table_info(name, db)
    meta = [e for e in srv.log if "information_schema" in e[1]]
    ok_info = (
        detail.name == name
        and len(meta) == 4
        and meta[0][2] == (db, name)
        and all(e[2] == (db or "app", name) for e in meta[1:])
    )
    return [(f"mysql-io#{i}:ddl", ok_ddl), (f"mysql-io#{i}:info", ok_info)]


def _pg_io(rng: random.Random, i: int) -> list[tuple[str, bool]]:
    name, schema = hostile(rng), hostile(rng)
    srv = FakePgServer()
    drv = open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[(schema,)]))
    srv.on(drv.SQL_TABLE_COLUMNS, Result(rows=[(name, "c", 1, "text", True, None, "", "", "r")]))
    for q in (drv.SQL_TABLE_INDEXES, drv.SQL_TABLE_PKS, drv.SQL_TABLE_FKS):
        srv.on(q, Result(rows=[]))
    text = drv.table_ddl(name, schema)
    meta = [e for e in srv.log if "pg_" in e[1]][1:5]
    ok = text.startswith(f"CREATE TABLE {quote_pg(schema)}.{quote_pg(name)} (")
    ok = ok and len(meta) == 4 and all(e[2] == (schema, name) for e in meta)
    return [(f"pg-io#{i}", ok)]


def _mongo_io(rng: random.Random, i: int) -> list[tuple[str, bool]]:
    name = hostile(rng).lstrip("$") or "a"
    srv = FakeMongoServer()
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, database="app", connect_factory=srv.connect
    )
    options = {"validator": {"$jsonSchema": {"pattern": Regex("^a"), "n": Decimal128("1.5")}}}
    srv.collections["app"] = [
        {"name": name, "type": "collection", "options": options},
        {"name": name + "x", "type": "view", "options": {"viewOn": name, "id": ObjectId()}},
    ]
    srv.docs[("app", name)] = [{"_id": 1, "k": 1}]
    srv.results["list_indexes"] = [{"v": 2, "key": {"_id": 1}, "name": "_id_"}]
    try:
        doc = json.loads(drv.table_ddl(name))
        good = (doc["collection"], doc["database"], doc["type"]) == (name, "app", "collection")
        good = good and "$jsonSchema" in doc["options"]["validator"]
        view = json.loads(drv.table_ddl(name + "x"))
        good = good and view["type"] == "view" and view["indexes"] == []
        info = drv.table_info(name)
        good = (
            good
            and info.name == name
            and srv.names("list_collections")[0][4]["filter"] == {"name": name}
        )
    except Exception:  # noqa: BLE001
        good = False
    return [(f"mongo-io#{i}", good)]


def part_io(cases: int = IO_CASES) -> list[tuple[str, bool]]:
    rng = random.Random(f"{SEED}-io")
    out: list[tuple[str, bool]] = []
    for i in range(cases):
        for label, fn in (("mysql-io", _mysql_io), ("pg-io", _pg_io), ("mongo-io", _mongo_io)):
            try:
                out.extend(fn(rng, i))
            except Exception:  # noqa: BLE001
                out.append((f"{label}#{i}:error", False))
    return out


def _views_sql(rng: random.Random, i: int, engine: str) -> list[tuple[str, bool]]:
    db = hostile(rng)
    srv = FakePgServer() if engine == "postgresql" else FakeMySqlServer()
    drv = open_driver(make_conn(engine), PASSWORD, connect_factory=srv.connect)
    name = hostile(rng)
    srv.on(drv.SQL_VIEWS, Result(rows=[(name,)]))
    srv.on(drv.SQL_TABLES, Result(rows=[("solo_tabla",)]))
    got = drv.list_views(db)
    sent = [e for e in srv.log if e[1] == drv.SQL_VIEWS]
    ok = got == [name] and len(sent) == 1 and sent[0][2] == (db,)
    ok = ok and drv.list_tables(db) == ["solo_tabla"] and "'VIEW'" in drv.SQL_TABLES
    return [(f"{engine}-views#{i}", ok)]


def _views_mongo(rng: random.Random, i: int) -> list[tuple[str, bool]]:
    names = [hostile(rng).lstrip("$") or "a" for _ in range(3)]
    srv = FakeMongoServer()
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, database="app", connect_factory=srv.connect
    )
    srv.collections["app"] = [
        {"name": names[0], "type": "view"},
        {"name": names[1] + "c", "type": "collection"},
        {"name": names[2] + "w", "type": "view"},
        {"name": "system.views", "type": "collection"},
    ]
    ok = drv.list_views() == sorted([names[0], names[2] + "w"])
    ok = ok and drv.list_tables() == [names[1] + "c"]
    return [(f"mongo-views#{i}", ok)]


def part_views(cases: int = CASES) -> list[tuple[str, bool]]:
    rng = random.Random(f"{SEED}-views")
    out: list[tuple[str, bool]] = []
    for i in range(cases):
        for label, fn in (
            ("mysql-views", lambda r, k: _views_sql(r, k, "mysql")),
            ("mariadb-views", lambda r, k: _views_sql(r, k, "mariadb")),
            ("pg-views", lambda r, k: _views_sql(r, k, "postgresql")),
            ("mongo-views", _views_mongo),
        ):
            try:
                out.extend(fn(rng, i))
            except Exception:  # noqa: BLE001
                out.append((f"{label}#{i}:error", False))
    return out


def _schemas_pg(rng: random.Random, i: int) -> list[tuple[str, bool]]:
    active, other = hostile(rng), hostile(rng) + "x"
    names = _unique(rng, rng.randint(0, 5))
    internos = ["pg_catalog", "pg_toast", "pg_temp_3", "information_schema", "pg_" + hostile(rng)]
    rows = [(n,) for n in rng.sample(names + ["public"] + internos, len(names) + 1 + len(internos))]
    srv = FakePgServer()
    drv = open_driver(
        make_conn("postgresql"), PASSWORD, database=active, connect_factory=srv.connect
    )
    srv.on(drv.SQL_SCHEMAS, Result(rows=rows))
    want = sorted({*names, "public"})
    got, again = drv.list_schemas(), drv.list_schemas(active)
    sent = [e for e in srv.log if e[1] == drv.SQL_SCHEMAS]
    ok = got == want and again == want and len(sent) == 2
    ok = ok and all(e[2] == () for e in sent)
    before = len(srv.log)
    try:
        drv.list_schemas(other)
        crossed = True
    except QueryError as exc:
        crossed = "use_database" not in str(exc)
    ok = ok and not crossed and len(srv.log) == before
    ok = ok and "has_schema_privilege" in drv.SQL_SCHEMAS and "pg_" in drv.SQL_SCHEMAS
    return [(f"pg-schemas#{i}", ok)]


def part_schemas(cases: int = CASES) -> list[tuple[str, bool]]:
    rng = random.Random(f"{SEED}-schemas")
    out: list[tuple[str, bool]] = []
    for i in range(cases):
        try:
            out.extend(_schemas_pg(rng, i))
        except Exception:  # noqa: BLE001
            out.append((f"pg-schemas#{i}:error", False))
        for engine in ("mysql", "mariadb"):
            srv = FakeMySqlServer()
            drv = open_driver(make_conn(engine), PASSWORD, connect_factory=srv.connect)
            out.append(
                (f"{engine}-schemas#{i}", drv.list_schemas(hostile(rng)) == [] and not srv.log)
            )
        mongo = FakeMongoServer()
        mdrv = open_driver(
            make_conn("mongodb", port=27017),
            PASSWORD,
            database="app",
            connect_factory=mongo.connect,
        )
        out.append((f"mongo-schemas#{i}", mdrv.list_schemas() == []))
    return out


def run(cases: int = CASES, io_cases: int = IO_CASES) -> dict[str, Any]:
    results = part_pg_ddl(cases) + part_io(io_cases) + part_views(cases) + part_schemas(cases)
    failed = [name for name, ok in results if not ok]
    total = len(results)
    return {
        "ts": datetime.now(UTC).isoformat(),
        "eval": "driver_table",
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
    print(f"driver table evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())

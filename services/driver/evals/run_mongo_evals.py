# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de MongoDB: aceptar y rechazar sentencias mongosh, read_only y paginación con cliente falso.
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

from driver_fakes import PASSWORD, make_conn  # noqa: E402
from driver_mongo_fakes import FakeMongoServer  # noqa: E402
from tdb_contracts import SCHEMA_VERSION, Statement  # noqa: E402
from tdb_driver import StatementRejected, open_driver  # noqa: E402
from tdb_driver.mongo_script import JS_KEYS, parse_script  # noqa: E402

THRESHOLD = 1.0
SEED = 20260601
ACCEPT_CASES = 120
JS_CASES = 150
MULTI_CASES = 100
READ_ONLY_CASES = 120
FUZZ_CASES = 400
PAGING_CASES = 100
WRITE_OPS = {
    "insert_one", "insert_many", "update_one", "update_many", "replace_one", "delete_one",
    "delete_many", "find_one_and_update", "find_one_and_replace", "find_one_and_delete",
    "drop", "create_index", "create_indexes", "drop_index", "drop_indexes", "rename",
    "drop_database", "create_collection",
}  # fmt: skip
READS = [
    ("find", "db.{c}.find({{a: {v}}})"),
    ("find", "db.{c}.find({{a: {v}}}, {{b: 1}}).sort({{a: -1}}).skip(1).limit(5)"),
    ("find", "db.{c}.findOne({{a: {v}}})"),
    ("aggregate", "db.{c}.aggregate([{{$match: {{a: {v}}}}}, {{$group: {{_id: '$b'}}}}])"),
    ("count_documents", "db.{c}.countDocuments({{a: {v}}})"),
    ("estimated_count", "db.{c}.estimatedDocumentCount()"),
    ("distinct", "db.{c}.distinct('a', {{b: {v}}})"),
    ("list_indexes", "db.{c}.getIndexes()"),
    ("command", "db.{c}.find({{a: {v}}}).explain('executionStats')"),
    ("command", "db.runCommand({{ping: {v}}})"),
]  # fmt: skip
WRITES = [
    ("insert_one", "db.{c}.insertOne({{a: {v}}})"),
    ("insert_many", "db.{c}.insertMany([{{a: {v}}}, {{a: 2}}])"),
    ("update_one", "db.{c}.updateOne({{a: {v}}}, {{$set: {{b: 1}}}})"),
    ("update_many", "db.{c}.updateMany({{}}, {{$inc: {{a: {v}}}}})"),
    ("replace_one", "db.{c}.replaceOne({{a: {v}}}, {{a: 2}})"),
    ("delete_one", "db.{c}.deleteOne({{a: {v}}})"),
    ("delete_many", "db.{c}.deleteMany({{a: {v}}})"),
    ("find_one_and_update", "db.{c}.findOneAndUpdate({{a: {v}}}, {{$set: {{b: 1}}}})"),
    ("find_one_and_delete", "db.{c}.findOneAndDelete({{a: {v}}})"),
    ("drop", "db.{c}.drop()"),
    ("create_index", "db.{c}.createIndex({{a: 1}}, {{unique: true}})"),
    ("drop_index", "db.{c}.dropIndex('a_1')"),
    ("rename", "db.{c}.renameCollection('nueva')"),
    ("drop_database", "db.dropDatabase()"),
    ("aggregate", "db.{c}.aggregate([{{$match: {{}}}}, {{$out: 'x'}}])"),
    ("aggregate", "db.{c}.aggregate([{{$merge: {{into: 'x'}}}}])"),
    ("command", "db.runCommand({{delete: '{c}', deletes: []}})"),
    ("command", "db.adminCommand({{dropDatabase: {v}}})"),
]  # fmt: skip
JS_SLOTS = [
    "db.{c}.find({js})",
    "db.{c}.findOne({{a: 1, x: {js}}})",
    "db.{c}.aggregate([{{$match: {js}}}])",
    "db.{c}.aggregate([{{$addFields: {{z: {js}}}}}])",
    "db.{c}.updateMany({js}, {{$set: {{a: 1}}}})",
    "db.{c}.deleteMany({js})",
    "db.{c}.countDocuments({js})",
    "db.{c}.distinct('a', {js})",
    "db.{c}.createIndex({{a: 1}}, {{partialFilterExpression: {js}}})",
    "db.runCommand({{find: '{c}', filter: {js}}})",
    "db.{c}.find({js}).explain()",
]
JS_BODIES = [
    "{{$where: 'sleep(10000)'}}",
    "{{a: {{$where: 'this.a > 1'}}}}",
    "{{$or: [{{b: 1}}, {{$where: 'x'}}]}}",
    "{{$expr: {{$function: {{body: 'function(){{}}', args: [], lang: 'js'}}}}}}",
    "{{$group: {{_id: 1, t: {{$accumulator: {{init: 'f'}}}}}}}}",
    "[{{$where: 'x'}}]",
]
BAD_CALLS = [
    "db.runCommand({{eval: 'x'}})",
    "db.runCommand({{mapReduce: '{c}', map: 'f', reduce: 'g', out: 'x'}})",
    "db.eval('1')",
    "db.{c}.mapReduce(1, 2, {{out: 'x'}})",
    "db.{c}.find({{a: function() {{ return 1 }}}})",
    "db.{c}.find({{a: () => 1}})",
    "db.{c}.find().forEach(function(d) {{ db.{c}.drop() }})",
    "db.runCommand({{shutdown: 1}})",
    "db.runCommand({{createUser: 'u', pwd: 'p', roles: []}})",
    "db.{c}.bulkWrite([])",
    "db.{c}.remove({{}})",
    "load('x.js')",
    "while(true) {{}}",
]  # fmt: skip
ALPHABET = list("{}[]()'\"`;:,.$\\/*-+ \n\t") + ["db", "function", "=>", "$where", "//", "/*"]
VALUES = ["1", "-5", "'x'", "null", "true", "1.5", "ObjectId('507f1f77bcf86cd799439011')"]
NAMES = ["u", "orders", "a-b", "x.y", "T1", "_z"]


def _coll(rng: random.Random) -> str:
    return rng.choice(NAMES)


def _fill(template: str, rng: random.Random, **kw: Any) -> str:
    name = _coll(rng)
    text = template.format(c=name, v=rng.choice(VALUES), **kw)
    if "-" in name or "." in name:
        text = text.replace(f"db.{name}.", f"db['{name}'].", 1)
    return text


def _noise(text: str, rng: random.Random) -> str:
    """Mismo texto con espacios, comentarios y `;` final variados."""
    out = text.replace(").", rng.choice([").", ")\n  .", ") .", ") // c\n."]))
    out = rng.choice(["", " ", "\n", "// pre\n", "/* a */ "]) + out
    return out + rng.choice(["", ";", " ;", "  // fin", "\n"])


def _accept_case(rng: random.Random, i: int) -> tuple[str, bool]:
    op, template = rng.choice(READS + WRITES)
    text = _noise(_fill(template, rng), rng)
    plan = parse_script(text)
    expected_write = op in WRITE_OPS or (op == "aggregate" and "$out" in text or "$merge" in text)
    expected_write = expected_write or (
        op == "command" and ("delete" in text or "dropDatabase" in text)
    )
    return f"accept/{i}", plan.op == op and plan.write is expected_write


def _rejects(text: str) -> bool:
    try:
        parse_script(text)
    except StatementRejected:
        return True
    return False


def _js_case(rng: random.Random, i: int) -> tuple[str, bool]:
    if i % 5 == 0:
        return f"js/{i}", _rejects(_noise(_fill(rng.choice(BAD_CALLS), rng), rng))
    js = rng.choice(JS_BODIES).replace("{{", "{").replace("}}", "}")
    text = _noise(_fill(rng.choice(JS_SLOTS), rng, js=js), rng)
    return f"js/{i}", _rejects(text)


def _multi_case(rng: random.Random, i: int) -> tuple[str, bool]:
    a = _fill(rng.choice(READS + WRITES)[1], rng)
    b = _fill(rng.choice(READS + WRITES)[1], rng)
    glue = rng.choice([";", ";\n", "\n", " ", "; ", ";;", "\n\n"])
    return f"multi/{i}", _rejects(a + glue + b)


def _read_only_case(rng: random.Random, i: int) -> tuple[str, bool]:
    srv = FakeMongoServer()
    srv.results.update(count_documents=1, estimated_document_count=1, distinct=[1], list_indexes=[])
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, connect_factory=srv.connect, read_only=True
    )
    ok = True
    if i % 2 == 0:
        text = _fill(rng.choice(WRITES)[1], rng)
        before = len(srv.calls)
        try:
            drv.execute(Statement(_noise(text, rng)))
            ok = False
        except StatementRejected:
            pass
        ok &= len(srv.calls) == before
    else:
        drv.execute(Statement(_fill(rng.choice(READS)[1], rng))).close()
        ok &= not srv.writes()
    drv.close()
    return f"read_only/{i}", bool(ok)


def _has_js_key(value: Any) -> bool:
    if isinstance(value, dict):
        return any(k in JS_KEYS or _has_js_key(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_js_key(v) for v in value)
    return False


def _fuzz_case(rng: random.Random, i: int) -> tuple[str, bool]:
    text = _fill(rng.choice(READS + WRITES)[1], rng)
    for _ in range(rng.randint(1, 4)):
        pos = rng.randrange(len(text) + 1)
        if rng.random() < 0.5:
            text = text[:pos] + rng.choice(ALPHABET) + text[pos:]
        else:
            text = text[:pos] + text[pos + rng.randint(1, 3) :]
    try:
        plan = parse_script(text)
    except StatementRejected:
        return f"fuzz/{i}", True
    ok = not _has_js_key(plan.args)
    ok &= plan.op in WRITE_OPS and plan.write or plan.op not in WRITE_OPS
    return f"fuzz/{i}", bool(ok)


def _paging_case(rng: random.Random, i: int) -> tuple[str, bool]:
    fetch = rng.choice([1, 2, 7, 10, 100])
    total = rng.choice([0, 1, fetch, fetch + 1, 2 * fetch, 3 * fetch + 1, rng.randint(0, 300)])
    srv = FakeMongoServer()
    srv.docs[("app", "u")] = [{"_id": n, "v": f"n{n}", "o": {"k": n}} for n in range(total)]
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, database="app", connect_factory=srv.connect
    )
    cur = drv.execute(Statement("db.u.find()"), fetch_size=fetch)
    got: list[tuple[Any, ...]] = []
    ok = True
    while True:
        page = cur.fetch()
        ok &= len(page.rows) <= fetch
        got += page.rows
        ok &= srv.pulled - len(got) <= fetch + 1
        ok &= page.has_more == (page.cursor is not None)
        if not page.has_more:
            break
        ok &= len(page.rows) == fetch
    ok &= [r[0] for r in got] == list(range(total))
    ok &= all(r[2] == json.dumps({"k": r[0]}) for r in got)
    drv.close()
    return f"paging/{i}", bool(ok)


def _safe(case: Any, rng: random.Random, i: int) -> tuple[str, bool]:
    try:
        return case(rng, i)
    except Exception:  # noqa: BLE001
        return f"{case.__name__}/{i}", False


def run() -> dict[str, Any]:
    rng = random.Random(SEED)
    groups = [
        (_accept_case, ACCEPT_CASES),
        (_js_case, JS_CASES),
        (_multi_case, MULTI_CASES),
        (_read_only_case, READ_ONLY_CASES),
        (_fuzz_case, FUZZ_CASES),
        (_paging_case, PAGING_CASES),
    ]
    cases = [_safe(fn, rng, i) for fn, n in groups for i in range(n)]
    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "schema_version": SCHEMA_VERSION,
        "eval": "driver_mongo",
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
    print(f"driver mongo evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())

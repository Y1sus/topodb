# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de completion para MongoDB: corpus, oráculo (driver y mongoparse reales) y propiedades.
# ruff: noqa: S311, E501
from __future__ import annotations

import json
import random
import re
import sys
import time
import tomllib
from functools import cache, lru_cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
for _p in (
    HERE.parent / "src",
    ROOT / "contracts" / "src",
    ROOT / "services" / "driver" / "src",
    ROOT / "services" / "mongoparse" / "src",
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tdb_completion import CompletionKind, MemoryCatalog, complete  # noqa: E402
from tdb_completion import _mongo_words as W  # noqa: E402
from tdb_completion._complete import _complete  # noqa: E402
from tdb_contracts import Engine, Risk  # noqa: E402
from tdb_driver import mongo_script as driver  # noqa: E402
from tdb_mongoparse import parse_script as mongoparse  # noqa: E402

E = Engine.MONGODB
SEED = 20260714 + 2
CORPUS = HERE / "corpus_mongo"
P95_MS = 30.0
MIN_CORPUS = 100
BIG = 500

# Llamada válida (la acepta el driver y mongoparse la clasifica) por método, por tipo de contexto.
COLL_SAMPLES = {
    "find": "find({})", "findOne": "findOne({})", "aggregate": "aggregate([])",
    "countDocuments": "countDocuments({})", "count": "count({})", "distinct": 'distinct("a")',
    "estimatedDocumentCount": "estimatedDocumentCount()", "insertOne": "insertOne({a: 1})",
    "insertMany": "insertMany([{a: 1}])", "updateOne": "updateOne({a: 1}, {$set: {a: 2}})",
    "updateMany": "updateMany({a: 1}, {$set: {a: 2}})", "deleteOne": "deleteOne({a: 1})",
    "deleteMany": "deleteMany({a: 1})", "replaceOne": "replaceOne({a: 1}, {a: 2})",
    "findOneAndUpdate": "findOneAndUpdate({a: 1}, {$set: {a: 2}})",
    "findOneAndReplace": "findOneAndReplace({a: 1}, {a: 2})",
    "findOneAndDelete": "findOneAndDelete({a: 1})", "createIndex": "createIndex({a: 1})",
    "createIndexes": 'createIndexes([{key: {a: 1}, name: "i"}])', "getIndexes": "getIndexes()",
    "dropIndex": 'dropIndex("i")', "dropIndexes": "dropIndexes()",
    "renameCollection": 'renameCollection("n")', "stats": "stats()",
    "explain": "explain().find({})", "drop": "drop()",
}  # fmt: skip
DB_SAMPLES = {
    "getCollection": 'getCollection("x").find({})',
    "getSiblingDB": 'getSiblingDB("x").getCollectionNames()',
    "runCommand": "runCommand({ping: 1})", "adminCommand": "adminCommand({ping: 1})",
    "getCollectionNames": "getCollectionNames()", "getCollectionInfos": "getCollectionInfos()",
    "stats": "stats()", "createCollection": 'createCollection("x")',
    "dropDatabase": "dropDatabase()",
}  # fmt: skip
CURSOR_SAMPLES = {
    "sort": "sort({a: 1})", "limit": "limit(1)", "skip": "skip(1)", "projection": "projection({a: 1})",
    "project": "project({a: 1})", "hint": "hint({a: 1})", "collation": 'collation({locale: "en"})',
    "maxTimeMS": "maxTimeMS(1)", "batchSize": "batchSize(1)", "comment": 'comment("x")',
    "allowDiskUse": "allowDiskUse()", "pretty": "pretty()", "toArray": "toArray()",
    "explain": "explain()", "count": "count()", "size": "size()", "itcount": "itcount()",
}  # fmt: skip
# Señuelos: nombres que el intérprete estricto o mongoparse rechazan y que jamás se sugieren.
DECOYS = (
    "bulkWrite", "remove", "mapReduce", "forEach", "map", "collMod", "convertToCapped", "save",
    "insert", "update", "ensureIndex", "reIndex", "findAndModify", "validate", "watch", "min",
    "max", "getName", "version", "hello", "createView", "eval", "serverStatus", "currentOp",
    "toString", "tojson", "next", "hasNext", "map", "filter", "sleep", "load", "use",
)  # fmt: skip

# (nombre, texto antes del punto final, muestras)
CONTEXTS = (
    ("db", "db.", DB_SAMPLES),
    ("coll", "db.c.", COLL_SAMPLES),
    ("coll_getCollection", 'db.getCollection("c").', COLL_SAMPLES),
    ("sibling", 'db.getSiblingDB("x").c.', COLL_SAMPLES),
    ("explain", "db.c.explain().", COLL_SAMPLES),
    ("find", "db.c.find({}).", CURSOR_SAMPLES),
    ("find_chain", "db.c.find({}).sort({a: 1}).limit(1).", CURSOR_SAMPLES),
    ("explain_find", "db.c.explain().find({}).", CURSOR_SAMPLES),
    ("aggregate", "db.c.aggregate([]).", CURSOR_SAMPLES),
    ("explain_aggregate", "db.c.explain().aggregate([]).", CURSOR_SAMPLES),
    ("findOne", "db.c.findOne({}).", CURSOR_SAMPLES),
    ("after_toArray", "db.c.find({}).toArray().", CURSOR_SAMPLES),
    ("after_count", "db.c.find({}).count().", CURSOR_SAMPLES),
    ("after_explain", "db.c.find({}).explain().", CURSOR_SAMPLES),
    ("insertOne", "db.c.insertOne({a: 1}).", CURSOR_SAMPLES),
    ("db_method", "db.getCollectionNames().", CURSOR_SAMPLES),
)


def _accepted_stmt(stmt: str) -> bool:
    """Oráculo: el driver ejecuta la sentencia y mongoparse la clasifica sin UNCLASSIFIED."""
    try:
        driver.parse_script(stmt)
        parsed = mongoparse(stmt)
    except Exception:  # noqa: BLE001
        return False
    return len(parsed) == 1 and Risk.UNCLASSIFIED not in parsed[0].risks


@cache
def accepted_methods(ctx: str) -> frozenset[str]:
    name, head, samples = next(c for c in CONTEXTS if c[0] == ctx)
    vocab = {*W.COLL_METHODS, *W.DB_METHODS, *W.CURSOR_FIND, *samples, *DECOYS}
    return frozenset(m for m in vocab if _accepted_stmt(f"{head}{samples.get(m, f'{m}()')}"))


def suggested_methods(ctx: str) -> frozenset[str]:
    head = next(c[1] for c in CONTEXTS if c[0] == ctx)
    out = complete(head, len(head), _CAT, E, limit=BIG)
    return frozenset(c.insert for c in out if c.kind is CompletionKind.FUNCTION)


_CAT = MemoryCatalog({"app": {"c": ["a", "b"]}, "x": {"c": ["a"]}}, "app")

# Operadores: (vocabulario, plantilla de sentencia con {} para el operador).
OP_CHECKS: dict[str, tuple[tuple[str, ...], str]] = {
    "filter_top": (W.FILTER_TOP, "db.c.find({{{op}: {val}}})"),
    "field_ops": (W.FIELD_OPS, "db.c.find({{a: {{{op}: 1}}}})"),
    "update_ops": (W.UPDATE_OPS, "db.c.updateOne({{a: 1}}, {{{op}: {{a: 1}}}})"),
    "stages": (W.STAGES, "db.c.aggregate([{{{op}: {val}}}])"),
    "accumulators": (W.ACCUMULATORS, "db.c.aggregate([{{$group: {{_id: 1, n: {{{op}: 1}}}}}}])"),
    "expr_ops": (W.EXPR_OPS, "db.c.aggregate([{{$project: {{n: {{{op}: 1}}}}}}])"),
}
FILTER_VALUES = {
    "$and": '[{a: 1}]', "$or": '[{a: 1}]', "$nor": '[{a: 1}]', "$expr": '{$eq: ["$a", 1]}',
    "$text": '{$search: "x"}', "$comment": '"x"',
}  # fmt: skip
STAGE_VALUES = {
    "$match": "{a: 1}", "$group": "{_id: 1}", "$project": "{a: 1}", "$sort": "{a: 1}",
    "$limit": "1", "$skip": "1", "$lookup": '{from: "d", localField: "a", foreignField: "b", as: "z"}',
    "$unwind": '"$a"', "$addFields": "{a: 1}", "$set": "{a: 1}", "$unset": '"a"', "$count": '"n"',
    "$facet": "{x: [{$limit: 1}]}", "$sample": "{size: 1}", "$sortByCount": '"$a"',
    "$replaceRoot": "{newRoot: {a: 1}}", "$replaceWith": "{a: 1}", "$bucket": "{groupBy: 1}",
    "$bucketAuto": "{groupBy: 1}", "$unionWith": '"d"', "$graphLookup": "{from: \"d\"}",
}  # fmt: skip


def _op_statement(kind: str, op: str) -> str:
    tmpl = OP_CHECKS[kind][1]
    val = FILTER_VALUES.get(op, "1") if kind == "filter_top" else STAGE_VALUES.get(op, "1")
    return tmpl.format(op=op, val=val)


# ---- corpus --------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def load_corpus() -> tuple[dict[str, MemoryCatalog], list[dict[str, Any]]]:
    raw = tomllib.loads((CORPUS / "catalogs.toml").read_text(encoding="utf-8"))["catalog"]
    cats = {k: MemoryCatalog(v["db"], v["default"]) for k, v in raw.items()}
    cases: list[dict[str, Any]] = []
    for f in sorted(CORPUS.glob("*.toml")):
        if f.name != "catalogs.toml":
            cases += tomllib.loads(f.read_text(encoding="utf-8"))["case"]
    return cats, cases


def check_case(case: dict[str, Any], cats: dict[str, MemoryCatalog]) -> bool:
    out = complete(case["text"], case["cursor"], cats[case["catalog"]], E, limit=BIG)
    got = [c.insert for c in out]
    exp = case["expect"]
    match case["mode"]:
        case "top1":
            return got[:1] == exp[:1]
        case "ordered":
            return got[: len(exp)] == exp
        case "set":
            return sorted(got) == sorted(exp)
        case "contains":
            return all(x in got for x in exp)
        case "absent":
            return not any(x in got for x in exp)
        case "empty":
            return got == []
    return False


def corpus_checks() -> dict[str, bool]:
    cats, cases = load_corpus()
    checks = {f"mongo:corpus:{c['id']}": check_case(c, cats) for c in cases}
    checks["mongo:corpus_tamano"] = len(cases) >= MIN_CORPUS
    checks["mongo:corpus_modos"] = {c["mode"] for c in cases} >= {
        "top1", "ordered", "set", "contains", "absent", "empty",
    }  # fmt: skip
    return checks


# ---- propiedades del oráculo -----------------------------------------------------------------


def oracle_checks() -> dict[str, bool]:
    checks: dict[str, bool] = {}
    for name, _, _ in CONTEXTS:
        want, got = accepted_methods(name), suggested_methods(name)
        checks[f"mongo:metodos_exactos:{name}"] = want == got
        if want != got:
            print(
                f"  {name}: sobran {sorted(got - want)}, faltan {sorted(want - got)}",
                file=sys.stderr,
            )
    for kind, (vocab, _) in OP_CHECKS.items():
        bad = [op for op in vocab if not _accepted_stmt(_op_statement(kind, op))]
        checks[f"mongo:operadores_aceptados:{kind}"] = not bad
        if bad:
            print(f"  {kind}: el driver rechaza {bad}", file=sys.stderr)
    stage_risks = [
        mongoparse(_op_statement("stages", s))[0].risks
        for s in W.STAGES
        if _accepted_stmt(_op_statement("stages", s))
    ]
    checks["mongo:etapas_sin_escritura"] = all(
        Risk.WRITE not in r and Risk.DDL not in r for r in stage_risks
    )
    allwords = {
        *W.COLL_METHODS, *W.DB_METHODS, *W.CURSOR_FIND, *W.FILTER_TOP, *W.FIELD_OPS, *W.ELEM_OPS,
        *W.UPDATE_OPS, *W.STAGES, *W.ACCUMULATORS, *W.EXPR_OPS, *W.LOOKUP_KEYS,
    }  # fmt: skip
    forbidden = set(driver.JS_KEYS) | set(driver.OUT_STAGES) | W.NEVER | W.WRITE_STAGES
    checks["mongo:sin_palabras_rechazadas"] = not (allwords & forbidden)
    checks["mongo:driver_rechaza_js"] = all(
        not _accepted_stmt(f"db.c.find({{{k}: 1}})") for k in driver.JS_KEYS
    )
    checks["mongo:show_aceptado"] = all(_accepted_stmt(f"show {t}") for t in W.SHOW_TARGETS)
    checks["mongo:inicio_aceptado"] = all(
        _accepted_stmt(s) for s in ("show dbs", "db.getCollectionNames()")
    )
    checks.update(_names_roundtrip())
    return checks


WEIRD = {
    "app": {
        "users": ["_id", "name", "e-mail", "mi campo", 'co"mi', "ba\\ck", "nue\nva", "$raro", "ñandú",
                  "a.b", "", "1x", "class"],
        "mi-coleccion": ["_id"], "audit.log": ["_id"], "system.views": ["_id"], "a$b": ["_id"],
        "ñu": ["_id"], "stats": ["_id"], "getCollection": ["_id"], "1abc": ["_id"],
        "x y": ["_id"], "__v": ["_id"],
    }
}  # fmt: skip
WEIRD_CAT = MemoryCatalog(WEIRD, "app")


def _names_roundtrip() -> dict[str, bool]:
    """Todo `insert` de campo o colección se reparsea (driver real) al nombre exacto."""
    bad_f = bad_c = ""
    out = complete("db.users.find({", len("db.users.find({"), WEIRD_CAT, E, limit=BIG)
    for c in out:
        if c.kind is not CompletionKind.COLUMN:
            continue
        try:
            keys = list(driver.parse_script(f"db.users.find({{{c.insert}: 1}})").args["filter"])
        except Exception:  # noqa: BLE001
            keys = None
        if keys != [c.label]:
            bad_f = bad_f or repr(c.insert)
    out = complete("db.", 3, WEIRD_CAT, E, limit=BIG)
    for c in out:
        if c.kind is not CompletionKind.TABLE:
            continue
        try:
            coll = driver.parse_script(f"db.{c.insert}.find({{}})").collection
        except Exception:  # noqa: BLE001
            coll = None
        if coll != c.label:
            bad_c = bad_c or repr(c.insert)
    for what, v in (("campo", bad_f), ("coleccion", bad_c)):
        if v:
            print(f"  nombre {what} no se reparsea: {v}", file=sys.stderr)
    cols = {c.label for c in complete("db.users.find({", 15, WEIRD_CAT, E, limit=BIG)}
    tabs = {
        c.label
        for c in complete("db.", 3, WEIRD_CAT, E, limit=BIG)
        if c.kind is CompletionKind.TABLE
    }
    return {
        "mongo:campos_reparsean": not bad_f
        and {"e-mail", "mi campo", 'co"mi', "ba\\ck", "nue\nva"} <= cols,
        "mongo:colecciones_reparsean": not bad_c and {"users", "audit.log", "system.views"} <= tabs,
        "mongo:colecciones_no_identificador_fuera": not (
            tabs & {"mi-coleccion", "a$b", "x y", "1abc"}
        ),
    }


# ---- propiedades aleatorias ------------------------------------------------------------------

TEMPLATES = (
    'db.users.find({name: "ab", age: {$gt: 1}}).sort({age: -1}).limit(5)',
    "db.users.aggregate([{$match: {a: 1}}, {$group: {_id: '$a', n: {$sum: 1}}}])",
    'db.getSiblingDB("otra").x.find({}, {a: 1}).toArray()',
    "db.users.updateOne({a: 1}, {$set: {b: /x[/]y/i}})",
    "db.users.explain().find({$or: [{a: 1}, {b: 2}]}).count()",
    "/* nota */ db.users.countDocuments({}) // fin\n",
    'db.getCollection("users").insertMany([{a: 1}, {a: 2}])',
    "show dbs;\nshow collections\ndb.users.find()\n.limit(2)",
    'db["audit.log"].find({ts: {$exists: true}}); db.users.drop()',
)
ALPHABET = "db.{}[]()\"':,;$ \n/*\\`abcfind_$and0"


def _inside_literal_positions(text: str) -> list[int]:
    out: list[int] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            out += range(i + 1, min(j, n) + 1)
            i = j + 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            end = n if j < 0 else j
            out += range(i + 2, end + 1)
            i = end + 2
        elif text.startswith("//", i):
            j = text.find("\n", i)
            end = n if j < 0 else j
            out += range(i + 2, end + 1)
            i = end
        else:
            i += 1
    return out


def _mutate(rng: random.Random, text: str) -> str:
    t = list(text)
    for _ in range(rng.randint(1, 4)):
        op = rng.choice("dir")
        k = rng.randrange(len(t) + 1)
        if op == "d" and t:
            del t[min(k, len(t) - 1)]
        elif op == "i":
            t.insert(k, rng.choice(ALPHABET))
        elif t:
            t[min(k, len(t) - 1)] = rng.choice(ALPHABET)
    return "".join(t)


_TOKEN = re.compile(r"[A-Za-z_$][\w$.]*")


def _insert_ok(c: Any) -> bool:
    if c.kind is CompletionKind.COLUMN:
        try:
            return (
                c.insert.startswith('"') and json.loads(c.insert) == c.label or c.insert == c.label
            )
        except ValueError:
            return False
    return _TOKEN.fullmatch(c.insert) is not None and c.insert == c.label


def property_checks(texts: int = 600) -> dict[str, bool]:
    rng = random.Random(SEED)
    bad: dict[str, str] = {}

    def fail(name: str, info: str) -> None:
        bad.setdefault(name, info)

    n_lit = n_code = 0
    forbidden = set(driver.JS_KEYS) | set(driver.OUT_STAGES)
    for i in range(texts):
        base = TEMPLATES[i % len(TEMPLATES)]
        mutated = i % 3 != 0
        text = _mutate(rng, base) if mutated else base
        lit = [] if mutated else _inside_literal_positions(text)
        curs = [("code", rng.randrange(len(text) + 1)), ("code", rng.randrange(len(text) + 1))]
        if lit:
            curs.append(("lit", rng.choice(lit)))
        for kind, cur in curs:
            try:
                out = _complete(text, cur, WEIRD_CAT, E, BIG)
                again = _complete(text, cur, WEIRD_CAT, E, BIG)
                small = _complete(text, cur, WEIRD_CAT, E, 7)
            except Exception as exc:  # noqa: BLE001
                fail("sin_excepcion", f"{text!r}@{cur}: {exc!r}")
                continue
            where = f"{text!r}@{cur}"
            if out != again:
                fail("determinista", where)
            if small != out[:7]:
                fail("limite_recorta", where)
            if kind == "lit":
                n_lit += 1
                if out:
                    fail("nada_en_literales", f"{where}: {[c.insert for c in out][:3]}")
                continue
            n_code += 1
            keys = [(c.kind, c.insert) for c in out]
            if len(keys) != len(set(keys)):
                fail("sin_duplicados", where)
            for c in out:
                if not (0 <= c.replace_start <= cur) or not re.fullmatch(
                    r"[\w$]*", text[c.replace_start : cur]
                ):
                    fail("replace_start_valido", f"{where}: {c.replace_start}")
                if "`" in c.insert:
                    fail("sin_backticks", f"{where}: {c.insert!r}")
                if c.insert in forbidden | W.NEVER | W.WRITE_STAGES or c.label in forbidden:
                    fail("sin_palabras_rechazadas", f"{where}: {c.insert!r}")
                if not _insert_ok(c):
                    fail("insert_un_solo_token", f"{where}: {c.insert!r}")
                if c.kind in (CompletionKind.DATABASE,):
                    fail("sin_bases_en_mongo", where)
                pre = text[c.replace_start : cur].lower()
                if pre and not _subseq(pre, c.label.lower()):
                    fail("coincide_con_prefijo", f"{where}: {c.label!r}")
    names = (
        "sin_excepcion", "determinista", "limite_recorta", "nada_en_literales", "sin_duplicados",
        "replace_start_valido", "sin_backticks", "sin_palabras_rechazadas", "insert_un_solo_token",
        "sin_bases_en_mongo", "coincide_con_prefijo",
    )  # fmt: skip
    checks = {f"mongo:prop:{n}": n not in bad for n in names}
    checks["mongo:prop:cobertura"] = n_lit >= texts // 12 and n_code >= texts
    for n, info in bad.items():
        print(f"  contraejemplo mongo {n}: {info}", file=sys.stderr)
    return checks


def _subseq(p: str, name: str) -> bool:
    it = iter(name)
    return all(ch in it for ch in p)


class _Raising:
    def databases(self) -> list[str]:
        raise RuntimeError("boom")

    def tables(self, database: str | None = None) -> list[str]:
        raise RuntimeError("boom")

    def columns(self, table: str, database: str | None = None) -> list[str]:
        raise RuntimeError("boom")


class _Dirty:
    def databases(self) -> Any:
        return ["d", None, 5]

    def tables(self, database: str | None = None) -> Any:
        return None if database == "nada" else ["users", "users", None, "", 7, "mi-col"]

    def columns(self, table: str, database: str | None = None) -> Any:
        return ["id", "id", "x", None, 3]


class _Counting:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def databases(self) -> list[str]:
        self.calls.append(("d",))
        return ["app"]

    def tables(self, database: str | None = None) -> list[str]:
        self.calls.append(("t", database))
        return ["users"]

    def columns(self, table: str, database: str | None = None) -> list[str]:
        self.calls.append(("c", table, database))
        return ["a", "b"]


def robust_checks(texts: int = 120) -> dict[str, bool]:
    rng = random.Random(SEED + 1)
    bad: dict[str, str] = {}
    for i in range(texts):
        text = _mutate(rng, TEMPLATES[i % len(TEMPLATES)])
        for cat in (_Raising(), _Dirty()):
            for cur in (-5, rng.randrange(len(text) + 1), len(text) + 50, 10**12):
                try:
                    _complete(text, cur, cat, E, 30)
                except Exception as exc:  # noqa: BLE001
                    bad.setdefault("catalogo_roto_sin_excepcion", f"{text!r}@{cur}: {exc!r}")
        n = len(text)
        if complete(text, -5, _Dirty(), E) != complete(text, 0, _Dirty(), E):
            bad.setdefault("cursor_negativo_se_recorta", repr(text))
        if complete(text, n + 50, _Dirty(), E) != complete(text, n, _Dirty(), E):
            bad.setdefault("cursor_grande_se_recorta", repr(text))
    for text in ("db.users.find({", "db.", 'db.getSiblingDB("app").users.aggregate([{$match: {'):
        cnt = _Counting()
        complete(text, len(text), cnt, E)
        if len(cnt.calls) != len(set(cnt.calls)):
            bad.setdefault("catalogo_se_consulta_una_vez", repr(cnt.calls))
    kinds = {c.kind for c in complete("db.users.find({", 15, _Raising(), E, limit=BIG)}
    if CompletionKind.COLUMN in kinds:
        bad.setdefault("catalogo_roto_no_inventa", "columnas")
    dirty = [c.insert for c in complete("db.users.find({", 15, _Dirty(), E, limit=BIG)]
    if dirty[:2] != ["id", "x"]:
        bad.setdefault("catalogo_sucio_se_limpia", repr(dirty[:3]))
    deep = "db.users.find(" + "{a: " * 100_000
    if complete(deep, len(deep), _Dirty(), E, limit=5) is None:
        bad.setdefault("anidamiento_profundo", "None")
    if complete("db.users.find({", 15, _Dirty(), "nope", limit=5) != []:  # type: ignore[arg-type]
        bad.setdefault("motor_invalido", "no vacío")
    for n, info in bad.items():
        print(f"  contraejemplo mongo {n}: {info}", file=sys.stderr)
    names = (
        "catalogo_roto_sin_excepcion", "cursor_negativo_se_recorta", "cursor_grande_se_recorta",
        "catalogo_se_consulta_una_vez", "catalogo_roto_no_inventa", "catalogo_sucio_se_limpia",
        "anidamiento_profundo", "motor_invalido",
    )  # fmt: skip
    return {f"mongo:robusto:{n}": n not in bad for n in names}


def checks(texts: int = 600, robust: int = 120) -> dict[str, bool]:
    out = corpus_checks()
    out.update(oracle_checks())
    out.update(property_checks(texts))
    out.update(robust_checks(robust))
    return out


def perf(calls: int = 300) -> dict[str, float]:
    data: dict[str, dict[str, list[str]]] = {"app": {}}
    for i in range(500):
        data["app"][f"col_{i:03d}"] = [f"campo_{i:03d}_{j}" for j in range(10)]
    data["app"]["ancha"] = [f"campo_{j:04d}" for j in range(5000)]
    cat = MemoryCatalog(data, "app")
    texts = [
        "db.|",
        "db.col_0|",
        "db.ancha.find({|",
        "db.ancha.find({camp|",
        "db.col_001.aggregate([{$match: {|",
        "db.col_001.find({}).|",
        "db.col_001.find({a: {|",
        "sh|",
    ]
    lat: list[float] = []
    for i in range(calls):
        t = texts[i % len(texts)]
        cur = t.index("|")
        t = t.replace("|", "", 1)
        t0 = time.perf_counter()
        complete(t, cur, cat, E)
        lat.append((time.perf_counter() - t0) * 1000)
    lat.sort()
    return {"mongo_p95_ms": lat[int(len(lat) * 0.95) - 1], "mongo_max_ms": lat[-1]}

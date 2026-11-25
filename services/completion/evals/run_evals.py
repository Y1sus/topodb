# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de completion: corpus etiquetado, propiedades con semilla fija y rendimiento (solo main).
# ruff: noqa: S311
from __future__ import annotations

import json
import random
import re
import statistics
import sys
import time
import tomllib
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))

import mongo_evals  # noqa: E402
import sqlglot  # noqa: E402
from tdb_completion import CompletionKind, MemoryCatalog, complete  # noqa: E402
from tdb_completion._complete import _complete  # noqa: E402
from tdb_contracts import Engine  # noqa: E402

THRESHOLD = 1.0
AMBIGUOUS_MIN = 0.95
SEED = 20260714
TEXTS = 2000
MIN_CORPUS = 300
P95_MS = 30.0
CORPUS = HERE / "corpus"
ENGINES = (Engine.MYSQL, Engine.MARIADB, Engine.POSTGRESQL)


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
    out = complete(case["text"], case["cursor"], cats[case["catalog"]], Engine(case["engine"]))
    got = [c.insert for c in out]
    exp = case["expect"]
    match case["mode"]:
        case "top1":
            return got[:1] == exp[:1]
        case "ordered":
            return got[: len(exp)] == exp
        case "top5":
            return exp[0] in got[:5]
        case "empty":
            return got == []
    return False


def corpus_checks() -> tuple[dict[str, bool], dict[str, Any]]:
    cats, cases = load_corpus()
    checks: dict[str, bool] = {}
    amb_ok = amb_total = 0
    for c in cases:
        ok = check_case(c, cats)
        if c["group"] == "ambiguo":
            amb_total += 1
            amb_ok += ok
        else:
            checks[f"corpus:{c['id']}"] = ok
    rate = amb_ok / amb_total if amb_total else 0.0
    checks["corpus:ambiguos_top5"] = rate >= AMBIGUOUS_MIN
    checks["corpus:tamano"] = len(cases) >= MIN_CORPUS
    return checks, {
        "corpus_total": len(cases),
        "ambiguous_total": amb_total,
        "ambiguous_rate": rate,
    }


# --- propiedades: textos armados con fragmentos etiquetados (oráculo por construcción) ---

CODE = (
    "SELECT FROM WHERE JOIN LEFT ON AND OR ORDER BY GROUP INSERT INTO UPDATE SET VALUES clientes "
    "pedidos c p id total cliente_id razon_social = , . ( ) * 1 'x' rh.empleados AS".split()
)
FILL = list("abcXYZ 01;,.()_=*-/#$\n\t\\") + ["SELECT ", "FROM ", "--", "/*", "''", ";", "`", '"']


def _fill(rng: random.Random, banned: tuple[str, ...]) -> str:
    while True:
        s = "".join(rng.choice(FILL) for _ in range(rng.randint(0, 12)))
        if not any(b in s for b in banned):
            return s


def _string(rng: random.Random, pg: bool) -> str:
    plain = ("'",) if pg else ("'", "\\")
    safe = ("'", "\\")
    k = rng.choice(["plain", "plain", "doble", "escape", "doblecomilla"])
    if k == "doblecomilla":
        return f"'{_fill(rng, safe)}''{_fill(rng, safe)}'"
    if k == "doble" and not pg:
        return '"' + _fill(rng, ('"', "\\")) + '"'
    if k == "escape":
        return f"{'E' if pg else ''}'{_fill(rng, safe)}\\'{_fill(rng, safe)}'"
    return "'" + _fill(rng, plain) + "'"


def _block(rng: random.Random, pg: bool) -> str:
    a, b, c = (_fill(rng, ("*/", "/*")).strip("/*") for _ in range(3))
    if pg and rng.random() < 0.4:
        return f"/* {a} /* {b} */ {c} */"
    return f"/* {a} {b} */"


def _dollar(rng: random.Random) -> tuple[str, int]:
    tag = rng.choice(["", "", "tag", "fn"])
    body = _fill(rng, (f"${tag}$",)).strip("$") or " "
    return f"${tag}${body}${tag}$", len(tag) + 2


def gen_text(rng: random.Random, pg: bool) -> tuple[str, list[int], list[int]]:
    """Devuelve (texto, cursores dentro de literales, cursores en código)."""
    parts: list[str] = []
    lit: list[int] = []
    code: list[int] = []
    pos = 0

    def emit(s: str) -> None:
        nonlocal pos
        parts.append(s)
        pos += len(s)

    def inside(first: int, last: int) -> None:
        lit.extend(range(pos + first, pos + last + 1))

    for _ in range(rng.randint(1, 9)):
        kind = rng.choice(["code", "code", "code", "str", "str", "line", "block", "other"])
        emit(rng.choice([" ", "\n", "  "]))
        if kind == "code":
            w = rng.choice(CODE)
            code.append(pos + rng.randint(0, len(w)))
            emit(w)
        elif kind == "str":
            full = _string(rng, pg)
            inside(2 if full[0] == "E" else 1, len(full) - 1)
            emit(full)
        elif kind == "line":
            full = "-- " + _fill(rng, ("\n", "\r"))
            inside(2, len(full))
            emit(full + "\n")
        elif kind == "block":
            full = _block(rng, pg)
            inside(2, len(full) - 1)
            emit(full)
        elif pg:
            full, head = _dollar(rng)
            inside(head, len(full) - 1)
            emit(full)
        else:
            full = "# " + _fill(rng, ("\n", "\r"))
            inside(1, len(full))
            emit(full + "\n")
    if rng.random() < 0.15:
        body = _fill(rng, ("'",) if pg else ("'", "\\"))
        emit(" ")
        inside(1, len(body) + 1)
        emit("'" + body)
    return "".join(parts), lit, code


def _single_token(insert: str, kind: CompletionKind, pg: bool, closing_follows: str) -> bool:
    dialect = "postgres" if pg else "mysql"
    if kind is CompletionKind.KEYWORD:
        return re.fullmatch(r"[A-Z_]+( [A-Z_]+){0,3}", insert) is not None
    if kind is CompletionKind.FUNCTION:
        return re.fullmatch(r"\w+", insert) is not None
    src = insert + (closing_follows if insert[:1] in '`"' and not _closed(insert) else "")
    try:
        return len(sqlglot.tokenize(src, read=dialect)) == 1
    except Exception:  # noqa: BLE001
        return False


def _closed(s: str) -> bool:
    return (
        len(s) >= 2
        and s[0] in '`"'
        and s[-1] == s[0]
        and (len(s) - 2 - s[1:-1].count(s[0] * 2) * 2) >= 0
        and s[1:-1].replace(s[0] * 2, "").find(s[0]) < 0
    )


def property_checks(texts: int = TEXTS) -> dict[str, bool]:
    rng = random.Random(SEED)
    cats, _ = load_corpus()
    cat_list = [cats["tienda"], cats["mixto"], cats["erp"]]
    bad: dict[str, str] = {}
    n_lit = n_code = 0

    def fail(name: str, info: str) -> None:
        bad.setdefault(name, info)

    for i in range(texts):
        eng = ENGINES[i % 3]
        pg = eng is Engine.POSTGRESQL
        cat = cat_list[i % 3]
        text, lit, code = gen_text(rng, pg)
        cursors = [("lit", rng.choice(lit))] if lit else []
        cursors += [("code", c) for c in rng.sample(code, min(2, len(code)))] if code else []
        for kind, cur in cursors:
            try:
                out = _complete(text, cur, cat, eng, 30)
                again = _complete(text, cur, cat, eng, 30)
            except Exception as exc:  # noqa: BLE001
                fail("sin_excepcion", f"{text!r}@{cur}: {exc!r}")
                continue
            if out != again:
                fail("determinista", f"{text!r}@{cur}")
            if kind == "lit":
                n_lit += 1
                if out:
                    fail("nada_en_literales", f"{text!r}@{cur}: {[c.insert for c in out][:3]}")
                continue
            n_code += 1
            if len(out) > 30:
                fail("limite", f"{text!r}@{cur}")
            keys = [(c.kind, c.insert) for c in out]
            if len(keys) != len(set(keys)):
                fail("sin_duplicados", f"{text!r}@{cur}")
            for c in out:
                if not (0 <= c.replace_start <= cur):
                    fail("replace_start_valido", f"{text!r}@{cur}: {c.replace_start}")
                    continue
                pre = text[c.replace_start : cur]
                if not (re.fullmatch(r"[\w$]*", pre) or (pre[:1] in '`"' and "\n" not in pre)):
                    fail("replace_start_prefijo", f"{text!r}@{cur}: {pre!r}")
                follow = text[cur : cur + 1]
                if not _single_token(c.insert, c.kind, pg, follow):
                    fail("insert_reparseable", f"{text!r}@{cur}: {c.insert!r}")
                if c.kind in (CompletionKind.COLUMN, CompletionKind.TABLE, CompletionKind.DATABASE):
                    if c.label.lower() not in {
                        c.insert.strip('`"').lower().replace('""', '"').replace("``", "`")
                    }:
                        fail("insert_conserva_nombre", f"{text!r}@{cur}: {c.label!r} {c.insert!r}")
    names = (
        "sin_excepcion",
        "determinista",
        "nada_en_literales",
        "limite",
        "sin_duplicados",
        "replace_start_valido",
        "replace_start_prefijo",
        "insert_reparseable",
        "insert_conserva_nombre",
    )
    checks = {f"prop:{n}": n not in bad for n in names}
    checks["prop:cobertura"] = n_lit >= texts // 2 and n_code >= texts // 2
    for n, info in bad.items():
        print(f"  contraejemplo {n}: {info}", file=sys.stderr)
    return checks


class _Raising:
    def databases(self) -> list[str]:
        raise RuntimeError("boom")

    def tables(self, database: str | None = None) -> list[str]:
        raise RuntimeError("boom")

    def columns(self, table: str, database: str | None = None) -> list[str]:
        raise RuntimeError("boom")


class _Dirty:
    def databases(self) -> Any:
        return ["d", "d", None, 5]

    def tables(self, database: str | None = None) -> Any:
        return None if database == "nada" else ["a", "a", "b", None, "", 7]

    def columns(self, table: str, database: str | None = None) -> Any:
        return ["id", "id", "x", None, 3]


FIXED = [
    "SELECT | FROM a, b",
    "SELECT * FROM |",
    "SELECT a.| FROM a",
    "SELECT * FROM d.|",
    "SELECT * FROM nada.|",
    "INSERT INTO a (|",
    "UPDATE a SET |",
    "SELECT * FROM a x JOIN b y ON x.id = y.|",
    "sel|",
]


def robust_checks(texts: int = 150) -> dict[str, bool]:
    rng = random.Random(SEED + 1)
    bad: dict[str, str] = {}
    for i in range(texts):
        eng = ENGINES[i % 3]
        text, lit, code = gen_text(rng, eng is Engine.POSTGRESQL)
        for cat in (_Raising(), _Dirty()):
            for cur in (-5, rng.choice(lit + code or [0]), len(text), len(text) + 50, 10**12):
                try:
                    _complete(text, cur, cat, eng, 30)
                except Exception as exc:  # noqa: BLE001
                    bad.setdefault("catalogo_roto_sin_excepcion", f"{text!r}@{cur}: {exc!r}")
        n = len(text)
        if complete(text, -5, _Dirty(), eng) != complete(text, 0, _Dirty(), eng):
            bad.setdefault("cursor_negativo_se_recorta", repr(text))
        if complete(text, n + 50, _Dirty(), eng) != complete(text, n, _Dirty(), eng):
            bad.setdefault("cursor_grande_se_recorta", repr(text))
    for eng in ENGINES:
        for t in FIXED:
            text, cur = t.replace("|", "", 1), t.index("|")
            out = complete(text, cur, _Dirty(), eng, limit=200)
            keys = [(c.kind, c.insert) for c in out]
            if len(keys) != len(set(keys)):
                bad.setdefault("sin_duplicados_catalogo_sucio", t)
            if any(not isinstance(c.label, str) or not c.label for c in out):
                bad.setdefault("etiquetas_validas", t)
            kinds = {c.kind for c in complete(text, cur, _Raising(), eng, limit=200)}
            if kinds & {CompletionKind.COLUMN, CompletionKind.DATABASE}:
                bad.setdefault("catalogo_roto_no_inventa", t)
    out = complete("SELECT  FROM a, b", 7, _Dirty(), Engine.MYSQL)
    cols = [c.insert for c in out if c.kind is CompletionKind.COLUMN]
    ok = cols == ["x", "id"]
    for n, info in bad.items():
        print(f"  contraejemplo {n}: {info}", file=sys.stderr)
    names = (
        "catalogo_roto_sin_excepcion",
        "cursor_negativo_se_recorta",
        "cursor_grande_se_recorta",
        "sin_duplicados_catalogo_sucio",
        "etiquetas_validas",
        "catalogo_roto_no_inventa",
    )
    res = {f"robusto:{n}": n not in bad for n in names}
    res["robusto:columnas_sin_repetir"] = ok
    return res


def perf_catalog() -> MemoryCatalog:
    data: dict[str, dict[str, list[str]]] = {"app": {}, "log": {}}
    for i in range(500):
        data["app" if i % 5 else "log"][f"tabla_{i:03d}"] = [f"col_{i:03d}_{j}" for j in range(10)]
    data["app"]["ancha"] = [f"campo_{j:04d}" for j in range(5000)]
    return MemoryCatalog(data, "app")


def perf(calls: int = 300) -> dict[str, float]:
    cat = perf_catalog()
    texts = [
        "SELECT | FROM tabla_001 t1 JOIN tabla_002 t2 ON 1=1 JOIN tabla_003 t3 ON 1=1",
        "SELECT t1.col_00| FROM tabla_001 t1",
        "SELECT * FROM tabla_|",
        "SELECT * FROM |",
        "SELECT * FROM tabla_001 WHERE col_001_1 = 1 AND col|",
        "SELECT * FROM tabla_001 t JOIN tabla_002 u ON t.col_001_0 = u.|",
        "sel|",
        "SELECT * FROM tabla_001 WH|",
        "SELECT | FROM ancha",
        "SELECT camp| FROM ancha a JOIN tabla_001 t ON 1=1",
    ]
    lat: list[float] = []
    for i in range(calls):
        t, c = texts[i % len(texts)].replace("|", "", 1), texts[i % len(texts)].index("|")
        t0 = time.perf_counter()
        complete(t, c, cat, ENGINES[i % 3])
        lat.append((time.perf_counter() - t0) * 1000)
    lat.sort()
    return {
        "p50_ms": statistics.median(lat),
        "p95_ms": lat[int(len(lat) * 0.95) - 1],
        "max_ms": lat[-1],
        **mongo_evals.perf(calls),
    }


def run(texts: int = TEXTS, robust: int = 150) -> dict[str, Any]:
    checks, info = corpus_checks()
    checks.update(property_checks(texts))
    checks.update(robust_checks(robust))
    checks.update(mongo_evals.checks(max(60, texts // 3), max(10, robust)))
    failed = [k for k, v in checks.items() if not v]
    return {
        "total": len(checks),
        "passed": len(checks) - len(failed),
        "rate": (len(checks) - len(failed)) / len(checks),
        "threshold": THRESHOLD,
        "failed": failed,
        **info,
    }


def main() -> int:
    report = run()
    p = perf()
    report["perf"] = p
    report["perf_ok"] = p["p95_ms"] < P95_MS and p["mongo_p95_ms"] < P95_MS
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({**report, "ts": datetime.now(UTC).isoformat()}, ensure_ascii=False) + "\n"
        )
    print(
        f"completion evals: {report['passed']}/{report['total']} "
        f"(umbral {report['threshold']:.0%}); "
        f"ambiguos top5 {report['ambiguous_rate']:.1%} de {report['ambiguous_total']}; "
        f"corpus {report['corpus_total']}"
    )
    print(
        f"rendimiento: p50 {p['p50_ms']:.2f} ms, p95 {p['p95_ms']:.2f} ms, "
        f"max {p['max_ms']:.2f} ms (límite p95 {P95_MS:.0f}); "
        f"mongodb p95 {p['mongo_p95_ms']:.2f} ms"
    )
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    ok = report["rate"] >= report["threshold"] and report["perf_ok"]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

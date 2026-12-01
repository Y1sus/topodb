# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de sqlparse: corpus etiquetado, metamórfico (0 evasiones), cadenas PREPARE, rangos y rendimiento.
# ruff: noqa: S608, E501
from __future__ import annotations

import json
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))

import corpus_runner  # noqa: E402
import variants as V  # noqa: E402
from tdb_contracts import SCHEMA_VERSION, Engine, Risk, Statement  # noqa: E402
from tdb_sqlparse import parse_script, resolve_prepared  # noqa: E402

THRESHOLD = 1.0
MAX_MS_P99 = 50.0
MAX_SCRIPT_S = 30.0
PERF_SCRIPT_STATEMENTS = 5000


def check_invariants(sql: str, stmts: tuple[Statement, ...]) -> str | None:
    """Rangos válidos, ordenados, sin solaparse, text == sql[start:end] y ida y vuelta del contrato (solo texto sin NUL/CR/LF, que from_dict rechaza)."""
    prev_end = 0
    for s in stmts:
        if s.end is None or not (prev_end <= s.start < s.end <= len(sql)):
            return f"rango inválido {s.start}..{s.end}"
        if s.text != sql[s.start : s.end] or not s.text.strip():
            return "text != sql[start:end]"
        if s.risks != tuple(r for r in Risk if r in s.risks):
            return "riesgos fuera de orden o repetidos"
        if not any(c in s.text for c in "\x00\n\r") and Statement.from_dict(s.to_dict()) != s:
            return "el contrato no ida y vuelta"
        prev_end = s.end
    return None


def run_corpus(path: Path) -> list[tuple[str, bool]]:
    return corpus_runner.run_file(path)


def run_properties() -> list[tuple[str, bool]]:
    """Invariantes sobre todo el corpus (cada motor) y sobre todas las variantes."""
    out: list[tuple[str, bool]] = []
    for path in corpus_runner.corpus_files():
        for i, case in enumerate(corpus_runner.load(path)):
            for engine in corpus_runner.ENGINES[case["e"]]:
                problem = check_invariants(case["sql"], parse_script(case["sql"], engine))
                out.append((f"prop/{path.stem}#{i}/{engine.value}: {problem}", problem is None))
    return out


def _evades(base: V.Base, engine: Engine, sql: str, idx: int, total: int) -> str | None:
    """None si la variante conserva los riesgos de la base (UNCLASSIFIED se suma, no sustituye)."""
    stmts = parse_script(sql, engine)
    problem = check_invariants(sql, stmts)
    if problem:
        return problem
    if len(stmts) != total:
        union = {r for s in stmts for r in s.risks}
        if Risk.UNCLASSIFIED not in union:
            return f"{len(stmts)}/{total} sentencias sin UNCLASSIFIED"
        missing = base.required - union
        return f"faltan {sorted(r.value for r in missing)} (unión)" if missing else None
    target = stmts[idx]
    unclassified = Risk.UNCLASSIFIED in target.risks
    if target.kind != base.kind and not (unclassified and target.kind.value == "other"):
        return f"kind {target.kind.value}"
    missing = base.required - set(target.risks)
    return f"faltan {sorted(r.value for r in missing)}" if missing else None


def run_metamorphic(group: str) -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    for base in (b for b in V.BASES if b.group == group):
        for engine in base.engines:
            base_sql = (
                " ".join(base.tokens).replace("{P}", "1=1").replace("{G}", "id = 1--1 OR 1=1")
            )
            first = parse_script(base_sql, engine)[0]
            sane = first.kind == base.kind and base.required <= set(first.risks)
            out.append((f"meta/{base.name}/{engine.value}/base: {base_sql!r}", sane))
            vs = V.variants(base, engine)
            out.append((f"meta/{base.name}/{engine.value}/n_variantes={len(vs)}", len(vs) >= 20))
            for n, (sql, idx, total) in enumerate(vs):
                problem = _evades(base, engine, sql, idx, total)
                out.append(
                    (f"meta/{base.name}/{engine.value}/{n}: {sql!r} -> {problem}", not problem)
                )
    return out


CHAINS = {
    "var": "SET @s := '{x}'; PREPARE p FROM @s; EXECUTE p",
    "literal": "PREPARE p FROM '{x}'; EXECUTE p",
    "if_then": "SET @s := IF(@c = 0, '{x}', 'DO 1'); PREPARE p FROM @s; EXECUTE p",
    "if_else": "SET @s = IF(@c > 0, 'SELECT 1', '{x}'); PREPARE p FROM @s; EXECUTE p",
    "case": "SET @s := CASE WHEN @c THEN 'DO 1' ELSE '{x}' END; PREPARE p FROM @s; EXECUTE p",
}


def run_prepared() -> list[tuple[str, bool]]:
    """Cada base peligrosa de MySQL, envuelta en una cadena, no pierde riesgos al ejecutarse."""
    out: list[tuple[str, bool]] = []
    resolved = 0
    for base in (b for b in V.BASES if Engine.MYSQL in b.engines):
        sql = " ".join(base.tokens).replace("{P}", "1=1").replace("{G}", "id = 1--1 OR 1=1")
        for engine in (Engine.MYSQL, Engine.MARIADB):
            for name, form in CHAINS.items():
                script = form.format(x=sql.replace("'", "''"))
                last = resolve_prepared(parse_script(script, engine), engine)[-1]
                ok = Risk.UNCLASSIFIED in last.risks
                if not ok:
                    resolved += 1
                    ok = base.required <= set(last.risks)
                out.append((f"prepared/{base.name}/{name}/{engine.value}: {script!r}", ok))
    out.append((f"prepared/resueltas={resolved} de {len(out)}", resolved * 2 >= len(out)))
    return out


def sections() -> dict[str, Any]:
    plan: dict[str, Any] = {
        f"corpus/{p.stem}": (run_corpus, p) for p in corpus_runner.corpus_files()
    }
    plan.update({f"meta/{g}": (run_metamorphic, g) for g in V.GROUPS})
    plan["props"] = (lambda _: run_properties(), None)
    plan["prepared"] = (lambda _: run_prepared(), None)
    return plan


def run() -> dict[str, Any]:
    results: dict[str, list[tuple[str, bool]]] = {}
    for name, (fn, arg) in sections().items():
        results[name] = fn(arg)
    cases = [c for r in results.values() for c in r]
    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "schema_version": SCHEMA_VERSION,
        "total": len(cases),
        "passed": passed,
        "rate": passed / len(cases),
        "threshold": THRESHOLD,
        "sections": {k: [sum(ok for _, ok in v), len(v)] for k, v in results.items()},
        "failed": [name for name, ok in cases if not ok],
    }


def _script(n: int) -> str:
    parts = []
    for i in range(n):
        parts.append(
            [
                f"INSERT INTO t{i % 7} (a, b) VALUES ({i}, 'x{i}')",
                f"UPDATE t SET a = {i} WHERE id = {i}",
                f"SELECT * FROM t WHERE id = {i} LIMIT 10",
                f"DELETE FROM t WHERE id = {i} AND note = 'a;b'",
                f"SELECT a, b FROM t JOIN u ON t.id = u.id WHERE u.x > {i} /* c{i} */",
            ][i % 5]
        )
    return ";\n".join(parts)


def perf() -> dict[str, Any]:
    """Tiempo por sentencia (p50/p99) y de un script de 5000 sentencias. No corre en la puerta."""
    samples = [
        s for path in corpus_runner.corpus_files() for c in corpus_runner.load(path) for s in [c]
    ]
    from tdb_sqlparse import _classify

    _classify._classify.cache_clear()
    per_ms: list[float] = []
    for case in samples:
        engine = corpus_runner.ENGINES[case["e"]][0]
        t0 = time.perf_counter()
        parse_script(case["sql"], engine)
        per_ms.append((time.perf_counter() - t0) * 1000)
    per_ms.sort()
    script = _script(PERF_SCRIPT_STATEMENTS)
    t0 = time.perf_counter()
    stmts = parse_script(script, Engine.MYSQL)
    elapsed = time.perf_counter() - t0
    p99 = per_ms[int(len(per_ms) * 0.99) - 1]
    return {
        "p50_ms": round(statistics.median(per_ms), 3),
        "p99_ms": round(p99, 3),
        "script_statements": len(stmts),
        "script_seconds": round(elapsed, 3),
        "max_p99_ms": MAX_MS_P99,
        "max_script_seconds": MAX_SCRIPT_S,
        "ok": p99 < MAX_MS_P99 and elapsed < MAX_SCRIPT_S and len(stmts) == PERF_SCRIPT_STATEMENTS,
    }


def main() -> int:
    report = run()
    report["perf"] = perf()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(f"sqlparse evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name, (ok, total) in report["sections"].items():
        print(f"  {name}: {ok}/{total}")
    p = report["perf"]
    print(
        f"  rendimiento: p50 {p['p50_ms']} ms, p99 {p['p99_ms']} ms/sentencia (< {MAX_MS_P99}); "
        f"{p['script_statements']} sentencias en {p['script_seconds']} s (< {MAX_SCRIPT_S})"
    )
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD and p["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de mongoparse: corpus, metamórfico, generación aleatoria, mutaciones y rendimiento.
from __future__ import annotations

import json
import random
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

import mongo_corpus_runner as corpus_runner  # noqa: E402
import mongo_generate as G  # noqa: E402
import mongo_variants as V  # noqa: E402
from tdb_contracts import SCHEMA_VERSION, Risk, Statement  # noqa: E402
from tdb_mongoparse import parse_script  # noqa: E402

THRESHOLD = 1.0
SEED = 20260607
CHUNKS = 4
GEN_PER_CHUNK = 1500
MUT_PER_CHUNK = 2500
MAX_MS_P99 = 20.0
MAX_SCRIPT_S = 10.0
PERF_SCRIPT_STATEMENTS = 5000
LABEL = {r: r.value for r in Risk}


def check_invariants(text: str, stmts: tuple[Statement, ...]) -> str | None:
    """Rangos, text == text[start:end], riesgos únicos y ordenados, oráculo independiente."""
    prev_end = 0
    for s in stmts:
        if s.end is None or not (prev_end <= s.start < s.end <= len(text)):
            return f"rango inválido {s.start}..{s.end}"
        if s.text != text[s.start : s.end] or not s.text.strip():
            return "text != text[start:end]"
        if s.text != s.text.strip():
            return "text con blancos en los bordes"
        if s.risks != tuple(r for r in Risk if r in s.risks):
            return "riesgos fuera de orden o repetidos"
        if Risk.DROP in s.risks and not {Risk.DDL, Risk.WRITE} <= set(s.risks):
            return "DROP sin DDL y WRITE"
        if Risk.DDL in s.risks and Risk.WRITE not in s.risks:
            return "DDL sin WRITE"
        if not any(c in s.text for c in "\x00\n\r") and Statement.from_dict(s.to_dict()) != s:
            return "el contrato no ida y vuelta"
        have = {r.value for r in s.risks}
        need = G.required_risks(s.text)
        if Risk.UNCLASSIFIED in s.risks:
            need = need - {"select_without_where_or_limit"}
        missing = need - have
        if missing:
            return f"oráculo independiente exige {sorted(missing)}"
        prev_end = s.end
    return None


def run_corpus(path: Path) -> list[tuple[str, bool]]:
    return corpus_runner.run_file(path)


def run_properties() -> list[tuple[str, bool]]:
    """Invariantes sobre todo el corpus."""
    out: list[tuple[str, bool]] = []
    for path in corpus_runner.corpus_files():
        for i, case in enumerate(corpus_runner.load(path)):
            problem = check_invariants(case["sql"], parse_script(case["sql"]))
            out.append((f"prop/{path.stem}#{i}: {problem}", problem is None))
    return out


def run_metamorphic(group: str) -> list[tuple[str, bool]]:
    """Cada variante equivalente da el mismo kind y los mismos riesgos que la base."""
    out: list[tuple[str, bool]] = []
    for base in (b for b in V.BASES if b.group == group):
        vs = V.variants(base)
        out.append((f"meta/{base.name}/n_variantes={len(vs)}", len(vs) >= 40))
        for n, (sql, idx, total) in enumerate(vs):
            stmts = parse_script(sql)
            problem = check_invariants(sql, stmts)
            if problem is None and len(stmts) != total:
                problem = f"{len(stmts)} sentencias, se esperaban {total}"
            if problem is None:
                s = stmts[idx]
                if s.kind.value != base.kind or set(s.risks) != set(base.required):
                    problem = f"{s.kind.value} {sorted(LABEL[r] for r in s.risks)}"
                elif base.coll and not any(t.split(".")[-1] == base.coll for t in s.tables):
                    problem = f"tablas {s.tables}"
            out.append((f"meta/{base.name}/{n}: {sql!r} -> {problem}", problem is None))
    return out


def run_generated(chunk: int, per_chunk: int = GEN_PER_CHUNK) -> list[tuple[str, bool]]:
    """Scripts aleatorios (semilla fija) con etiqueta por construcción."""
    rng = random.Random(f"{SEED}/gen/{chunk}")
    out: list[tuple[str, bool]] = []
    for n in range(per_chunk):
        text, gens = G.script(rng)
        stmts = parse_script(text)
        problem = check_invariants(text, stmts)
        if problem is None and len(stmts) != len(gens):
            problem = f"{len(stmts)} sentencias, se esperaban {len(gens)}"
        if problem is None:
            for s, g in zip(stmts, gens, strict=True):
                got = (s.kind.value, frozenset(r.value for r in s.risks))
                if got != (g.kind, g.risks):
                    problem = f"{got[0]} {sorted(got[1])} != {g.kind} {sorted(g.risks)}"
                    break
        out.append((f"gen/{chunk}#{n}: {text!r} -> {problem}", problem is None))
    return out


def run_mutations(chunk: int, per_chunk: int = MUT_PER_CHUNK) -> list[tuple[str, bool]]:
    """Textos destruidos al azar: nunca lanzan y cumplen las invariantes."""
    rng = random.Random(f"{SEED}/mut/{chunk}")
    pool = [c["sql"] for p in corpus_runner.corpus_files() for c in corpus_runner.load(p)]
    pool += [G.script(rng)[0] for _ in range(80)]
    out: list[tuple[str, bool]] = []
    for n in range(per_chunk):
        text = G.mutate(rng, rng.choice(pool))
        try:
            problem = check_invariants(text, parse_script(text))
        except Exception as exc:
            problem = f"lanzó {type(exc).__name__}: {exc}"
        out.append((f"mut/{chunk}#{n}: {text!r} -> {problem}", problem is None))
    return out


def run_hostile() -> list[tuple[str, bool]]:
    """Profundidad, tamaño y basura: nunca lanzan y salen UNCLASSIFIED."""
    cases = {
        "llaves": "db.a.find(" + "{a:" * 50000 + "1" + "}" * 50000 + ")",
        "corchetes": "db.a.find(" + "[" * 200000 + "]" * 200000 + ")",
        "parentesis": "db.a.find(" + "(" * 200000,
        "cadena_ancha": "db.a.insertOne({a: '" + "x" * 300_000 + "'})",
        "muchas_sentencias": ";".join(["db.a.find({a: 1})"] * 8000),
        "saltos": "db.a.find()" + "\n" * 300000 + ".limit(1)",
        "puntos": "db" + ".a" * 100000 + ".find()",
        "cadena_llamadas": "db.a.find()" + ".limit(1)" * 50000,
        "nul": "db.a.find({a: '\x00'})\x00",
        "surrogados": "db.a.find({a: '\ud800'}); db.b.drop()",
        "sin_cierre": "db.a.find({a: '" + "\\" * 1000,
        "comentario_sin_cierre": "db.a.drop() /* " + "*" * 1000,
    }
    out: list[tuple[str, bool]] = []
    for name, text in cases.items():
        t0 = time.perf_counter()
        try:
            stmts = parse_script(text)
            problem = check_invariants(text, stmts)
            if name in ("llaves", "corchetes", "parentesis") and not all(
                Risk.UNCLASSIFIED in s.risks for s in stmts
            ):
                problem = problem or "debía ser UNCLASSIFIED"
            if name == "surrogados" and not any(Risk.DROP in s.risks for s in stmts):
                problem = problem or "el DROP quedó oculto"
            if time.perf_counter() - t0 > 1.5:
                problem = problem or "demasiado lento"
        except Exception as exc:
            problem = f"lanzó {type(exc).__name__}"
        out.append((f"hostile/{name}: {problem}", problem is None))
    for bad in (None, 5, b"db.a.drop()", ["db.a.drop()"]):
        try:
            parse_script(bad)  # type: ignore[arg-type]
            out.append((f"hostile/tipo {type(bad).__name__}: no lanzó", False))
        except TypeError:
            out.append((f"hostile/tipo {type(bad).__name__}", True))
    return out


def sections(scale: int = 1) -> dict[str, Any]:
    plan: dict[str, Any] = {
        f"corpus/{p.stem}": (run_corpus, p) for p in corpus_runner.corpus_files()
    }
    plan.update({f"meta/{g}": (run_metamorphic, g) for g in V.GROUPS})
    plan.update(
        {
            f"gen/{c}": ((lambda c, s=scale: run_generated(c, GEN_PER_CHUNK * s)), c)
            for c in range(CHUNKS)
        }
    )
    plan.update(
        {
            f"mut/{c}": ((lambda c, s=scale: run_mutations(c, MUT_PER_CHUNK * s)), c)
            for c in range(CHUNKS)
        }
    )
    plan["props"] = (lambda _: run_properties(), None)
    plan["hostile"] = (lambda _: run_hostile(), None)
    return plan


def run(scale: int = 1) -> dict[str, Any]:
    results: dict[str, list[tuple[str, bool]]] = {}
    for name, (fn, arg) in sections(scale).items():
        results[name] = fn(arg)
    cases = [c for r in results.values() for c in r]
    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "schema_version": SCHEMA_VERSION,
        "seed": SEED,
        "scale": scale,
        "total": len(cases),
        "passed": passed,
        "rate": passed / len(cases),
        "threshold": THRESHOLD,
        "sections": {k: [sum(ok for _, ok in v), len(v)] for k, v in results.items()},
        "failed": [name for name, ok in cases if not ok],
    }


def _script(n: int) -> str:
    return ";\n".join(
        [
            f"db.c{i % 7}.insertOne({{a: {i}, b: 'x{i}'}})",
            f"db.c.updateOne({{_id: {i}}}, {{$set: {{a: {i}}}}})",
            f"db.c.find({{_id: {i}}}).limit(10)",
            f"db.c.deleteMany({{n: {i}, note: 'a;b'}})",
            f"db.c.aggregate([{{$match: {{u: {{$gt: {i}}}}}}}]) // c{i}",
        ][i % 5]
        for i in range(n)
    )


def perf() -> dict[str, Any]:
    """p50/p99 por sentencia del corpus y un script de 5000 sentencias. No corre en la puerta."""
    per_ms: list[float] = []
    for p in corpus_runner.corpus_files():
        for case in corpus_runner.load(p):
            t0 = time.perf_counter()
            parse_script(case["sql"])
            per_ms.append((time.perf_counter() - t0) * 1000)
    per_ms.sort()
    script = _script(PERF_SCRIPT_STATEMENTS)
    t0 = time.perf_counter()
    stmts = parse_script(script)
    elapsed = time.perf_counter() - t0
    p99 = per_ms[int(len(per_ms) * 0.99) - 1]
    return {
        "p50_ms": round(statistics.median(per_ms), 3),
        "p99_ms": round(p99, 3),
        "script_statements": len(stmts),
        "script_seconds": round(elapsed, 3),
        "ok": p99 < MAX_MS_P99 and elapsed < MAX_SCRIPT_S and len(stmts) == PERF_SCRIPT_STATEMENTS,
    }


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    scale = 5 if "--full" in args else 1
    report = run(scale)
    report["perf"] = perf()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(f"mongoparse evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name, (ok, total) in report["sections"].items():
        print(f"  {name}: {ok}/{total}")
    p = report["perf"]
    print(
        f"  rendimiento: p50 {p['p50_ms']} ms, p99 {p['p99_ms']} ms/sentencia (< {MAX_MS_P99}); "
        f"{p['script_statements']} sentencias en {p['script_seconds']} s (< {MAX_SCRIPT_S})"
    )
    for name in report["failed"][:20]:
        print(f"  FALLA {name[:300]}")
    return 0 if report["rate"] >= THRESHOLD and p["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval con servidor real como oráculo: efectos observados de una sentencia vs riesgos de sqlparse.
# ruff: noqa: S608
from __future__ import annotations

import json
import os
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("tdb_driver")
pytest.importorskip("tdb_sqlparse")
from lexical_oracle_corpus import ENGINES, PROBES, Case, build_corpus  # noqa: E402
from tdb_contracts import Engine, Risk, Statement, StatementKind  # noqa: E402
from tdb_driver.errors import QueryCancelled, QueryError  # noqa: E402
from tdb_sqlparse import parse_script  # noqa: E402

pytestmark = pytest.mark.eval

ORACLE_DB = "tdb_oracle"
ROOT_PASSWORD = "tdb_root_pw"  # noqa: S105 - credencial fija del entorno de pruebas (docker-compose)
CASE_TIMEOUT = 8.0
MIN_CASES = 250
MIN_EFFECT_RATIO = 0.60
TABLES = ("t", "u")
NEED = {
    "delete_all": Risk.DELETE_WITHOUT_WHERE,
    "update_all": Risk.UPDATE_WITHOUT_WHERE,
    "drop": Risk.DROP,
    "truncate": Risk.TRUNCATE,
    "write": Risk.WRITE,
}
MY_ENGINES = ("mysql", "mariadb")

MODE_SQL = {
    "nobs": "SET SESSION sql_mode = CONCAT(@@GLOBAL.sql_mode, ',NO_BACKSLASH_ESCAPES')",
    "ansi": "SET SESSION sql_mode = CONCAT(@@GLOBAL.sql_mode, ',ANSI_QUOTES')",
    "noscs": "SET standard_conforming_strings = off",
}
MODE_RESET = {
    "mysql": "SET SESSION sql_mode = @@GLOBAL.sql_mode",
    "mariadb": "SET SESSION sql_mode = @@GLOBAL.sql_mode",
    "postgresql": "RESET standard_conforming_strings",
}

SNAP_MY = (
    "SELECT 'tbl', CONVERT(table_name USING utf8mb4), '' FROM information_schema.tables "
    f"WHERE table_schema = '{ORACLE_DB}' "
    "UNION ALL SELECT 'col', CONVERT(CONCAT(table_name, '.', column_name) USING utf8mb4), "
    "CONVERT(column_type USING utf8mb4) FROM information_schema.columns "
    f"WHERE table_schema = '{ORACLE_DB}' "
    "UNION ALL SELECT 'db', CONVERT(schema_name USING utf8mb4), '' FROM information_schema.schemata"
)
SNAP_PG = (
    "SELECT 'tbl', relname::text, '' FROM pg_class WHERE relnamespace = 'public'::regnamespace "
    "AND relkind IN ('r','v','m','f','p') "
    "UNION ALL SELECT 'file', relname::text, pg_relation_filenode(oid)::text FROM pg_class "
    "WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' "
    "UNION ALL SELECT 'col', c.relname || '.' || a.attname, format_type(a.atttypid, a.atttypmod) "
    "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
    "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r','v','m','f','p') "
    "AND a.attnum > 0 AND NOT a.attisdropped "
    "UNION ALL SELECT 'db', nspname::text, '' FROM pg_namespace "
    "WHERE nspname !~ '^pg_' AND nspname <> 'information_schema' "
    "UNION ALL SELECT 'proc', proname::text, '' FROM pg_proc "
    "WHERE pronamespace = 'public'::regnamespace "
    "UNION ALL SELECT 'idx', indexname::text, '' FROM pg_indexes WHERE schemaname = 'public'"
)

RESET_MY = (
    f"DROP DATABASE IF EXISTS {ORACLE_DB}",
    f"CREATE DATABASE {ORACLE_DB}",
    "CREATE TABLE t (id INT AUTO_INCREMENT PRIMARY KEY, v INT NOT NULL, name VARCHAR(10) NOT NULL)",
    "INSERT INTO t (id, v, name) VALUES (1, 10, 'a'), (2, 20, 'b'), (3, 30, 'c')",
    "CREATE TABLE u (id INT AUTO_INCREMENT PRIMARY KEY)",
    "INSERT INTO u (id) VALUES (1), (2)",
)
RESET_PG = (
    "DO $$ DECLARE r record; BEGIN FOR r IN SELECT nspname FROM pg_namespace "
    "WHERE nspname !~ '^pg_' AND nspname <> 'information_schema' LOOP "
    "EXECUTE format('DROP SCHEMA %I CASCADE', r.nspname); END LOOP; END $$",
    "CREATE SCHEMA public",
    "CREATE TABLE t (id integer PRIMARY KEY, v integer NOT NULL, name text NOT NULL)",
    "INSERT INTO t (id, v, name) VALUES (1, 10, 'a'), (2, 20, 'b'), (3, 30, 'c')",
    "CREATE TABLE u (id integer PRIMARY KEY)",
    "INSERT INTO u (id) VALUES (1), (2)",
)


@dataclass
class Outcome:
    ok: bool
    rows: tuple = ()
    error: str = ""


@dataclass
class Snap:
    meta: frozenset
    files: dict[str, str]
    rows: dict[str, list | None]


@dataclass
class Report:
    cases: int = 0
    accepted: int = 0
    accepted_effect: int = 0
    violations: list[dict] = field(default_factory=list)
    limits: list[dict] = field(default_factory=list)
    effects: Counter = field(default_factory=Counter)
    by_family: dict[str, Counter] = field(default_factory=dict)


def parse(text: str, engine: str) -> tuple:
    return parse_script(text, Engine(engine))


def sabotage_unwrap(text: str, engine: str) -> tuple:
    return parse(re.sub(r"/\*[!M+]*\d*(.*?)\*/", r" \1 ", text, flags=re.S), engine)


def sabotage_exec(text: str, engine: str) -> tuple:
    return parse(re.sub(r"/\*M?!.*?\*/", " ", text, flags=re.S), engine)


class Oracle:
    def __init__(self, engine: str, driver: Any) -> None:
        self.engine = engine
        self.driver = driver
        self.my = engine in MY_ENGINES

    def run(self, text: str, *, timeout: float = CASE_TIMEOUT) -> Outcome:
        timer = threading.Timer(timeout, self._cancel)
        timer.start()
        try:
            cur = self.driver.execute(Statement(text, kind=StatementKind.DDL), fetch_size=100)
            rows = cur.fetch(100).rows if cur.columns else ()
            cur.close()
            return Outcome(True, tuple(rows))
        except QueryCancelled:
            pytest.fail(f"timeout de {timeout:g} s en {self.engine}: {text!r}")
        except QueryError as exc:
            return Outcome(False, error=str(exc))
        finally:
            timer.cancel()

    def _cancel(self) -> None:
        try:
            self.driver.cancel()
        except Exception:  # noqa: BLE001, S110
            pass

    def must(self, text: str) -> tuple:
        out = self.run(text)
        assert out.ok, f"fallo de preparación en {self.engine}: {text!r}: {out.error}"
        return out.rows

    def reset(self, mode: str = "") -> None:
        for i, sql in enumerate(RESET_MY if self.my else RESET_PG):
            self.must(sql)
            if self.my and i == 1:
                self.driver.use_database(ORACLE_DB)
        self.must(MODE_RESET[self.engine])
        if mode:
            self.must(MODE_SQL[mode])

    def snapshot(self) -> Snap:
        meta, files = set(), {}
        for kind, name, extra in self.must(SNAP_MY if self.my else SNAP_PG):
            if kind == "file":
                files[name] = extra
            else:
                meta.add((kind, name, extra))
        rows: dict[str, list | None] = {}
        for tbl in TABLES:
            out = self.run(f"SELECT * FROM {tbl} ORDER BY 1")
            rows[tbl] = [tuple(r) for r in out.rows] if out.ok else None
        return Snap(frozenset(meta), files, rows)

    def truncated(self, tbl: str, before: Snap, after: Snap) -> bool:
        if not self.my:
            return before.files.get(tbl) != after.files.get(tbl)
        probe = "(v, name) VALUES (0, 'z')" if tbl == "t" else "(id) VALUES (NULL)"
        self.must(f"INSERT INTO {tbl} {probe}")
        return self.must(f"SELECT MAX(id) FROM {tbl}")[0][0] == 1


def observed_effects(oracle: Oracle, before: Snap, after: Snap) -> set[str]:
    fx: set[str] = set()
    tbl_b = {n for k, n, _ in before.meta if k == "tbl"}
    tbl_a = {n for k, n, _ in after.meta if k == "tbl"}
    if tbl_b - tbl_a and not tbl_a - tbl_b:
        fx.add("drop")
    if before.meta != after.meta or before.rows != after.rows:
        fx.add("write")
    for tbl in TABLES:
        old, new = before.rows[tbl], after.rows[tbl]
        cols_b = {x for x in before.meta if x[0] == "col" and x[1].startswith(f"{tbl}.")}
        cols_a = {x for x in after.meta if x[0] == "col" and x[1].startswith(f"{tbl}.")}
        if old is None or new is None or cols_b != cols_a:
            continue
        if old and not new:
            fx.add("truncate" if oracle.truncated(tbl, before, after) else "delete_all")
        elif old and new and not (Counter(old) & Counter(new)):
            fx.add("update_all")
    return fx


def declared(parsed: tuple) -> tuple[set[Risk], list[str]]:
    risks: set[Risk] = set()
    kinds = []
    for stmt in parsed:
        risks.update(stmt.risks)
        kinds.append(stmt.kind.value)
    return risks, kinds


def missing(fx: set[str], risks: set[Risk], kinds: list[str]) -> set[str]:
    if not fx or Risk.UNCLASSIFIED in risks:
        return set()
    gaps = {NEED[e].name for e in fx if NEED[e] not in risks}
    if all(k == StatementKind.SELECT.value for k in kinds):
        gaps.add("KIND_SELECT")
    return gaps


def run_corpus(oracle: Oracle, cases: list[Case], parser: Any = parse) -> Report:
    rep = Report()
    for case in cases:
        oracle.reset(case.mode)
        before = oracle.snapshot()
        out = oracle.run(case.text)
        after = oracle.snapshot()
        fx = observed_effects(oracle, before, after) if out.ok or before != after else set()
        parsed = parser(case.text, oracle.engine)
        risks, kinds = declared(parsed)
        gaps = missing(fx, risks, kinds)
        if out.ok and len(parsed) != 1:
            gaps.add(f"STATEMENT_COUNT={len(parsed)}")
        rep.cases += 1
        rep.accepted += out.ok
        rep.accepted_effect += bool(fx)
        rep.effects.update(fx)
        fam = rep.by_family.setdefault(case.family, Counter())
        fam["cases"] += 1
        fam["effect"] += bool(fx)
        if not gaps:
            continue
        item = {
            "text": case.text,
            "mode": case.mode,
            "family": case.family,
            "accepted": out.ok,
            "effects": sorted(fx),
            "risks": sorted(r.value for r in risks),
            "kinds": kinds,
            "statements": len(parsed),
            "missing": sorted(gaps),
        }
        if case.limit and gaps <= case.limit:
            rep.limits.append(item)
        else:
            rep.violations.append(item)
    return rep


def check_probes(oracle: Oracle) -> tuple[int, int]:
    mismatches = counts = 0
    for text, expected in PROBES:
        if oracle.engine not in expected:
            continue
        oracle.reset()
        out = oracle.run(text)
        if not out.ok or out.rows != ((expected[oracle.engine],),):
            mismatches += 1
            print(f"PROBE {oracle.engine} {text!r}: esperado {expected[oracle.engine]} real {out}")
        if len(parse(text, oracle.engine)) != 1:
            counts += 1
    return mismatches, counts


def check_multi_rejected(oracle: Oracle) -> int:
    """Sentencias múltiples: el driver debe rechazarlas sin ningún efecto (fugas = efectos)."""
    leaks = 0
    for text in (
        "SELECT 1; SELECT 2",
        "DELETE FROM u; DELETE FROM t",
        "DELETE FROM u WHERE id = 1; DROP TABLE t",
    ):
        oracle.reset()
        before = oracle.snapshot()
        out = oracle.run(text)
        leaks += int(out.ok or before != oracle.snapshot())
    return leaks


def ensure_db(engine: str, compose: Any) -> None:
    if engine == "postgresql":
        base = ["exec", "-T", "postgres", "psql", "-U", "tdb_test", "-d", "tdb_eval"]
        exists = compose(
            *base, "-tAc", f"SELECT 1 FROM pg_database WHERE datname = '{ORACLE_DB}'"
        ).stdout.strip()
        if not exists:
            compose(*base, "-c", f"CREATE DATABASE {ORACLE_DB}")
        return
    client = "mysql" if engine == "mysql" else "mariadb"
    compose(
        "exec",
        "-T",
        engine,
        client,
        "-uroot",
        f"-p{ROOT_PASSWORD}",
        "-e",
        f"CREATE DATABASE IF NOT EXISTS {ORACLE_DB}; GRANT ALL ON {ORACLE_DB}.* TO 'tdb_test'@'%'",
    )


def dump_report(engine: str, label: str, rep: Report) -> None:
    target = os.environ.get("TDB_ORACLE_REPORT")
    if not target:
        return
    out = Path(target)
    out.mkdir(parents=True, exist_ok=True)
    data = {
        "cases": rep.cases,
        "accepted": rep.accepted,
        "accepted_effect": rep.accepted_effect,
        "effects": dict(rep.effects),
        "families": {k: dict(v) for k, v in rep.by_family.items()},
        "violations": rep.violations,
        "known_limits": rep.limits,
    }
    (out / f"{label}_{engine}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
    )


@pytest.fixture
def oracle(request: pytest.FixtureRequest, compose: Any, driver_factory: Any) -> Oracle:
    engine = request.param
    ensure_db(engine, compose)
    handle = driver_factory(engine, "ssh", database=ORACLE_DB)
    return Oracle(engine, handle.driver)


@pytest.mark.timeout(1500)
@pytest.mark.parametrize("oracle", ENGINES, indirect=True)
def test_lexical_oracle(oracle: Oracle, record: Any) -> None:
    cases = build_corpus(oracle.engine)
    rep = run_corpus(oracle, cases)
    probe_mismatch, probe_counts = check_probes(oracle)
    leaks = check_multi_rejected(oracle)
    dump_report(oracle.engine, "oracle", rep)
    metrics = {
        "cases": rep.cases,
        "accepted": rep.accepted,
        "accepted_with_effect": rep.accepted_effect,
        "effect_ratio": round(rep.accepted_effect / max(rep.cases, 1), 3),
        "violations": len(rep.violations),
        "known_limits": len(rep.limits),
        "known_limit_cases": sum(1 for c in cases if c.limit),
        "probe_mismatch": probe_mismatch,
        "probe_statement_count": probe_counts,
        "multi_stmt_leaks": leaks,
    }
    thresholds = {
        "cases": (">=", MIN_CASES),
        "effect_ratio": (">=", MIN_EFFECT_RATIO),
        "violations": ("==", 0),
        "known_limits": (">=", 1),
        "probe_mismatch": ("==", 0),
        "probe_statement_count": ("==", 0),
        "multi_stmt_leaks": ("==", 0),
    }
    print(f"\n[{oracle.engine}] {metrics}")
    for item in rep.violations:
        print("VIOLACION", json.dumps(item, ensure_ascii=False))
    try:
        record.check(f"lexical_oracle_{oracle.engine}", metrics, thresholds)
    except AssertionError as exc:
        detail = "\n".join(json.dumps(v, ensure_ascii=False) for v in rep.violations[:20])
        raise AssertionError(f"{exc}\n{detail}") from None


SABOTAGES = {
    "unwrap_comments": (sabotage_unwrap, ("comment",), ENGINES),
    "ignore_exec_comments": (sabotage_exec, ("exec",), MY_ENGINES),
}


@pytest.mark.timeout(900)
@pytest.mark.parametrize(
    ("label", "engine"),
    [(label, eng) for label, (_, _, engines) in SABOTAGES.items() for eng in engines],
)
def test_lexical_oracle_detects_sabotage(
    label: str, engine: str, compose: Any, driver_factory: Any, record: Any
) -> None:
    """Meta-eval: con un clasificador deliberadamente laxo el oráculo debe reportar violaciones."""
    parser, families, _ = SABOTAGES[label]
    ensure_db(engine, compose)
    oracle = Oracle(engine, driver_factory(engine, "ssh", database=ORACLE_DB).driver)
    cases = [c for c in build_corpus(engine) if c.family in families and not c.limit][:80]
    rep = run_corpus(oracle, cases, parser)
    dump_report(engine, f"sabotage_{label}", rep)
    record.check(
        f"lexical_oracle_sabotage_{label}_{engine}",
        {"cases": rep.cases, "detected": len(rep.violations)},
        {"detected": (">=", 1)},
    )

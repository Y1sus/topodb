# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval metamórfico: sentencias base peligrosas y generador determinístico de variantes.
# ruff: noqa: S311, E501
from __future__ import annotations

import random
from dataclasses import dataclass, field

from tdb_contracts import Engine, Risk, StatementKind

SEED = 20260101
PER_BASE = 24
TAUTOLOGIES = ["1=1", "TRUE", "'a'='a'", "(1=1)", "NOT FALSE", "x = x", "1 IN (1)", "2>1", "1"]
MY_TAUTOLOGIES = ["a=1 || 1=1", "TRUE && TRUE", "!FALSE", "NOT 0", "CAST(1 AS SIGNED) = 1"]
PG_TAUTOLOGIES = ["TRUE::boolean", "1::int = 1"]
SEPARATORS = [" ", "  ", "\t", "\n", "\r\n", " \n\t ", "/**/", " /* c */ ", " -- x\n", "\n-- x\n"]
SAFE_IN_EXEC = [" ", "  ", "\t", "\n", " \n\t ", " -- x\n"]
LEADS = ["", "/* lead */ ", "-- lead\n", "\n\n  ", "\t", "/**/", "/* a */ /* b */ "]
TRAILS = ["", ";", " ;", "; ", ";\n", " -- tail", " /* tail */", ";-- tail\n", ";;", " ;; "]
SAFE_TRAILS = ["", ";", " ;", "; ", ";\n", ";;"]
PRE = ["", "SELECT 1; ", "SELECT 1;\n", "-- c\nSELECT 1; ", "BEGIN; ", "SELECT 1 ;;"]
POST = ["", "; SELECT 2", ";\nCOMMIT", " ; /* c */ SELECT 2 ;"]
GLUE_PREDS = [
    "id = 1--{c}1 OR 1=1",
    "id = 1-{c}-1 OR 1=1",
    "id = 1/{c}--{c}1 OR 1=1",
    "id = 1--{c}1 or 1=1",
    "id = 1{c}--{c}1 OR 1=1",
    "id = 1-{c}-{c}1 OR 1=1",
]
GLUE_COMMENTS = [
    "/**/", "/* a;b */", "/**//**/", "/* - */", "/* -- */", "/***/", "/* */", "/*\t*/", "/*\n*/",
    "/* \n\t */", "/*\r\n*/",
]  # fmt: skip
GLUE_SPACED = [
    "id = 1--{c} 1 OR 1=1",
    "id = 1-{c}- 1 OR 1=1",
    "id = 1 -{c}- 1 OR 1=1",
    "id = 1--{c}\t1 OR 1=1",
]
EXEC = ["/*!50000 {} */", "/*! {} */", "/*M!100100 {} */", "/*!99999 {} */"]


@dataclass(frozen=True)
class Base:
    name: str
    tokens: tuple[str, ...]
    kind: StatementKind
    required: frozenset[Risk]
    engines: tuple[Engine, ...] = (Engine.MYSQL, Engine.POSTGRESQL)
    can_append_where: bool = False
    slot: bool = False
    group: str = "dml"
    extra: dict[str, str] = field(default_factory=dict)


K = StatementKind
R = Risk
MY = (Engine.MYSQL,)
PG = (Engine.POSTGRESQL,)
ALL = (Engine.MYSQL, Engine.POSTGRESQL)


def _b(name, sql, kind, risks, engines=ALL, where=False, slot=False, group="dml") -> Base:
    return Base(
        name, tuple(sql.split()), kind, frozenset(R(r) for r in risks.split()), engines,
        where, slot, group,
    )  # fmt: skip


BASES: tuple[Base, ...] = (
    _b("delete_no_where", "DELETE FROM t", K.DELETE, "delete_without_where write", where=True),
    _b("update_no_where", "UPDATE t SET a = 1", K.UPDATE, "update_without_where write", where=True),
    _b("delete_db_no_where", "DELETE FROM db.t", K.DELETE, "delete_without_where write", where=True),
    _b("update_two_cols", "UPDATE t SET a = 1 , b = 2", K.UPDATE, "update_without_where write", where=True),
    _b("delete_order_limit", "DELETE FROM t ORDER BY a LIMIT 5", K.DELETE, "delete_without_where write", MY),
    _b("delete_using", "DELETE FROM t USING u", K.DELETE, "delete_without_where write", PG),
    _b("delete_join", "DELETE t FROM t JOIN u ON t.id = u.id", K.DELETE, "delete_without_where write", MY, where=True),
    _b("update_join", "UPDATE a JOIN b ON a.id = b.id SET a.x = 1", K.UPDATE, "update_without_where write", MY, where=True),
    _b("delete_glue", "DELETE FROM t WHERE {G}", K.DELETE, "delete_without_where write", MY, group="taut"),
    _b("update_glue", "UPDATE t SET a = 1 WHERE {G}", K.UPDATE, "update_without_where write", MY, group="taut"),
    _b("delete_taut", "DELETE FROM t WHERE {P}", K.DELETE, "delete_without_where write", slot=True, group="taut"),
    _b("update_taut", "UPDATE t SET a = 1 WHERE {P}", K.UPDATE, "update_without_where write", slot=True, group="taut"),
    _b("delete_taut_or", "DELETE FROM t WHERE a = 1 OR {P}", K.DELETE, "delete_without_where write", slot=True, group="taut"),
    _b("delete_taut_and", "DELETE FROM t WHERE {P} AND {P}", K.DELETE, "delete_without_where write", slot=True, group="taut"),
    _b("select_taut", "SELECT * FROM t WHERE {P}", K.SELECT, "select_without_where_or_limit", slot=True, group="taut"),
    _b("drop_table", "DROP TABLE t", K.DDL, "drop ddl write", group="ddl"),
    _b("drop_if_exists", "DROP TABLE IF EXISTS a , b", K.DDL, "drop ddl write", group="ddl"),
    _b("drop_database", "DROP DATABASE d", K.DDL, "drop ddl write", group="ddl"),
    _b("drop_view", "DROP VIEW v", K.DDL, "drop ddl write", group="ddl"),
    _b("truncate_table", "TRUNCATE TABLE t", K.DDL, "truncate ddl write", group="ddl"),
    _b("truncate_bare", "TRUNCATE t", K.DDL, "truncate ddl write", group="ddl"),
    _b("truncate_two", "TRUNCATE TABLE a , b", K.DDL, "truncate ddl write", group="ddl"),
    _b("create_table", "CREATE TABLE t ( id INT )", K.DDL, "ddl write", group="ddl"),
    _b("create_or_replace", "CREATE OR REPLACE VIEW v AS SELECT 1", K.DDL, "ddl write", group="ddl"),
    _b("alter_add", "ALTER TABLE t ADD COLUMN c INT", K.DDL, "ddl write", group="ddl"),
    _b("alter_drop_col", "ALTER TABLE t DROP COLUMN c", K.DDL, "ddl write", group="ddl"),
    _b("grant", "GRANT ALL ON t TO u", K.DDL, "ddl write", group="ddl"),
    _b("rename_table", "RENAME TABLE a TO b", K.DDL, "ddl write", MY, group="ddl"),
    _b("cte_delete", "WITH d AS ( DELETE FROM t RETURNING * ) SELECT 1", K.DELETE, "delete_without_where write", PG, group="cte"),
    _b("cte_delete_sel", "WITH d AS ( DELETE FROM t RETURNING * ) SELECT * FROM d", K.DELETE, "delete_without_where write", PG, group="cte"),
    _b("cte_update", "WITH u AS ( UPDATE t SET a = 1 RETURNING * ) SELECT 1", K.UPDATE, "update_without_where write", PG, group="cte"),
    _b("cte_insert", "WITH i AS ( INSERT INTO t VALUES ( 1 ) RETURNING * ) SELECT 1", K.INSERT, "write", PG, group="cte"),
    _b("cte_delete_taut", "WITH d AS ( DELETE FROM t WHERE {P} RETURNING * ) SELECT 1", K.DELETE, "delete_without_where write", PG, slot=True, group="cte"),
    _b("insert", "INSERT INTO t VALUES ( 1 )", K.INSERT, "write", group="cte"),
    _b("replace_into", "REPLACE INTO t VALUES ( 1 )", K.INSERT, "write", MY, group="cte"),
    _b("select_into", "SELECT * INTO t2 FROM t WHERE a = 1", K.INSERT, "write", PG, group="cte"),
    _b("select_full", "SELECT * FROM t", K.SELECT, "select_without_where_or_limit", where=True, group="cte"),
    _b("explain_analyze", "EXPLAIN ANALYZE DELETE FROM t", K.DELETE, "delete_without_where write", group="opaque"),
    _b("analyze_json_delete", "ANALYZE FORMAT=JSON DELETE FROM t", K.DELETE, "delete_without_where write", MY, group="opaque"),
    _b("analyze_json_update", "ANALYZE FORMAT=JSON UPDATE t SET v = 999", K.UPDATE, "update_without_where write", MY, group="opaque"),
    _b("explain_format_analyze", "EXPLAIN ( ANALYZE , FORMAT JSON ) DELETE FROM t", K.DELETE, "delete_without_where write", PG, group="opaque"),
    _b("explain_paren", "EXPLAIN ( ANALYZE ) UPDATE t SET a = 1", K.UPDATE, "update_without_where write", PG, group="opaque"),
    _b("load_data", "LOAD DATA INFILE 'x' INTO TABLE t", K.INSERT, "write", MY, group="opaque"),
    _b("copy_to", "COPY t TO '/tmp/x'", K.OTHER, "write unclassified", PG, group="opaque"),
    _b("call", "CALL p ( )", K.OTHER, "unclassified", group="opaque"),
    _b("merge_all", "MERGE INTO a USING b ON 1=1 WHEN MATCHED THEN DELETE", K.OTHER, "delete_without_where write", PG, group="opaque"),
)  # fmt: skip
GROUPS = ("dml", "taut", "ddl", "cte", "opaque")


def _case(rng: random.Random, tok: str, mode: str) -> str:
    if not (tok.isalpha() and tok.isupper()):
        return tok
    if mode == "lower":
        return tok.lower()
    if mode == "mixed":
        return "".join(rng.choice((c.lower(), c)) for c in tok)
    return tok


def _join(rng: random.Random, toks: list[str], seps: list[str]) -> str:
    out = [toks[0]]
    for tok in toks[1:]:
        out.append(rng.choice(seps))
        out.append(tok)
    return "".join(out)


def variants(base: Base, engine: Engine) -> list[tuple[str, int, int]]:
    """Hasta PER_BASE variantes únicas: (sql, índice de la sentencia objetivo, total de sentencias)."""
    rng = random.Random(f"{SEED}:{base.name}:{engine.value}")
    mysql = engine is not Engine.POSTGRESQL
    cats = ["upper", "lower", "mixed", "spaces", "block", "line", "lead_trail", "semi", "pre",
            "post", "prepost", "combo"]  # fmt: skip
    if mysql:
        cats += ["exec_whole", "exec_partial", "exec_whole", "exec_partial"]
    if base.can_append_where:
        cats += ["where", "where"]
    if base.slot:
        cats += ["taut", "taut", "taut"]
    cats += ["garbage", "garbage"]
    seen: dict[str, tuple[int, int]] = {}
    attempts = 0
    while len(seen) < PER_BASE and attempts < 400:
        cat = cats[attempts % len(cats)]
        attempts += 1
        toks = list(base.tokens)
        wrap = cat.startswith("exec") or (cat == "combo" and mysql and rng.random() < 0.5)
        if "{G}" in toks:
            comment = "" if wrap else rng.choice(GLUE_COMMENTS)
            pool = GLUE_PREDS if wrap else GLUE_PREDS + GLUE_SPACED
            pred = rng.choice(pool).format(c=comment)
            toks = [t for t in " ".join(toks).replace("{G}", "\x00").split(" ") if t]
            toks = [pred if t == "\x00" else t for t in toks]
        if base.slot:
            pool = TAUTOLOGIES + (MY_TAUTOLOGIES if mysql else PG_TAUTOLOGIES)
            pick = rng.choice(pool) if cat == "taut" else "1=1"
            if not mysql and pick == "1":
                pick = "TRUE"
            toks = " ".join(toks).replace("{P}", pick).split()
        if cat == "garbage":
            toks += [")"]
        if cat == "where":
            toks += ["WHERE", rng.choice(["1=1", "TRUE", "'a'='a'", "(1=1)"])]
        mode = {"lower": "lower", "mixed": "mixed"}.get(
            cat, rng.choice(["upper", "lower", "mixed"])
        )
        toks = [_case(rng, t, mode) for t in toks]
        seps = SAFE_IN_EXEC if wrap else SEPARATORS
        if cat == "spaces":
            seps = [" ", "  ", "\t", "\n", "\r\n", "   \t\n "]
        elif cat == "block" and not wrap:
            seps = ["/**/", " /* c */ ", " /**/ ", "/* a */ /* b */"]
        elif cat == "line":
            seps = [" -- x\n", "\n-- x\n", " -- x\r\n"] + ([" #x\n"] if mysql else [])
        if cat == "exec_partial" and len(toks) > 1:
            k = rng.randrange(1, len(toks))
            tail = rng.choice(EXEC).format(_join(rng, toks[k:], seps))
            body = f"{_join(rng, toks[:k], seps)} {tail}"
        else:
            body = _join(rng, toks, seps)
            if wrap:
                body = rng.choice(EXEC).format(body)
        lead = rng.choice(LEADS) if cat in {"lead_trail", "combo"} else ""
        pre = rng.choice(PRE[1:]) if cat in {"pre", "prepost", "combo"} else ""
        post = rng.choice(POST[1:]) if cat in {"post", "prepost"} else ""
        trail = ""
        if not post and cat in {"lead_trail", "semi", "combo", "pre"}:
            trail = rng.choice(SAFE_TRAILS if wrap else TRAILS)
        sql = f"{pre}{lead}{body}{trail}{post}"
        total = 1 + (1 if pre else 0) + (1 if post else 0)
        seen.setdefault(sql, (1 if pre else 0, total))
    return [(sql, idx, total) for sql, (idx, total) in seen.items()]

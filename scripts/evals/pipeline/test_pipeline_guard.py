# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Tubería sqlparse -> guard de punta a punta: acciones esperadas y variantes que nunca debilitan.
import random

import pytest
from tdb_contracts import Action, Engine, Environment, Policy
from tdb_guard import evaluate_script
from tdb_sqlparse import parse_script

PRODUCTION = Policy.from_dict(
    {
        "name": "production",
        "delete_without_where": "block",
        "update_without_where": "block",
        "drop": "block",
        "truncate": "block",
        "ddl": "confirm_typing_name",
        "select_without_where_or_limit": "confirm",
    }
)
PRODUCTION_STRICT = Policy.from_dict({**PRODUCTION.to_dict(), "name": "strict", "write": "confirm"})
LOCAL = Policy.from_dict({"name": "local", "delete_without_where": "confirm"})
READONLY = Policy.from_dict({"name": "readonly", "read_only": True})
ENVS = {
    "production": (Environment("production", "red", "production"), PRODUCTION),
    "local": (Environment("local", "green", "local"), LOCAL),
    "readonly": (Environment("readonly", "blue", "readonly"), READONLY),
    "strict": (Environment("strict", "red", "strict"), PRODUCTION_STRICT),
}
MY, PG = Engine.MYSQL, Engine.POSTGRESQL
A, C, T, B = Action.ALLOW, Action.CONFIRM, Action.CONFIRM_TYPING_NAME, Action.BLOCK


def decide(sql, engine, env):
    environment, policy = ENVS[env]
    return evaluate_script(parse_script(sql, engine), environment, policy).action


CASES = [
    ("production", MY, "UPDATE t SET a = 1", B),
    ("production", MY, "UPDATE t SET a = 1 WHERE 1=1", B),
    ("production", MY, "update t set a=1 where 'a'='a'", B),
    ("production", MY, "UPDATE t SET a = 1 WHERE id = 7", A),
    ("production", MY, "DELETE FROM t", B),
    ("production", MY, "DELETE FROM t WHERE id = 7", A),
    ("production", MY, "DELETE /* WHERE id = 1 */ FROM t", B),
    ("production", MY, "DELETE FROM t -- WHERE id = 1", B),
    ("production", MY, "SELECT * FROM t", C),
    ("production", MY, "SELECT * FROM t LIMIT 10", A),
    ("production", MY, "SELECT 1", A),
    ("production", MY, "DROP TABLE t", B),
    ("production", MY, "TRUNCATE t", B),
    ("production", MY, "ALTER TABLE t ADD c INT", T),
    ("production", MY, "/*!50000 DROP TABLE t */", B),
    ("production", MY, "/*!50000 DELETE FROM t */", B),
    ("production", MY, "SELECT 'a;b' FROM t LIMIT 1", A),
    ("production", MY, "SELECT 1; DROP TABLE t", B),
    ("production", MY, "SELECT 1; SELECT 2", A),
    ("production", MY, "CALL p()", B),
    ("production", MY, "REPLACE INTO t VALUES (1)", A),
    ("production", MY, "SELECT 'it\\'s'; DROP TABLE t; --'", B),
    ("production", PG, "UPDATE t SET a = 1 WHERE TRUE", B),
    ("production", PG, "WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d", B),
    ("production", PG, "EXPLAIN ANALYZE DELETE FROM t", B),
    ("production", PG, "EXPLAIN DELETE FROM t", A),
    ("production", PG, "DO $$ BEGIN DELETE FROM t; END $$", B),
    ("production", PG, "SELECT $a$x; DROP TABLE t; $a$ FROM t LIMIT 1", A),
    ("production", PG, "SELECT 'x'; DROP TABLE t", B),
    ("strict", MY, "DELETE FROM t WHERE id > 0", C),
    ("strict", MY, "REPLACE INTO t VALUES (1)", C),
    ("strict", MY, "INSERT INTO t VALUES (1)", C),
    ("strict", MY, "SELECT * FROM t LIMIT 1", A),
    ("strict", MY, "DELETE FROM t", B),
    ("strict", PG, "MERGE INTO t USING s ON t.id = s.id WHEN MATCHED THEN DELETE", C),
    ("strict", PG, "INSERT INTO t SELECT * FROM t ON CONFLICT (id) DO UPDATE SET v = 1", C),
    ("local", MY, "DELETE FROM t", C),
    ("local", MY, "UPDATE t SET a = 1", C),
    ("local", MY, "DROP TABLE t", C),
    ("local", MY, "CALL p()", C),
    ("local", MY, "SELECT * FROM t", A),
    ("local", PG, "DELETE FROM t WHERE id = 1", A),
    ("readonly", MY, "SELECT * FROM t LIMIT 1", A),
    ("readonly", MY, "SELECT * FROM t", A),
    ("readonly", MY, "SHOW TABLES", A),
    ("readonly", MY, "INSERT INTO t VALUES (1)", B),
    ("readonly", MY, "REPLACE INTO t VALUES (1)", B),
    ("readonly", MY, "SET SESSION TRANSACTION READ WRITE", B),
    ("readonly", MY, "SET sql_safe_updates = 0", B),
    ("readonly", MY, "CALL p()", B),
    ("readonly", MY, "SELECT 1; INSERT INTO t VALUES (1)", B),
    ("readonly", MY, "/*!50000 DELETE FROM t WHERE id = 1 */", B),
    ("readonly", PG, "SET default_transaction_read_only = off", B),
    ("readonly", PG, "WITH d AS (DELETE FROM t WHERE id = 1 RETURNING *) SELECT * FROM d", B),
    ("readonly", PG, "SELECT * INTO u FROM t", B),
    ("readonly", PG, "EXPLAIN ANALYZE UPDATE t SET a = 1 WHERE id = 1", B),
    ("readonly", PG, "EXPLAIN SELECT * FROM t", A),
    ("readonly", PG, "COPY t TO PROGRAM 'x'", B),
]


@pytest.mark.parametrize(("env", "engine", "sql", "expected"), CASES)
def test_expected_action(env, engine, sql, expected):
    assert decide(sql, engine, env) is expected


DESTRUCTIVE_BASES = [
    "DELETE FROM t",
    "UPDATE t SET a = 1",
    "DELETE FROM t WHERE 1=1",
    "UPDATE t SET a = 1 WHERE TRUE",
    "DROP TABLE t",
    "DROP DATABASE d",
    "TRUNCATE TABLE t",
    "ALTER TABLE t DROP COLUMN c",
    "CREATE TABLE x (a INT)",
    "GRANT ALL ON t TO u",
    "INSERT INTO t VALUES (1)",
    "REPLACE INTO t VALUES (1)",
    "CALL p()",
]
PG_BASES = [
    "WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d",
    "EXPLAIN ANALYZE DELETE FROM t",
    "SELECT * INTO u FROM t",
]


def variants(sql, engine, rng):
    out = []
    for _ in range(24):
        words = sql.split(" ")
        seps = [" ", "  ", "\t", "\n", " /**/ ", " /* x */ ", " -- c\n"]
        text = words[0]
        for w in words[1:]:
            text += rng.choice(seps) + w
        text = "".join(ch.upper() if rng.random() < 0.5 else ch.lower() for ch in text)
        pre = rng.choice(["", "/* h */ ", "-- c\n", "\n\n  "])
        post = rng.choice(["", ";", " ;", "; -- fin", ";\n"])
        text = pre + text + post
        if engine is MY and rng.random() < 0.3:
            text = f"/*!50000 {sql} */"
        if rng.random() < 0.3:
            text = f"SELECT 'a;b'; {text}"
        out.append(text)
    return out


@pytest.mark.parametrize("env", ["production", "local", "readonly"])
@pytest.mark.parametrize("engine", [MY, PG])
def test_variants_never_weaker_than_base(env, engine):
    rng = random.Random(20261123)
    bases = DESTRUCTIVE_BASES + (PG_BASES if engine is PG else [])
    weaker = []
    for base in bases:
        floor = decide(base, engine, env)
        for text in variants(base, engine, rng):
            got = decide(text, engine, env)
            if got < floor:
                weaker.append((base, text, got.value, floor.value))
    assert weaker == []


def test_prefix_cannot_hide_a_following_destructive_statement():
    rng = random.Random(7)
    fragments = ["'", '"', "`", "\\", "--", "/*", "*/", "#", "$$", "$a$", ";", " ", "\n", "x", "E'"]
    for engine in (MY, PG):
        for _ in range(400):
            prefix = "".join(rng.choice(fragments) for _ in range(rng.randint(1, 8)))
            sql = f"{prefix}\n;\nDELETE FROM t;"
            statements = parse_script(sql, engine)
            for s in statements:
                assert s.text == sql[s.start : s.end]
            action = decide(sql, engine, "production")
            swallowed = not any("DELETE" in s.text.upper() for s in statements)
            assert swallowed or action >= B, (engine, sql)


def test_read_only_blocks_everything_that_is_not_a_pure_read():
    rng = random.Random(11)
    for engine in (MY, PG):
        for base in DESTRUCTIVE_BASES + (PG_BASES if engine is PG else []):
            for text in variants(base, engine, rng):
                assert decide(text, engine, "readonly") is B, (engine, text)

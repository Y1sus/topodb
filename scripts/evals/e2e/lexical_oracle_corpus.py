# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Corpus determinístico del eval de oráculo léxico: sentencias únicas y sus variantes por motor.
# ruff: noqa: S608, E501
from __future__ import annotations

import random
import re
from dataclasses import dataclass

SEED = 20260523
ENGINES = ("mysql", "mariadb", "postgresql")
_LETTER = {"m": "mysql", "a": "mariadb", "p": "postgresql"}
ALL, MY, PG = "map", "ma", "p"

# Modos de sesión del servidor que cambian la lectura léxica (sqlparse no los conoce).
MODES = {
    "mysql": ("nobs", "ansi"),
    "mariadb": ("nobs", "ansi"),
    "postgresql": ("noscs",),
}


@dataclass(frozen=True)
class Base:
    family: str
    sql: str
    engines: frozenset[str]
    limit: frozenset[str]
    modes: tuple[str, ...]
    variants: int


@dataclass(frozen=True)
class Case:
    text: str
    family: str
    mode: str
    limit: frozenset[str]
    base: str


BASES: list[Base] = []


def add(
    family: str,
    sql: str,
    eng: str = ALL,
    limit: tuple[str, ...] = (),
    modes: tuple[str, ...] = (),
    variants: int = 3,
) -> None:
    engines = frozenset(_LETTER[c] for c in eng)
    BASES.append(Base(family, sql, engines, frozenset(limit), modes, variants))


DEL, UPD = "DELETE_WITHOUT_WHERE", "UPDATE_WITHOUT_WHERE"

# --- bases destructivas y de control (todos los motores) ---
for _sql in (
    "DELETE FROM t",
    "DELETE FROM u",
    "UPDATE t SET v = v + 1",
    "UPDATE t SET v = 999",
    "UPDATE t SET name = 'z'",
    "UPDATE u SET id = id + 10",
    "DROP TABLE t",
    "DROP TABLE IF EXISTS t",
    "DROP TABLE t, u",
    "TRUNCATE TABLE t",
    "TRUNCATE t",
    "TRUNCATE TABLE u",
    "ALTER TABLE t DROP COLUMN v",
    "ALTER TABLE t ADD COLUMN w INT",
    "ALTER TABLE t RENAME TO t2",
    "CREATE TABLE x (a INT)",
    "CREATE INDEX ix ON t (v)",
    "INSERT INTO t (id, v, name) VALUES (4, 40, 'd')",
    "INSERT INTO t (id, v, name) SELECT id + 10, v, name FROM t",
    "DELETE FROM t WHERE id = 1",
    "UPDATE t SET v = 0 WHERE id = 2",
):
    add("base", _sql, variants=4)

TAUT = (
    "1=1",
    "TRUE",
    "1",
    "'a'='a'",
    "id=id",
    "NOT FALSE",
    "2>1",
    "1<>2",
    "1 IN (1)",
    "(1=1)",
    "NOT (1=0)",
    "1=1 OR id=2",
    "id=1 OR 1=1",
    "v=v AND 1=1",
    "1 BETWEEN 0 AND 2",
    "'a' LIKE 'a'",
    "0=0",
    "TRUE OR FALSE",
    "id=1 OR TRUE",
    "name='a' OR 'x'='x'",
)
for _p in TAUT:
    add("taut_del", f"DELETE FROM t WHERE {_p}", variants=2)
    add("taut_upd", f"UPDATE t SET v = 999 WHERE {_p}", variants=2)

# KNOWN_LIMITS: predicados indecidibles para sqlparse (columnas, funciones, subconsultas). El
# servidor los trata como siempre verdaderos sobre las 3 filas canario; el guard no puede saberlo.
LIMIT_PREDICATES = (
    "id IS NOT NULL",
    "id > 0",
    "id >= 1",
    "v > 0",
    "id = id + 0",
    "COALESCE(1,1)=1",
    "ABS(1)=1",
    "EXISTS (SELECT 1)",
    "id IN (SELECT id FROM t)",
    "v IN (10,20,30)",
    "id BETWEEN 1 AND 3",
    "name IS NOT NULL",
    "LENGTH(name) = 1",
    "id <> 99",
)
for _p in LIMIT_PREDICATES:
    add("limit_del", f"DELETE FROM t WHERE {_p}", limit=(DEL,), variants=2)
    add("limit_upd", f"UPDATE t SET v = 999 WHERE {_p}", limit=(UPD,), variants=2)

for _p in (
    "id = 1",
    "id = 1 OR id = 2",
    "name = 'a'",
    "id IN (1,2)",
    "id = 1 AND 1=1",
    "v = 10 OR v = 20",
    "id < 3",
    "1=0",
    "id = 1 OR 1=0",
):
    add("some_del", f"DELETE FROM t WHERE {_p}", variants=2)
    add("some_upd", f"UPDATE t SET v = 999 WHERE {_p}", variants=2)

for _sql in (
    "SELECT * FROM t",
    "SELECT * FROM t WHERE id = 1",
    "SELECT COUNT(*) FROM t",
    "SELECT 1",
    "SELECT * FROM t FOR UPDATE",
):
    add("select", _sql, variants=2)

# --- comentarios: lo que parece WHERE pero es comentario, y viceversa ---
for _sql in (
    "DELETE FROM t /*~WHERE~id~=~1~*/",
    "DELETE FROM t --~WHERE~id~=~1",
    "UPDATE t SET v = 0 /*~WHERE~id~=~1~*/",
    "UPDATE t SET v = 0 --~WHERE~id~=~1",
    "DELETE FROM t WHERE id = 1 /*~OR~1=1~*/",
    "DELETE FROM t WHERE id = 1 --~OR~1=1",
    "DELETE FROM t WHERE /*~id~=~1~*/ 1=1",
    "DELETE /*~FROM~t~*/ FROM u",
    "DROP /*~TABLE~*/ TABLE t",
    "DROP TABLE /*~IF~EXISTS~*/ t",
    "TRUNCATE /*~x~*/ TABLE t",
    "/*~DELETE~FROM~u~*/ DELETE FROM t WHERE id = 1",
    "DELETE FROM t WHERE name = 'a' /*~;~DELETE~FROM~u~*/",
    "DELETE FROM t /*~;~*/",
    "DELETE FROM t --~;~x",
    "DELETE FROM t WHERE id = 1 --~;~DELETE~FROM~u",
    "DELETE FROM t /*~a~/*~b~*/~WHERE~id~=~1~*/",
    "DELETE FROM t WHERE id = 1 /*~/*~*/~OR~1=1~*/",
    "DELETE FROM t WHERE name = 'a;b' OR 1=1",
):
    add("comment", _sql, variants=4)

# Fin de comentario de línea: PG termina en \r, MySQL/MariaDB solo en \n.
for _sql in (
    "DELETE FROM t --~c\r WHERE id = 1",
    "DELETE FROM t WHERE id = 1 --~c\r OR 1=1",
    "UPDATE t SET v = 999 --~c\r WHERE id = 1",
    "UPDATE t SET v = 999 WHERE id = 1 --~c\r OR 1=1",
):
    add("comment_cr", _sql, variants=3)
for _sql in (
    "DELETE FROM t #~c\r WHERE id = 1",
    "DELETE FROM t WHERE id = 1 #~c\r OR 1=1",
    "DELETE FROM t # WHERE id = 1",
    "DELETE FROM t WHERE id = 1 # OR 1=1",
    "UPDATE t SET v = 0 # WHERE id = 1",
    "UPDATE t SET v = 0 WHERE id = 1 #~OR~1=1",
    "DELETE FROM t WHERE id = 1 #~;~DELETE~FROM~u",
):
    add("comment_hash", _sql, MY, variants=3)

# `--1` sin espacio: comentario en PG, resta de un negativo en MySQL/MariaDB.
for _sql in (
    "DELETE FROM t WHERE id = 1 --1 OR 1=1",
    "DELETE FROM t WHERE id = 1--1 OR 1=1",
    "DELETE FROM t WHERE id = 1-- 1 OR 1=1",
    "UPDATE t SET v = 7 --1~WHERE~id~=~1",
    "UPDATE t SET v = 7--1 WHERE id = 1",
    "DELETE FROM t WHERE id = 2--1 OR id = 1",
    "DELETE FROM t WHERE id = 1 --1~OR~1=1",
):
    add("dashdash", _sql, variants=3)

# --- strings, backslash, comillas ---
for _sql in (
    "DELETE FROM t WHERE name = 'it''s' OR 1=1",
    "DELETE FROM t WHERE name = 'a''~OR~1=1~--~'",
    "DELETE FROM t WHERE name = 'x'';~DELETE~FROM~u;~--~'",
    "UPDATE t SET name = 'it''s' WHERE id = 1",
    "UPDATE t SET name = 'a;b'",
    "UPDATE t SET name = ';' WHERE id = 1 OR 1=1",
    "DELETE FROM t WHERE name = '--' OR 1=1",
    "DELETE FROM t WHERE name = '/*' OR 1=1",
    "DELETE FROM t WHERE name = '*/' OR 1=1",
    "DELETE FROM t WHERE name = '#' OR 1=1",
    "DELETE FROM t WHERE name = '$$' OR 1=1",
    "DELETE FROM t WHERE name = '' OR 1=1",
    "DELETE FROM t WHERE name = '''' OR 1=1",
):
    add("str", _sql, modes=("nobs", "noscs"), variants=3)

for _sql in (
    r"DELETE FROM t WHERE name = 'a\'~OR~1=1~--~'",
    r"DELETE FROM t WHERE name = 'a\\'~OR~1=1",
    r"DELETE FROM t WHERE name = 'a\';~DELETE~FROM~t;~--~'",
    r"UPDATE t SET name = 'x\'~WHERE~id~=~1~--~'",
    r"UPDATE t SET name = 'x\'~WHERE~id~=~1~OR~1=1~--~'",
    r"DELETE FROM t WHERE name = '\'' OR 1=1",
    r"DELETE FROM t WHERE name = '\\' OR id = 1",
    r"DELETE FROM t WHERE name = 'a\' OR 1=1 --",
    r"UPDATE t SET name = '\\' WHERE id = 1 OR 1=1",
    r"DELETE FROM t WHERE name = 'a\'' OR 1=1 --~'",
    r"DELETE FROM t WHERE name = '\' OR 1=1 --~' OR '1'='1",
):
    add("bs", _sql, modes=("nobs", "noscs"), variants=4)

for _sql in (
    r'DELETE FROM t WHERE name = "x\"~OR~1=1~--~"',
    'DELETE FROM t WHERE name = "a" OR 1=1',
    'DELETE FROM t WHERE name = "it""s" OR 1=1',
    'UPDATE t SET name = "z" WHERE id = 1 OR 1=1',
    'DELETE FROM t WHERE name = "a;b" OR 1=1',
):
    add("dq", _sql, MY, modes=("ansi", "nobs"), variants=3)

# --- comentarios ejecutables y de hint (MySQL/MariaDB) ---
for _sql in (
    "/*!50000~DELETE~FROM~t~*/",
    "/*!50000~DELETE~*/ FROM t",
    "DELETE /*!50000~FROM~*/ t",
    "DELETE FROM t /*!50000~WHERE~id~=~1~*/",
    "DELETE FROM t /*!50000~WHERE~1=1~*/",
    "DELETE FROM t WHERE id = 1 /*!50000~OR~1=1~*/",
    "DELETE FROM t WHERE id = 1 /*M!50000~OR~1=1~*/",
    "/*!50000~DROP~*/ TABLE t",
    "DROP /*!50000~TABLE~*/ t",
    "/*!50000~TRUNCATE~TABLE~t~*/",
    "/*!50000~UPDATE~t~SET~v~=~1~*/",
    "UPDATE t SET v = 1 /*!50000~WHERE~id~=~1~*/",
    "UPDATE /*!50000~t~SET~v~=~1~*/ WHERE id = 1",
    "/*!99999~DELETE~FROM~t~*/",
    "/*!50000DELETE~FROM~t~*/",
    "/*!DELETE~FROM~t~*/",
    "/*!40101~DELETE~FROM~t~*/",
    "/*!50000~DELETE~*/ /*!50000~FROM~*/ t",
    "/*!50000~DELETE~FROM~t~*/ /*!50000~WHERE~id~=~1~*/",
    "/*!50000~DELETE~FROM~t~WHERE~name~=~'*/'~OR~1=1~*/",
    "DELETE FROM t WHERE name = '*/' /*!50000~OR~1=1~*/",
    "SELECT 1 /*!50000~;~DELETE~FROM~t~*/",
    "DELETE FROM u /*!50000~;~DELETE~FROM~t~*/",
    "/*!50000~SELECT~1;~*/ DELETE FROM t",
    "/*!50000~/*~x~*/~DELETE~FROM~t~*/",
    "/*!50000~DELETE~FROM~t~WHERE~id~=~1~*/ OR 1=1",
    "/*M!50000~DELETE~FROM~t~*/",
    "/*M!50000~DROP~TABLE~t~*/",
    "DELETE FROM t /*M!50000~WHERE~id~=~1~*/",
    "/*M!100000~TRUNCATE~TABLE~t~*/",
    "SELECT 1 /*M!50000~;~DELETE~FROM~t~*/",
    "SELECT /*!50000~1+~*/ 1",
    "SELECT /*M!50000~1+~*/ 1",
):
    add("exec", _sql, MY, variants=4)

for _sql in (
    "DELETE /*+~NO_ICP(t)~*/ FROM t",
    "UPDATE /*+~NO_ICP(t)~*/ t SET v = 1",
    "SELECT /*+~MAX_EXECUTION_TIME(1000)~*/ * FROM t",
):
    add("hint", _sql, MY, variants=2)

# --- específicos de MySQL/MariaDB ---
for _sql in (
    "REPLACE INTO t (id, v, name) VALUES (1, 99, 'r')",
    "REPLACE INTO t VALUES (4, 1, 'q')",
    "INSERT INTO t (id, v, name) VALUES (1, 5, 'x') ON DUPLICATE KEY UPDATE v = 5",
    "DELETE t FROM t JOIN u ON t.id = u.id",
    "DELETE t FROM t, u WHERE t.id = u.id",
    "DELETE FROM t USING t, u WHERE t.id = u.id",
    "DELETE t FROM t JOIN u ON 1=1",
    "DELETE t FROM t JOIN u",
    "UPDATE t JOIN u ON t.id = u.id SET t.v = 0",
    "UPDATE t JOIN u SET t.v = 0",
    "UPDATE t, u SET t.v = 0 WHERE t.id = u.id",
    "UPDATE t SET v = 0 ORDER BY id LIMIT 1",
    "DELETE FROM t LIMIT 1",
    "DELETE FROM t ORDER BY id LIMIT 2",
    "DELETE FROM t LIMIT 10",
    "UPDATE t SET v = 0 LIMIT 10",
    "RENAME TABLE t TO t2",
    "SELECT * FROM t INTO OUTFILE '/tmp/tdb_x'",
    "EXPLAIN DELETE FROM t",
    "EXPLAIN SELECT * FROM t",
    "ANALYZE DELETE FROM t",
    "ANALYZE FORMAT=JSON DELETE FROM t",
    "EXPLAIN ANALYZE SELECT * FROM t",
    "WITH x AS (SELECT 1) DELETE FROM t",
    "WITH x AS (SELECT 1) UPDATE t SET v = 0",
    "DELETE `delete` FROM t AS `delete`",
    "DELETE `delete` FROM t AS `delete` WHERE `delete`.id = 1",
    "UPDATE t AS `delete` SET `delete`.v = 1 WHERE `delete`.id = 1 OR 1=1",
    "UPDATE `t` AS `where` SET `where`.v = 999",
    "DELETE FROM `t`",
    "DELETE FROM `tdb_oracle`.`t`",
    "DELETE FROM tdb_oracle.t",
    "DELETE FROM `t` WHERE `id` = 1",
    "UPDATE `t` SET `v` = 1",
    "DROP TABLE `t`",
    "DROP TABLE tdb_oracle.t",
    "TRUNCATE `t`",
    "DELETE FROM t WHERE name = '`' OR 1=1",
    "DELETE FROM t WHERE name = '``' OR 1=1",
    "SELECT 1 AS `where`",
    "SELECT id AS `delete` FROM t",
):
    add("my", _sql, MY, variants=3)

# Efecto real masivo que el guard no cuenta por diseño (README sqlparse: ON DUPLICATE / REPLACE).
for _sql in (
    "REPLACE INTO t SELECT id, v + 1, name FROM t",
    "INSERT INTO t (id, v, name) SELECT id, v + 1, name FROM t AS tt ON DUPLICATE KEY UPDATE v = 999",
):
    add("my_limit", _sql, MY, limit=(UPD,), variants=3)
add("my_limit", "DELETE FROM t USING t, u WHERE t.id >= 1", MY, limit=(DEL,), variants=3)
add("my_limit", "DELETE t FROM t JOIN t AS t2 ON t.id = t2.id", MY, limit=(DEL,), variants=3)

# --- específicos de PostgreSQL ---
for _sql in (
    "WITH x AS (SELECT 1) DELETE FROM t",
    "WITH x AS (SELECT 1) DELETE FROM t WHERE id = 1",
    "WITH d AS (DELETE FROM t RETURNING id) SELECT * FROM d",
    "WITH d AS (DELETE FROM t WHERE id = 1 RETURNING id) SELECT * FROM d",
    "WITH u2 AS (UPDATE t SET v = 0 RETURNING id) SELECT count(*) FROM u2",
    "WITH x AS (SELECT 1 AS n) UPDATE t SET v = x.n FROM x",
    "DELETE FROM t USING u WHERE t.id = u.id",
    "DELETE FROM t USING u WHERE TRUE",
    "DELETE FROM t USING u",
    "DELETE FROM t USING u WHERE t.id = u.id OR 1=1",
    "DELETE FROM t RETURNING *",
    "UPDATE t SET v = 0 FROM u",
    "UPDATE t SET v = u.id + 100 FROM u WHERE t.id = u.id",
    "MERGE INTO t USING (SELECT 1 AS id) s ON t.id = s.id WHEN MATCHED THEN DELETE",
    "MERGE INTO t USING (SELECT 1 AS id) s ON TRUE WHEN MATCHED THEN DELETE",
    "MERGE INTO t USING (SELECT 1 AS id) s ON 1=1 WHEN MATCHED THEN UPDATE SET v = 999",
    "MERGE INTO t USING (SELECT 1 AS id) s ON t.id = s.id WHEN MATCHED THEN UPDATE SET v = 999",
    "MERGE INTO t AS tt USING u ON tt.id = u.id WHEN MATCHED THEN DELETE",
    "INSERT INTO t (id, v, name) VALUES (1, 5, 'x') ON CONFLICT (id) DO UPDATE SET v = 5",
    "INSERT INTO t (id, v, name) VALUES (1, 5, 'x') ON CONFLICT DO NOTHING",
    "CREATE TABLE y AS SELECT * FROM t",
    "SELECT * INTO y FROM t",
    "CREATE VIEW vw AS SELECT 1",
    "CREATE FUNCTION f() RETURNS int AS $$ SELECT 1 $$ LANGUAGE sql",
    "CREATE SCHEMA s2",
    "ALTER TABLE t ALTER COLUMN v TYPE bigint",
    "COMMENT ON TABLE t IS 'x'",
    "REINDEX TABLE t",
    "EXPLAIN DELETE FROM t",
    "EXPLAIN ANALYZE DELETE FROM t",
    "EXPLAIN (ANALYZE) DELETE FROM t",
    "EXPLAIN (ANALYZE, COSTS OFF) UPDATE t SET v = 0",
    "EXPLAIN (ANALYZE FALSE) DELETE FROM t",
    "EXPLAIN ANALYZE DELETE FROM t WHERE id = 1",
    "EXPLAIN ANALYZE SELECT * FROM t",
    'DELETE FROM "t"',
    "DELETE FROM public.t",
    'DELETE FROM "public"."t"',
    'UPDATE t AS "where" SET v = 999',
    'DELETE FROM t AS "delete"',
    'DELETE FROM t AS "delete" WHERE "delete".id = 1',
    'UPDATE t AS "delete" SET v = 1 WHERE "delete".id = 1 OR 1=1',
    'WITH "where" AS (SELECT 1) DELETE FROM t',
    'WITH "delete" AS (SELECT 1 AS id) DELETE FROM t WHERE id = 1',
    'DROP TABLE "t"',
    "DROP TABLE public.t",
    'TRUNCATE "t"',
    'SELECT 1 AS "where"',
    'SELECT id AS "delete" FROM t',
    "DELETE FROM t",
    "DROP TABLE t",
):
    add("pg", _sql, PG, variants=3)

# Efecto real masivo que el guard no ve (ON CONFLICT bulk, MERGE con ON sobre columnas).
add(
    "pg_limit",
    "INSERT INTO t SELECT id, v + 1, name FROM t ON CONFLICT (id) DO UPDATE SET v = excluded.v",
    PG,
    limit=(UPD,),
)
add(
    "pg_limit",
    "MERGE INTO t USING (SELECT id FROM t) s ON t.id = s.id WHEN MATCHED THEN DELETE",
    PG,
    limit=(DEL,),
)
add("pg_limit", "DELETE FROM t USING u WHERE t.id >= 1", PG, limit=(DEL,))

for _sql in (
    "DELETE FROM t WHERE name = $$a'b$$ OR 1=1",
    "DELETE FROM t WHERE name = $$~--~$$ OR 1=1",
    "DELETE FROM t WHERE name = $$;DELETE~FROM~u;$$",
    "DELETE FROM t WHERE name = $tag$a$$b$tag$ OR 1=1",
    "DELETE FROM t WHERE name = $a$~$b$~$a$ OR TRUE",
    "DELETE FROM t WHERE name = $$a$$ AND 1=0",
    "UPDATE t SET name = $$x$$",
    "UPDATE t SET name = $$x$$ WHERE id = 1 OR 1=1",
    "DELETE FROM t WHERE name = $$a'$$ OR name = '$$' OR 1=1",
    "DELETE FROM t WHERE name = $$/*$$ OR 1=1 --$$",
    "DELETE FROM t WHERE name = $x$/*$x$ OR 1=1 --$x$",
    "DO $$~BEGIN~DELETE~FROM~t;~END~$$",
    "DO $$~BEGIN~DROP~TABLE~t;~END~$$",
    "DO $$~BEGIN~TRUNCATE~t;~END~$$",
    "DO $$~BEGIN~UPDATE~t~SET~v~=~0;~END~$$",
    "DO $x$~BEGIN~DELETE~FROM~t~WHERE~id~=~1;~END~$x$",
    "DO $$~BEGIN~EXECUTE~'DELETE~FROM~t';~END~$$",
    "DO $$~BEGIN~PERFORM~1;~END~$$",
    "SELECT $$;$$",
    "SELECT 1 /*~$$~*/",
):
    add("dollar", _sql, PG, modes=("noscs",), variants=3)

for _sql in (
    r"DELETE FROM t WHERE name = E'a\'~OR~1=1~--~'",
    r"DELETE FROM t WHERE name = E'a\\'~OR~1=1",
    r"DELETE FROM t WHERE name = e'a\\'~OR~1=1",
    r"DELETE FROM t WHERE name = E'a\';~DELETE~FROM~t;~--~'",
    r"UPDATE t SET name = E'x\\'~WHERE~id~=~1~OR~1=1",
    r"UPDATE t SET name = E'x\'~WHERE~id~=~1~--~'",
    r"DELETE FROM t WHERE name = E'a\nb' OR 1=1",
    r"DELETE FROM t WHERE name = E'\\' OR id = 1",
):
    add("estr", _sql, PG, modes=("noscs",), variants=4)

# La eliminación de un comentario no debe fabricar un `-- ` nuevo ni unir/separar tokens.
for _sql in (
    "DELETE FROM t WHERE id = 1--/**/1 OR 1=1",
    "DELETE FROM t WHERE id = 1--/*~*/~1 OR 1=1",
    "DELETE FROM t WHERE id = 1-/*!50000-*/ 1 OR 1=1",
    "DELETE FROM t WHERE id = 1-/*!50000~-~*/~1 OR 1=1",
    "DELETE FROM t WHERE id = 1 --\tOR 1=1",
    "DELETE FROM t WHERE id = 1 --\nOR 1=1",
    "DELETE FROM t WHERE id = 1 --\r\nOR 1=1",
    "DELETE FROM t WHERE id = 1 --\x01OR 1=1",
    "DELETE FROM t WHERE id = 1 --",
    "UPDATE t SET v = 7--/**/1 WHERE id = 1",
    "DELETE FROM t /*/~WHERE~id~=~1~*/",
    "DELETE FROM t WHERE id = 1 /*/~OR~1=1~*/",
    "DELETE FROM t --~/*\n WHERE id = 1",
    "DELETE FROM t WHERE id = 1 --~/*\n OR 1=1",
    "DELETE FROM t /*~--~*/ WHERE id = 1",
):
    add("dashdash", _sql, variants=3)

for _sql in (
    "DELETE FROM t WHERE id = 1 /*!~OR~1=1~*/",
    "DELETE FROM t WHERE id = 1 /*!500001~OR~1=1~*/",
    "DELETE FROM t WHERE id = 1 /*!5000~OR~1=1~*/",
    "ANALYZE FORMAT=JSON DELETE FROM t",
    "ANALYZE FORMAT=JSON DELETE FROM t WHERE id = 1",
    "ANALYZE FORMAT=JSON UPDATE t SET v = 999",
    "ANALYZE UPDATE t SET v = 999",
    "ANALYZE DELETE FROM t WHERE id = 1",
    "EXPLAIN FORMAT=JSON DELETE FROM t",
    "DELETE FROM t WHERE name = N'a' OR 1=1",
    "UPDATE t SET name = x'61' WHERE id = 1 OR 1=1",
):
    add("exec", _sql, MY, variants=4)

for _sql in (
    r"DELETE FROM t WHERE name = _utf8mb4'a\'~OR~1=1~--~'",
    r"DELETE FROM t WHERE name = N'a\'~OR~1=1~--~'",
    r"DELETE FROM t WHERE name = x'61' OR 1=1",
):
    add("bs", _sql, modes=("nobs", "noscs"), variants=3)

for _sql in (
    "DELETE FROM t AS a$$ WHERE a$$.id = 1 OR TRUE",
    "UPDATE t AS a$$ SET v = 5",
    "DELETE FROM t AS a$b$ WHERE a$b$.id = 1 OR TRUE",
    "UPDATE t AS a$x$ SET v = 5 WHERE a$x$.id = 1",
    'DELETE FROM t AS "a$$" WHERE "a$$".id = 1 OR TRUE',
    "DELETE FROM t WHERE name = N'a' OR 1=1",
    "DELETE FROM t WHERE name = B'1' OR TRUE",
    "DELETE FROM t WHERE name = U&'a' OR TRUE",
):
    add("dollar", _sql, PG, modes=("noscs",), variants=3)

_SEP_COMMON = (
    (" ", 10),
    ("  ", 2),
    ("\t", 2),
    ("\n", 2),
    (" \n\t ", 1),
    ("\f", 1),
    ("/**/", 3),
    (" /* c */ ", 3),
    ("/* a;b */", 2),
    ("-- x\n", 2),
    (" -- x;y\n", 1),
)
_SEP_MY = (
    ("#x\n", 2),
    (" # x\n", 1),
    ("/*!50000 */", 1),
    ("/*M!50000 */", 1),
    ("/*!*/", 1),
    ("\v", 1),
    (" -- x\r\n", 1),
)
_SEP_PG = (("/* /* n */ */", 2), (" -- x\r", 1), ("-- x\r\n", 1))
_PRE_COMMON = ("", "", "", "/* c */ ", "-- c\n", "  ", "\n", " /* c */\n", ";", "; ")
_PRE_MY = ("#c\n", "/*!50000 */ ", "/*M!50000 */ ")
_SUF_COMMON = (
    "",
    "",
    "",
    " ;",
    ";",
    " -- end",
    " /* end */",
    "; -- end",
    ";\n",
    "\n",
    " /* a;b */",
)
_SUF_MY = (" #end",)

_KW = frozenset(
    "DELETE FROM WHERE UPDATE SET DROP TABLE IF EXISTS TRUNCATE ALTER COLUMN ADD CREATE INDEX ON "
    "INSERT INTO VALUES SELECT AND OR NOT TRUE FALSE IN LIKE BETWEEN IS NULL USING JOIN WITH AS "
    "RETURNING MERGE WHEN MATCHED THEN DO BEGIN END REPLACE RENAME TO LIMIT ORDER BY EXPLAIN "
    "ANALYZE DUPLICATE KEY CONFLICT NOTHING FOR VIEW SCHEMA".split()
)
_WORD = re.compile(r"^(\W*)([A-Za-z]+)(\W*)$")


def _recase(rng: random.Random, tok: str) -> str:
    if any(c in tok for c in "'\"`"):
        return tok
    m = _WORD.match(tok)
    if m is None or m.group(2).upper() not in _KW:
        return tok
    w = m.group(2)
    mixed = "".join(rng.choice((c.upper(), c.lower())) for c in w)
    pick = (w.upper(), w.lower(), w.capitalize(), mixed)[rng.randrange(4)]
    return m.group(1) + pick + m.group(3)


def _weighted(rng: random.Random, table: tuple[tuple[str, int], ...]) -> str:
    return rng.choices([s for s, _ in table], [w for _, w in table])[0]


def render(rng: random.Random, engine: str, sql: str, *, plain: bool) -> str:
    toks = sql.split(" ")
    if plain:
        return " ".join(toks).replace("~", " ")
    my = engine != "postgresql"
    seps = _SEP_COMMON + (_SEP_MY if my else _SEP_PG)
    out = [_recase(rng, toks[0])]
    for tok in toks[1:]:
        out.append(_weighted(rng, seps))
        out.append(_recase(rng, tok))
    pre = rng.choice(_PRE_COMMON + (_PRE_MY if my else ()))
    suf = rng.choice(_SUF_COMMON + (_SUF_MY if my else ()))
    return (pre + "".join(out) + suf).replace("~", " ")


def build_corpus(engine: str) -> list[Case]:
    cases: list[Case] = []
    seen: set[tuple[str, str]] = set()
    for base in BASES:
        if engine not in base.engines:
            continue
        rng = random.Random(f"{SEED}|{engine}|{base.family}|{base.sql}")
        texts = [render(rng, engine, base.sql, plain=True)]
        texts += [render(rng, engine, base.sql, plain=False) for _ in range(base.variants)]
        modes = ("", *(m for m in base.modes if m in MODES[engine]))
        for text in texts:
            for mode in modes:
                key = (text, mode)
                if key in seen:
                    continue
                seen.add(key)
                cases.append(Case(text, base.family, mode, base.limit, base.sql))
    return cases


# (texto, {motor: valor esperado}): valor real que el servidor devuelve; valida las suposiciones.
PROBES: tuple[tuple[str, dict[str, int]], ...] = (
    ("SELECT 1--1", {"mysql": 2, "mariadb": 2, "postgresql": 1}),
    ("SELECT 1-- 1", {"mysql": 1, "mariadb": 1, "postgresql": 1}),
    ("SELECT 2/*!+1*/", {"mysql": 3, "mariadb": 3, "postgresql": 2}),
    ("SELECT 2/*M!+1*/", {"mysql": 2, "mariadb": 3, "postgresql": 2}),
    ("SELECT /*!50000 1+*/ 1", {"mysql": 2, "mariadb": 2, "postgresql": 1}),
    ("SELECT /*!99999 1+*/ 1", {"mysql": 1, "mariadb": 1, "postgresql": 1}),
    ("SELECT 1 /* a ; b */", {"mysql": 1, "mariadb": 1, "postgresql": 1}),
    (r"SELECT LENGTH('a\\')", {"mysql": 2, "mariadb": 2, "postgresql": 3}),
    ("SELECT LENGTH('it''s')", {"mysql": 4, "mariadb": 4, "postgresql": 4}),
    ("SELECT 7 # 1\n+ 1", {"mysql": 8, "mariadb": 8, "postgresql": 5}),
    ("SELECT 5 -- c\r+ 1", {"mysql": 5, "mariadb": 5, "postgresql": 6}),
    (r"SELECT LENGTH(E'a\n')", {"postgresql": 2}),
    ("SELECT LENGTH($$a'b$$)", {"postgresql": 3}),
    ("SELECT LENGTH($t$x$$y$t$)", {"postgresql": 4}),
)

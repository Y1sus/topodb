# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: separación de sentencias (strings, comentarios, DELIMITER, dollar quoting).
# ruff: noqa: S608
import pytest
from sqlparse_helpers import ALL, MY, PG, parse, texts

CASES_ALL = [
    ("SELECT 1; SELECT 2", ["SELECT 1", "SELECT 2"]),
    ("SELECT 1;SELECT 2;", ["SELECT 1", "SELECT 2"]),
    ("SELECT 1;;; SELECT 2;", ["SELECT 1", "SELECT 2"]),
    ("  SELECT 1 ;  ", ["SELECT 1"]),
    ("SELECT 'a;b'; SELECT 2", ["SELECT 'a;b'", "SELECT 2"]),
    ("SELECT 'it''s;'; SELECT 2", ["SELECT 'it''s;'", "SELECT 2"]),
    ('SELECT "a;b"; SELECT 2', ['SELECT "a;b"', "SELECT 2"]),
    ("SELECT 1 /* ; */; SELECT 2", ["SELECT 1 /* ; */", "SELECT 2"]),
    ("SELECT 1 -- ;\n; SELECT 2", ["SELECT 1 -- ;", "SELECT 2"]),
    ("-- c\nSELECT 1; -- d\nSELECT 2; -- fin", ["-- c\nSELECT 1", "-- d\nSELECT 2"]),
    ("SELECT '/*'; SELECT '*/'", ["SELECT '/*'", "SELECT '*/'"]),
    ("SELECT '--'; SELECT 2", ["SELECT '--'", "SELECT 2"]),
    ("SELECT 'a\\\\'; SELECT 2", ["SELECT 'a\\\\'", "SELECT 2"]),
    (
        "DELETE FROM t WHERE a = 'x;y'; DROP TABLE t",
        ["DELETE FROM t WHERE a = 'x;y'", "DROP TABLE t"],
    ),
    ("SELECT 1;\r\nSELECT 2;\r\n", ["SELECT 1", "SELECT 2"]),
    ("SELECT\t1;\tSELECT\n2", ["SELECT\t1", "SELECT\n2"]),
]
EMPTY = [
    ";",
    ";;;",
    "",
    "   ",
    "\n\t\r\n",
    "-- x",
    "/* x */",
    "/* a */ ; /* b */ ; -- c",
    " ;\n-- z\n ;",
]


@pytest.mark.parametrize("engine", ALL)
@pytest.mark.parametrize(("sql", "expected"), CASES_ALL)
def test_separa_sentencias(sql, expected, engine):
    assert texts(sql, engine) == expected


@pytest.mark.parametrize("engine", ALL)
@pytest.mark.parametrize("sql", EMPTY)
def test_sentencias_vacias_se_omiten(sql, engine):
    assert parse(sql, engine) == ()


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT `a;b` FROM t; SELECT 2", ["SELECT `a;b` FROM t", "SELECT 2"]),
        ("SELECT 1 # ; x\n; SELECT 2", ["SELECT 1 # ; x", "SELECT 2"]),
        ("SELECT 1; # DROP TABLE t", ["SELECT 1"]),
        ("# solo\n", []),
        ("SELECT 1 --x; SELECT 2", ["SELECT 1 --x", "SELECT 2"]),
        ("SELECT 1 -- x; SELECT 2", ["SELECT 1 -- x; SELECT 2"]),
        ("SELECT 1 --\n; SELECT 2", ["SELECT 1 --", "SELECT 2"]),
        ("SELECT /* a /* b */ 1; SELECT 2", ["SELECT /* a /* b */ 1", "SELECT 2"]),
        ("SELECT 1 AS `a``b`; SELECT 2", ["SELECT 1 AS `a``b`", "SELECT 2"]),
        ("SELECT 'a\\nb'; SELECT 2", ["SELECT 'a\\nb'", "SELECT 2"]),
    ],
)
def test_mysql_lexico(sql, expected, engine):
    assert texts(sql, engine) == expected


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT 1 --x; SELECT 2", ["SELECT 1 --x; SELECT 2"]),
        ("SELECT 1 # 2; SELECT 3", ["SELECT 1 # 2", "SELECT 3"]),
        ("SELECT /* a /* b */ ; */ 1; SELECT 2", ["SELECT /* a /* b */ ; */ 1", "SELECT 2"]),
        ("SELECT $$a;b$$; SELECT 2", ["SELECT $$a;b$$", "SELECT 2"]),
        ("SELECT $q$a;$$;b$q$; SELECT 2", ["SELECT $q$a;$$;b$q$", "SELECT 2"]),
        ("SELECT $a$ $b$ ; X $b$ $a$; SELECT 2", ["SELECT $a$ $b$ ; X $b$ $a$", "SELECT 2"]),
        ("SELECT a$b$ FROM t; SELECT 2", ["SELECT a$b$ FROM t", "SELECT 2"]),
        ("SELECT $1; SELECT $2", ["SELECT $1", "SELECT $2"]),
        ("SELECT E'a\\'; x'; SELECT 2", ["SELECT E'a\\'; x'", "SELECT 2"]),
        ("SELECT e'a\\'b'; SELECT 2", ["SELECT e'a\\'b'", "SELECT 2"]),
        ('SELECT 1 AS "a""b"; SELECT 2', ['SELECT 1 AS "a""b"', "SELECT 2"]),
        (
            "DO $$ BEGIN DELETE FROM t; END $$; SELECT 1",
            ["DO $$ BEGIN DELETE FROM t; END $$", "SELECT 1"],
        ),
        ("SELECT 'a\\\\'; SELECT 2", ["SELECT 'a\\\\'", "SELECT 2"]),
    ],
)
def test_postgres_lexico(sql, expected):
    assert texts(sql, PG) == expected


DELIM = "DELIMITER $$\nCREATE PROCEDURE p() BEGIN DELETE FROM t; END$$\nDELIMITER ;\nSELECT 1;"


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        (DELIM, ["CREATE PROCEDURE p() BEGIN DELETE FROM t; END", "SELECT 1"]),
        (
            "DELIMITER //\nSELECT 1//\nSELECT 2//\nDELIMITER ;\nSELECT 3;",
            ["SELECT 1", "SELECT 2", "SELECT 3"],
        ),
        ("delimiter ;;\nSELECT 1;;\ndelimiter ;\nSELECT 2;", ["SELECT 1", "SELECT 2"]),
        ("-- c\nDELIMITER $$\nSELECT 1$$", ["SELECT 1"]),
        ("DELIMITER $$\nSELECT '$$' AS a$$", ["SELECT '$$' AS a"]),
        ("SELECT 1; DELIMITER $$ SELECT 2$$", ["SELECT 1", "DELIMITER $$ SELECT 2$$"]),
        ("DELIMITER\nSELECT 1;", ["DELIMITER\nSELECT 1"]),
        ("DELIMITER 'x'\nSELECT 1;", ["DELIMITER 'x'\nSELECT 1"]),
    ],
)
def test_delimiter(sql, expected, engine):
    assert texts(sql, engine) == expected


def test_delimiter_no_es_directiva_en_postgres():
    stmts = parse("DELIMITER x\nSELECT 1;", PG)
    assert stmts[0].text.startswith("DELIMITER")


def test_mil_sentencias():
    sql = ";\n".join(f"SELECT {i} FROM t WHERE a = {i}" for i in range(1000))
    stmts = parse(sql)
    assert len(stmts) == 1000
    assert stmts[999].text == "SELECT 999 FROM t WHERE a = 999"


def test_texto_exacto_con_comentario_inicial():
    sql = "  /* a */ DELETE FROM t ;"
    (s,) = parse(sql)
    assert (s.start, s.end, s.text) == (2, 23, "/* a */ DELETE FROM t")

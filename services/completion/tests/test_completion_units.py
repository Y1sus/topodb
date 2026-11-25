# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Unidades: quoting por dialecto, escáner léxico, análisis de cláusula y alcance, palabras clave.
import pytest
from tdb_completion import _words
from tdb_completion._analyze import clause_at, expecting_operand, qualifier, scope_refs, to_sig
from tdb_completion._quote import needs_quote, quote
from tdb_completion._scan import scan


@pytest.mark.parametrize(
    ("name", "pg", "expected"),
    [
        ("clientes", False, False),
        ("Clientes", False, False),
        ("Clientes", True, True),
        ("clientes", True, False),
        ("mi tabla", False, True),
        ("mi tabla", True, True),
        ("order", False, True),
        ("ORDER", True, True),
        ("user", False, False),
        ("user", True, True),
        ("a-b", False, True),
        ("1abc", False, True),
        ("_x1$", False, False),
        ("ñandú", False, False),
        ("ñandú", True, False),
        ("Ñandú", True, True),
        ("", False, True),
        ("a`b", False, True),
    ],
)
def test_completion_needs_quote(name, pg, expected):
    assert needs_quote(name, pg) is expected


def test_completion_quote_formas():
    assert quote("a b", False) == "`a b`"
    assert quote("a`b", False) == "`a``b`"
    assert quote('a"b', True) == '"a""b"'
    assert quote("abc", False) == "abc"
    assert quote("abc", False, force=True) == "`abc`"
    assert quote("abc", True, force=True, closing=False) == '"abc'


def kinds(text, pg=False):
    return [(t.kind, text[t.start : t.end]) for t in scan(text, pg).toks]


def test_completion_scan_strings_y_comentarios():
    assert kinds("a 'x;y' b") == [("w", "a"), ("s", "'x;y'"), ("w", "b")]
    assert scan("a 'x;y' b; c", False).seps == [(9, 10)]
    assert kinds("a -- c;\nb") == [("w", "a"), ("c", "-- c;"), ("w", "b")]
    assert kinds("a --c\nb")[1][0] == "p"
    assert kinds("a --c\nb", pg=True)[1][0] == "c"
    assert kinds("a # c\nb")[1][0] == "c"
    assert kinds("a # c\nb", pg=True)[1][0] == "p"
    assert kinds("a /* ; */ b") == [("w", "a"), ("c", "/* ; */"), ("w", "b")]


def test_completion_scan_escapes_por_dialecto():
    assert kinds("'a\\'b' c")[0] == ("s", "'a\\'b'")
    assert kinds("'a\\'b' c", pg=True)[0] == ("s", "'a\\'")
    assert (
        kinds("E'a\\'b' c", pg=True)[0] == ("s", "E'a\\'b'")
        or kinds("E'a\\'b' c", pg=True)[0][0] == "s"
    )
    assert kinds("'it''s'")[0] == ("s", "'it''s'")


def test_completion_scan_dollar_quoting_y_anidados():
    assert kinds("$$a;b$$ x", pg=True)[0] == ("d", "$$a;b$$")
    assert kinds("$t$ $$ $t$ x", pg=True)[0] == ("d", "$t$ $$ $t$")
    assert kinds("/* a /* b */ c */ x", pg=True)[0] == ("c", "/* a /* b */ c */")
    assert kinds("/* a /* b */ c */ x")[0] == ("c", "/* a /* b */")
    assert kinds("$1 + a$", pg=True)[0] == ("n", "$1")


def test_completion_scan_no_cerrados():
    assert kinds("a 'xx")[1] == ("s", "'xx") and not scan("a 'xx", False).toks[1].closed
    assert not scan("/* x", False).toks[0].closed
    t = scan("`ab\nc", False).toks[0]
    assert (t.kind, t.end, t.closed) == ("q", 3, False)


def test_completion_scan_delimiter():
    sc = scan("DELIMITER //\nA; B//\nDELIMITER ;\nC;", False)
    assert sc.seps == [(0, 13), (17, 19), (20, 32), (33, 34)]
    assert [(t.kind, t.start) for t in sc.toks] == [
        ("w", 13),
        ("p", 14),
        ("w", 16),
        ("w", 32),
    ]
    assert scan("x DELIMITER //\n", False).seps == []
    assert scan("DELIMITER //\n", True).seps == []
    assert scan("select 1;\ndelimiter //\nx", False).seps == [(8, 9), (10, 23)]


def sig(text, pg=False):
    return to_sig(text, scan(text, pg).toks)


@pytest.mark.parametrize(
    ("text", "clause"),
    [
        ("SELECT ", "select"),
        ("SELECT a FROM ", "from"),
        ("SELECT a FROM t JOIN ", "from"),
        ("SELECT a FROM t JOIN u ON ", "on"),
        ("SELECT a FROM t JOIN u USING (", "on"),
        ("SELECT a FROM t, u WHERE ", "where"),
        ("SELECT a FROM t GROUP BY ", "group"),
        ("SELECT a FROM t ORDER BY ", "order"),
        ("SELECT a FROM t GROUP BY a HAVING ", "having"),
        ("UPDATE t SET ", "set"),
        ("SET ", "other"),
        ("INSERT INTO t ", "into"),
        ("INSERT INTO t (", "insert_cols"),
        ("INSERT INTO t VALUES (", "values"),
        ("INSERT INTO t ON DUPLICATE KEY UPDATE ", "set"),
        ("DELETE FROM ", "from"),
        ("SELECT a FROM t WHERE x IN (SELECT ", "select"),
        ("SELECT a FROM t WHERE x IN (SELECT y FROM u) AND ", "where"),
        ("SELECT COUNT(", "select"),
        ("SELECT a FROM t LIMIT ", "limit"),
        ("SELECT a UNION ", "start"),
        ("EXPLAIN ", "start"),
        ("DESCRIBE ", "table"),
        ("USE ", "use"),
        ("SHOW TABLES FROM ", "use"),
        ("WITH x AS (", "with"),
        ("CREATE TABLE t (", None),
    ],
)
def test_completion_clause_at(text, clause):
    s = sig(text)
    assert clause_at(s, any(t.up == "UPDATE" for t in s))[0] == clause


def test_completion_clause_insert_target():
    assert clause_at(sig("INSERT INTO db.t ("), False) == ("insert_cols", ("db", "t"))


def test_completion_scope_refs_alias_y_cte():
    refs, ctes = scope_refs(
        sig("WITH c AS (SELECT 1) SELECT * FROM a x, db.b AS y JOIN `c d` ON 1 JOIN (SELECT 1) z")
    )
    assert [(r.db, r.table, r.alias) for r in refs] == [
        (None, "a", "x"),
        ("db", "b", "y"),
        (None, "c d", None),
        (None, None, "z"),
    ]
    assert ctes == ["c"]


def test_completion_scope_refs_ignora_punto_final_y_palabras_de_cierre():
    refs, _ = scope_refs(sig("SELECT * FROM a. "))
    assert refs == []
    refs, _ = scope_refs(sig("SELECT * FROM a WHERE x"))
    assert [(r.table, r.alias) for r in refs] == [("a", None)]
    refs, _ = scope_refs(sig("SELECT * FROM a LEFT JOIN b ON 1"))
    assert [(r.table, r.alias) for r in refs] == [("a", None), ("b", None)]


def test_completion_qualifier():
    assert qualifier(sig("a.")) == ["a"]
    assert qualifier(sig("x.a.")) == ["x", "a"]
    assert qualifier(sig("a")) is None
    assert qualifier(sig("(.")) == []
    assert qualifier(sig("`a b`.")) == ["a b"]


def test_completion_expecting_operand():
    assert expecting_operand(sig(""))
    assert expecting_operand(sig("a ="))
    assert expecting_operand(sig("a,"))
    assert expecting_operand(sig("SELECT"))
    assert not expecting_operand(sig("a"))
    assert not expecting_operand(sig("f(1)"))
    assert not expecting_operand(sig("SELECT *"))
    assert not expecting_operand(sig("a.*"))
    assert expecting_operand(sig("a *"))
    assert not expecting_operand(sig("'x'"))


def test_completion_palabras_clave_vienen_de_sqlglot_y_no_chocan_con_funciones():
    for pg in (False, True):
        kw = set(_words.keywords(pg))
        assert {"SELECT", "WHERE", "JOIN", "LIMIT", "INSERT", "GROUP", "ORDER", "BY"} <= kw
        assert not kw & set(_words.functions(pg))
        assert len(kw) > 120
    assert "ILIKE" in _words.keywords(True)
    assert "ILIKE" not in _words.keywords(False)

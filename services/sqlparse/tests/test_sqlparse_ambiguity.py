# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: ambigüedad léxica entre interpretaciones => UNCLASSIFIED con región completa.
import pytest
from sqlparse_helpers import ALL, MY, MYSQL, PG, K, R, parse, risks

BACKSLASH = "SELECT 'a\\'; DROP TABLE t; --'"


@pytest.mark.parametrize("engine", ALL)
def test_backslash_ambiguo_marca_unclassified_y_no_oculta_drop(engine):
    stmts = parse(BACKSLASH, engine)
    assert len(stmts) == 1
    s = stmts[0]
    assert s.text == BACKSLASH
    assert s.kind is K.OTHER
    assert {R.UNCLASSIFIED, R.DROP, R.DDL, R.WRITE} <= set(s.risks)
    assert s.tables == ("t",)


@pytest.mark.parametrize("engine", ALL)
def test_backslash_ambiguo_incluye_delete_oculto(engine):
    (s,) = parse("SELECT 'x\\'' ; DELETE FROM t", engine)
    assert {R.UNCLASSIFIED, R.DELETE_WITHOUT_WHERE, R.WRITE} <= set(s.risks)
    assert s.text.endswith("DELETE FROM t")


@pytest.mark.parametrize("engine", MY)
def test_insert_con_comilla_escapada_en_mysql_es_ambiguo(engine):
    assert {R.UNCLASSIFIED, R.WRITE} <= set(risks("INSERT INTO t VALUES ('it\\'s')", engine))


@pytest.mark.parametrize("engine", ALL)
def test_backslash_doble_no_es_ambiguo(engine):
    stmts = parse("SELECT 'a\\\\'; DROP TABLE t", engine)
    assert [s.text for s in stmts] == ["SELECT 'a\\\\'", "DROP TABLE t"]
    assert R.UNCLASSIFIED not in stmts[0].risks
    assert R.UNCLASSIFIED not in stmts[1].risks


@pytest.mark.parametrize("engine", ALL)
def test_estring_de_postgres_no_es_ambiguo(engine):
    stmts = parse("SELECT E'a\\'; DROP TABLE t; --'; SELECT 2", engine)
    if engine is PG:
        assert [s.text for s in stmts] == ["SELECT E'a\\'; DROP TABLE t; --'", "SELECT 2"]
        assert all(R.UNCLASSIFIED not in s.risks for s in stmts)


def test_la_ambiguedad_no_contamina_sentencias_vecinas():
    stmts = parse("SELECT 1; SELECT 'a\\'; DROP TABLE t; --'", MYSQL)
    assert stmts[0].text == "SELECT 1"
    assert R.UNCLASSIFIED not in stmts[0].risks
    assert R.UNCLASSIFIED in stmts[1].risks


def test_no_backslash_escapes_a_mitad_de_script():
    sql = "SELECT 1; SET sql_mode = 'NO_BACKSLASH_ESCAPES'; SELECT 'a\\'; DROP TABLE t; --'"
    stmts = parse(sql, MYSQL)
    assert [s.kind for s in stmts][:2] == [K.SELECT, K.OTHER]
    assert {R.UNCLASSIFIED, R.DROP} <= set(stmts[-1].risks)


def test_region_ambigua_en_postgres_cubre_las_dos_lecturas():
    stmts = parse("SELECT 'a\\'; DROP TABLE t; --'; SELECT 3", PG)
    assert len(stmts) == 1
    assert {R.UNCLASSIFIED, R.DROP} <= set(stmts[0].risks)


@pytest.mark.parametrize("engine", MY)
def test_comillas_dobles_con_backslash_en_mysql(engine):
    (s,) = parse('SELECT "a\\"b; c"; SELECT 2', engine)
    assert R.UNCLASSIFIED in s.risks


@pytest.mark.parametrize("engine", MY)
def test_comentario_ejecutable_con_comilla_y_cierre_ambiguo(engine):
    (s,) = parse("/*! SELECT '*/' */", engine)
    assert R.UNCLASSIFIED in s.risks


@pytest.mark.parametrize("engine", ALL)
@pytest.mark.parametrize(
    "sql", ["SELECT 'abc; DROP TABLE t", 'SELECT "abc', "SELECT 1 /* oops; DROP"]
)
def test_construcciones_sin_cerrar_son_unclassified(sql, engine):
    stmts = parse(sql, engine)
    assert len(stmts) == 1
    assert R.UNCLASSIFIED in stmts[0].risks


def test_dollar_sin_cerrar_es_unclassified():
    (s,) = parse("SELECT $$ sin cerrar; DROP TABLE t", PG)
    assert R.UNCLASSIFIED in s.risks


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT $a-b$ ; DROP TABLE t; $a-b$",
        "SELECT $$a$$$b$ ; DROP TABLE t; $b$",
    ],
)
def test_discrepancia_con_el_tokenizador_de_sqlglot_es_unclassified(sql):
    (s,) = parse(sql, PG)
    assert s.text == sql
    assert {R.UNCLASSIFIED, R.DROP} <= set(s.risks)


def test_sin_discrepancia_el_tokenizador_no_marca_nada():
    stmts = parse("SELECT $a$ ; $a$; DROP TABLE t; SELECT 1 /* ; */", PG)
    assert [s.text for s in stmts] == ["SELECT $a$ ; $a$", "DROP TABLE t", "SELECT 1 /* ; */"]
    assert all(R.UNCLASSIFIED not in s.risks for s in stmts)

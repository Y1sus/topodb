# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: entradas hostiles no lanzan excepción y fallan cerrado.
# ruff: noqa: E501, S608
import pytest
from sqlparse_helpers import ALL, PG, R, parse
from tdb_contracts import Engine
from tdb_sqlparse import parse_script

HOSTILE = [
    "", " ", "\x00", "\x00\x00;\x00", "SELECT\x00 1; DELETE FROM t", "-- \x00", "/* \x00 */", "'\x00'",
    "﻿SELECT 1", "SELECT 'ñ😀'; DELETE FROM t", "DELETE FROM `ñ😀`", "ǅ" * 100, " ; ",
    "SELECT 1\u0085; SELECT 2", "\U0001f600" * 50,
    "'" * 1001, '"' * 1001, "`" * 1001, "$" * 1001, "/*" * 500, "*/" * 500, "--" * 500, "#" * 500,
    "\\" * 1001, "'\\" * 500, ";" * 5000, "(" * 5000 + ")" * 5000, "((((" * 200,
    "DELIMITER " * 50, "DELIMITER $$\n" * 50, "/*!" * 100, "/*!50000 " * 100 + "*/" * 100,
    "SELECT " + "1," * 2000 + "1", "WITH " + "a AS (SELECT 1), " * 300 + "z AS (SELECT 1) SELECT 1",
    "SELECT " + "(" * 150 + "1" + ")" * 150, "DELETE FROM t WHERE " + "NOT " * 400 + "TRUE",
    "SELECT 1 " + "UNION SELECT 1 " * 300,
]  # fmt: skip


@pytest.mark.parametrize("engine", ALL)
@pytest.mark.parametrize("sql", HOSTILE)
def test_hostiles_no_lanzan_y_respetan_rangos(sql, engine):
    stmts = parse(sql, engine)
    for s in stmts:
        assert s.text == sql[s.start : s.end]


@pytest.mark.parametrize("engine", ALL)
def test_un_megabyte_de_parentesis_anidados(engine):
    sql = "(" * 1_000_000
    stmts = parse(sql, engine)
    assert len(stmts) == 1
    assert R.UNCLASSIFIED in stmts[0].risks
    assert stmts[0].end == len(sql)


@pytest.mark.parametrize("engine", ALL)
def test_select_con_anidamiento_profundo_es_unclassified(engine):
    (s,) = parse("SELECT " + "(" * 500 + "1" + ")" * 500, engine)
    assert R.UNCLASSIFIED in s.risks


@pytest.mark.parametrize("engine", ALL)
def test_cadena_enorme_sin_cerrar(engine):
    sql = "SELECT '" + "a\\" * 300_000
    (s,) = parse(sql, engine)
    assert R.UNCLASSIFIED in s.risks


@pytest.mark.parametrize("bad", [None, 1, 1.5, b"SELECT 1", ["SELECT 1"], object()])
def test_entrada_no_str_lanza_typeerror(bad):
    with pytest.raises(TypeError):
        parse_script(bad, PG)  # type: ignore[arg-type]


def test_motor_acepta_cadena_y_rechaza_desconocido():
    assert parse_script("SELECT 1", "postgresql")[0].text == "SELECT 1"  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        parse_script("SELECT 1", "oracle")  # type: ignore[arg-type]


def test_mongodb_no_es_sql_y_se_rechaza():
    with pytest.raises(ValueError, match="mongoparse"):
        parse_script("db.x.find({})", Engine.MONGODB)


def test_sentencia_solo_nul_se_emite_y_es_unclassified():
    (s,) = parse("\x00")
    assert R.UNCLASSIFIED in s.risks


def test_parse_script_nunca_lanza_aunque_sqlglot_falle(monkeypatch):
    import sqlglot

    def boom(*a, **k):
        raise RecursionError

    monkeypatch.setattr(sqlglot, "parse", boom)
    monkeypatch.setattr(sqlglot, "tokenize", boom)
    stmts = parse("DELETE FROM t; SELECT zzz_unico_1 FROM t", ALL[0])
    assert all(R.UNCLASSIFIED in s.risks for s in stmts)
    assert R.DELETE_WITHOUT_WHERE in stmts[0].risks


def test_fallo_interno_conserva_riesgos_por_palabra_clave(monkeypatch):
    from tdb_sqlparse import _script

    def boom(*a, **k):
        raise RuntimeError

    monkeypatch.setattr(_script, "_parse", boom)
    (s,) = parse_script("DROP TABLE t; DELETE FROM u", ALL[0])
    assert {R.UNCLASSIFIED, R.DROP, R.DELETE_WITHOUT_WHERE, R.WRITE} <= set(s.risks)


def test_fallo_en_clasificacion_conserva_riesgos_por_palabra_clave(monkeypatch):
    from tdb_sqlparse import _classify

    def boom(*a, **k):
        raise RuntimeError

    monkeypatch.setattr(_classify, "_classify", boom)
    r = _classify.classify("TRUNCATE TABLE zz_nuevo", False)
    assert {R.UNCLASSIFIED, R.TRUNCATE, R.DDL, R.WRITE} <= set(r.risks)


def test_implied_risks_no_falla_con_basura():
    from tdb_sqlparse._classify import implied_risks

    assert implied_risks("\x00\ud800 delete \U0001f600") >= {R.UNCLASSIFIED, R.DELETE_WITHOUT_WHERE}
    assert implied_risks("") == {R.UNCLASSIFIED}


def test_textos_grandes_no_se_guardan_en_cache():
    from tdb_sqlparse import _classify

    _classify._classify.cache_clear()
    big = "INSERT INTO t VALUES " + ",".join(f"({i},'x')" for i in range(2000))
    assert len(big) > _classify.CACHE_MAX_CHARS
    (s,) = parse(big)
    assert s.kind.value == "insert"
    assert _classify._classify.cache_info().currsize == 0

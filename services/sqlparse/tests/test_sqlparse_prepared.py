# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de las cadenas SET/PREPARE/EXECUTE: qué se resuelve, qué sigue bloqueado.
# ruff: noqa: S608
import pytest
from sqlparse_helpers import MY, MYSQL, PG, K, R, one
from tdb_sqlparse import parse_script, prepared_dependencies, resolve_prepared

UNC = {R.UNCLASSIFIED}
DDL = {R.DDL, R.WRITE}
DROP = {R.DROP, R.DDL, R.WRITE}

ADD = "ALTER TABLE demo ADD COLUMN x double(24,8) DEFAULT NULL, ADD INDEX ix_x (x)"
CHAIN = (
    "-- agrega la columna si falta\n"
    "SET @t := 'demo';\n"
    "SET @c := (SELECT COUNT(*) FROM information_schema.columns WHERE table_name = @t);\n"
    f"SET @s := IF(@c = 0, '{ADD}', 'DO 1');\n"
    "PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;\n"
)


def solve(sql, engine=MYSQL):
    return resolve_prepared(parse_script(sql, engine), engine)


def execute_of(sql, engine=MYSQL):
    return next(s for s in solve(sql, engine) if s.text.upper().find("EXECUTE") >= 0)


def chain(value, execute="EXECUTE st"):
    return f"SET @s := {value};\nPREPARE st FROM @s;\n{execute}"


@pytest.mark.parametrize("engine", MY)
def test_script_idempotente_completo_queda_sin_unclassified(engine):
    found = solve(CHAIN * 3, engine)
    assert len(found) == 18
    assert not any(R.UNCLASSIFIED in s.risks for s in found)
    for run in [s for s in found if s.text.startswith("EXECUTE")]:
        assert (run.kind, set(run.risks), run.tables) == (K.DDL, DDL, ("demo",))
    assert all(not s.risks for s in found if s.text.startswith("PREPARE"))


def test_la_resolucion_no_toca_texto_ni_rangos():
    before = parse_script(CHAIN, MYSQL)
    after = resolve_prepared(before, MYSQL)
    assert [(s.text, s.start, s.end) for s in after] == [(s.text, s.start, s.end) for s in before]
    assert all(CHAIN[s.start : s.end] == s.text for s in after)
    assert resolve_prepared(after, MYSQL) == after


def test_parse_script_solo_nunca_resuelve():
    risks = [set(s.risks) for s in parse_script(CHAIN, MYSQL)]
    assert risks[3] == UNC and risks[4] == UNC


VALID = [
    (chain("'DO 1'"), K.OTHER, set()),
    (chain("'DELETE FROM demo'"), K.DELETE, {R.DELETE_WITHOUT_WHERE, R.WRITE}),
    ("SET @s = 'DROP TABLE demo';PREPARE st FROM @s;EXECUTE st", K.DDL, DROP),
    ("PREPARE st FROM 'DELETE FROM demo'; EXECUTE st", K.DELETE, {R.DELETE_WITHOUT_WHERE, R.WRITE}),
    ("SET @S := 'DO 1'; PREPARE St FROM @s; execute sT", K.OTHER, set()),
    (chain(f"IF(@c = 0, '{ADD}', 'DROP TABLE x')"), K.DDL, DROP),
    (chain("IF(@c, 'SELECT * FROM demo', 'DELETE FROM demo WHERE id = 1')"), K.DELETE,
     {R.SELECT_WITHOUT_WHERE_OR_LIMIT, R.WRITE}),
    (chain("IF(NOT (@c >= 1 AND @d <> -2) OR @e IS NOT NULL, 'DO 1', 'DO 2')"), K.OTHER, set()),
    (chain("CASE WHEN @c = 0 THEN 'DO 1' WHEN @c = 1 THEN 'TRUNCATE demo' ELSE 'DO 1' END"),
     K.DDL, {R.TRUNCATE, R.DDL, R.WRITE}),
    (chain("CASE @c WHEN 1 THEN 'DO 1' ELSE 'UPDATE demo SET a = 1' END"), K.UPDATE,
     {R.UPDATE_WITHOUT_WHERE, R.WRITE}),
    (chain("'SELECT ''a;b'' AS aviso'"), K.SELECT, set()),
    (chain("'ALTER TABLE demo ADD c varchar(9) COMMENT ''año; DROP TABLE x'''"), K.DDL, DDL),
    (chain("'DELETE FROM demo WHERE ?'", "EXECUTE st USING @a"), K.DELETE,
     {R.DELETE_WITHOUT_WHERE, R.WRITE}),
    (chain("'DELETE FROM demo WHERE id = ? AND a = ?'", "EXECUTE st USING @a, @B"), K.DELETE,
     {R.WRITE}),
    ("/* uno */ SET @s := 'DO 1'; # dos\nPREPARE /* tres */ st FROM @s; -- cuatro\nEXECUTE st",
     K.OTHER, set()),
    (chain("'-- nota\nDROP TABLE demo'"), K.DDL, DROP),
]  # fmt: skip


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(("sql", "kind", "risks"), VALID)
def test_formas_cerradas_toman_el_riesgo_de_lo_que_se_ejecuta(sql, kind, risks, engine):
    found = solve(sql, engine)
    last = found[-1]
    assert (last.kind, set(last.risks)) == (kind, risks)
    assert not any(R.UNCLASSIFIED in s.risks for s in found)


def test_la_sentencia_preparada_cuenta_un_nivel_de_anidacion(monkeypatch):
    from tdb_sqlparse import _classify

    monkeypatch.setattr(_classify, "MAX_NESTING", 0)
    _classify._classify.cache_clear()
    try:
        found = solve(chain("'DELETE FROM demo'"))
        assert [set(s.risks) for s in found[1:]] == [UNC, UNC]
    finally:
        _classify._classify.cache_clear()


def test_las_tablas_son_la_union_de_las_ramas():
    sql = chain("IF(@c, 'DELETE FROM b WHERE i = 1', 'INSERT INTO a VALUES (1)')")
    assert execute_of(sql).tables == ("a", "b")


BAD_VALUES = [
    "CONCAT('DROP ', 'TABLE x')",
    "'DO 1' || ''",
    "'DO 1' 'DROP TABLE x'",
    "@otra",
    "columna",
    "NULL",
    "1",
    "(SELECT q FROM t)",
    "IF(@c = 0, 'DO 1', NULL)",
    "IF(@c = 0, 'DO 1', @x)",
    "IF(@c = 0, 'DO 1', col)",
    "IF(@c = 0, 'DO 1')",
    "IF(@c = 0, 'DO 1', 'DO 2', 'DO 3')",
    "IF(@c = 0, 'DO 1', 'DO 2') 'x'",
    "IF(f() = 0, 'DO 1', 'DO 2')",
    "IF(SLEEP(1), 'DO 1', 'DO 2')",
    "IF((SELECT 1), 'DO 1', 'DO 2')",
    "IF(EXISTS (SELECT 1), 'DO 1', 'DO 2')",
    "IF(@c := 1, 'DO 1', 'DO 2')",
    "IF(@@version, 'DO 1', 'DO 2')",
    "IF(@c = 'a', 'DO 1', 'DO 2')",
    "IFNULL(@c, 'DO 1')",
    "COALESCE('DO 1')",
    "CASE WHEN @c THEN 'DO 1' END",
    "CASE WHEN @c THEN 'DO 1' ELSE NULL END",
    "CASE WHEN @c THEN @x ELSE 'DO 1' END",
    "CASE WHEN f() THEN 'DO 1' ELSE 'DO 1' END",
    "CASE ELSE 'DO 1' END",
    "_utf8mb4'DO 1'",
    "N'DO 1'",
    "X'444F2031'",
    "0x444F2031",
    "b'1'",
    '"DO 1"',
    "'SELECT \"a\" FROM t'",
    "'DELETE FROM t WHERE a = ''x\\\\'' OR 1'",
    "'DO 1\\n'",
    "'DO 1' COLLATE utf8mb4_bin",
    "'DO 1', @s = 'DROP TABLE x'",
    "'DO 1', @@sql_mode = ''",
    "/*! 'DROP TABLE x', */ 'DO 1'",
    "'DO 1' /*!, @s = 'DROP TABLE x' */",
    "'DO 1' /*M!100100 , @s = 'DROP TABLE x' */",
    "/*+ SET_VAR(sql_mode='') */ 'DO 1'",
    "'DROP /*! TABLE x */'",
    "'SELECT /*+ MAX_EXECUTION_TIME(1) */ 1'",
    "''",
    "'-- solo un comentario'",
    "'DO 1; DROP TABLE x'",
    "'DO 1;'",
    "'; DROP TABLE x'",
    "'delimiter x\nDROP TABLE x'",
    "'DO SLEEP(1)'",
    "'CALL p()'",
    "'USE otra'",
    "'SET @s = ''DROP TABLE x'''",
    "'SET STATEMENT max_statement_time=1 FOR DROP TABLE x'",
    "'BEGIN'",
    "'COMMIT'",
    "'EXECUTE otra'",
    "'PREPARE otra FROM ''DROP TABLE x'''",
    "'EXECUTE IMMEDIATE ''DROP TABLE x'''",
    "'LOAD DATA INFILE ''x'' INTO TABLE t'",
    "'CREATE USER u IDENTIFIED BY ''sintetica'''",
    "'ALTER USER u IDENTIFIED BY ''sintetica'''",
    "'GRANT ALL ON *.* TO u'",
    "'DELETE FROM demo WHERE ñ'",
    "'DROP TABLE x --\x7f'",
    "'DO 1\x00'",
    "'esto no es sql'",
    "IF(@c, 'DO 1', 'esto no es sql')",
]


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize("value", BAD_VALUES)
def test_origen_abierto_o_dudoso_sigue_sin_clasificar(value, engine):
    found = solve(chain(value), engine)
    assert R.UNCLASSIFIED in found[-1].risks, [s.text for s in found]
    assert any(R.UNCLASSIFIED in s.risks for s in found if "PREPARE" in s.text)


BROKEN = [
    "SET @s := 'DO 1'; SELECT 1; PREPARE st FROM @s; EXECUTE st",
    "SET @s := 'DO 1'; SET @s := CONCAT('DROP ', 'TABLE x'); PREPARE st FROM @s; EXECUTE st",
    "SET @s := 'DO 1'; SET @c = 1; PREPARE st FROM @s; EXECUTE st",
    "SET @otra := 'DO 1'; PREPARE st FROM @s; EXECUTE st",
    "PREPARE st FROM @s; EXECUTE st",
    "SELECT @s := 'DO 1'; PREPARE st FROM @s; EXECUTE st",
    "SELECT 'DO 1' INTO @s; PREPARE st FROM @s; EXECUTE st",
    "SET @s := 'DO 1'; PREPARE st FROM @s; SELECT 1; EXECUTE st",
    "SET @s := 'DO 1'; PREPARE st FROM @s; SET @a = 1; EXECUTE st",
    "SET @s := 'DO 1'; PREPARE st FROM @s; EXECUTE otra",
    "SET @s := 'DO 1'; PREPARE st FROM @s; EXECUTE st; EXECUTE st",
    "SET @s := 'DO 1'; PREPARE st FROM @s; DEALLOCATE PREPARE st; EXECUTE st",
    "PREPARE st FROM 'DO 1'; PREPARE st FROM CONCAT('DROP ', 'TABLE x'); EXECUTE st",
    "PREPARE st FROM 'DO 1' 'x'; EXECUTE st",
    "PREPARE `st` FROM 'DO 1'; EXECUTE `st`",
    'PREPARE st FROM "DO 1"; EXECUTE st',
    "PREPARE immediate FROM 'DO 1'; EXECUTE immediate",
    "PREPARE ſt FROM 'DO 1'; EXECUTE st",
    "PREPARE st FROM 'DO 1'; EXECUTE ＳT",
    "PREPARE st FROM 'DO 1'; EXECUTE\xa0st",
    "PREPARE st FROM 'DO 1'; EXECUTE st USING 1",
    "PREPARE st FROM 'DO 1'; EXECUTE st USING (SELECT 1)",
    "PREPARE st FROM 'DO 1'; EXECUTE st USING @a := 1",
    "PREPARE st FROM 'DO 1'; /*!50000 EXECUTE st */",
    "PREPARE st FROM 'DO 1'; EXECUTE st /*! USING @a */",
    "SET @`s` := 'DROP TABLE x'; PREPARE st FROM @s; EXECUTE st",
    "SET @s.x := 'DO 1'; PREPARE st FROM @s.x; EXECUTE st",
    "SET GLOBAL @s := 'DO 1'; PREPARE st FROM @s; EXECUTE st",
    "SET @@s := 'DO 1'; PREPARE st FROM @s; EXECUTE st",
    "SET @s := 'DO 1' --x\n; PREPARE st FROM @s; EXECUTE st",
    "EXECUTE IMMEDIATE 'DO 1'",
    "PREPARE st FROM 'DO 1'; EXECUTE IMMEDIATE 'DROP TABLE x'",
]


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize("sql", BROKEN)
def test_cadena_interrumpida_o_ambigua_deja_el_execute_bloqueado(sql, engine):
    assert R.UNCLASSIFIED in solve(sql, engine)[-1].risks


def test_execute_y_prepare_sueltos_no_heredan_nada():
    st = solve("EXECUTE st")[0]
    assert (st.kind, set(st.risks)) == (K.OTHER, UNC)
    assert set(solve("PREPARE st FROM @s")[0].risks) == UNC


def test_postgres_no_se_resuelve():
    sql = "PREPARE st FROM 'DO 1'; EXECUTE st"
    assert resolve_prepared(parse_script(sql, PG), PG) == parse_script(sql, PG)
    assert prepared_dependencies(parse_script(sql, PG), PG) == {}


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    "sql",
    [
        "DO 1",
        "do (1 + 2) * 3, 'a;b', NULL IS NOT TRUE",
        "/* c */ DO 1 -- fin",
        "DEALLOCATE PREPARE st",
        "deallocate /* c */ prepare St",
        "DROP PREPARE st",
        "# c\nDrOp PrEpArE st",
    ],
)
def test_do_literal_y_liberar_sentencia_no_tienen_riesgo(sql, engine):
    st = one(sql, engine)
    assert (st.kind, st.risks) == (K.OTHER, ())


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    "sql",
    [
        "DO",
        "DO SLEEP(1)",
        "DO f()",
        "DO db.f()",
        "DO `f`()",
        'DO "a"',
        "DO a",
        "DO @a",
        "DO @a := 1",
        "DO 1 := 2",
        "DO @@version",
        "DO CURRENT_USER",
        "DO (SELECT 1)",
        "DO 1 FROM t",
        "DO 1 INTO @a",
        "DO _utf8'a'",
        "DO 'a\\b'",
        "DO 1 /*!, SLEEP(9) */",
        "DO /*M!100000 SLEEP(9), */ 1",
        "DO /*+ X */ 1",
        "DO 1 --x",
        "DEALLOCATE PREPARE",
        "DEALLOCATE PREPARE a, b",
        "DEALLOCATE PREPARE `a`",
        "DEALLOCATE PREPARE a b",
        "DEALLOCATE a",
        "DROP PREPARE",
        "DROP PREPARE a, b",
        "DROP PREPARE a CASCADE",
        "DROP PREPARE a.b",
        "DROP PREPARE /*! a, */ b",
        "DROP /*!50000 TABLE t -- */ PREPARE a",
    ],
)
def test_do_y_drop_prepare_inexactos_siguen_sin_clasificar(sql, engine):
    assert R.UNCLASSIFIED in one(sql, engine).risks


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE prepare",
        "DROP TEMPORARY TABLE prepare",
        "DROP TABLE /* PREPARE st */ x",
        "DROP /* PREPARE st */ TABLE x",
        "DROP PREPARE st; DROP TABLE x",
    ],
)
def test_ningun_otro_drop_se_cuela_como_drop_prepare(sql, engine):
    assert any(R.DROP in s.risks for s in parse_script(sql, engine))


@pytest.mark.parametrize("sql", ["DO 1", "DROP PREPARE st", "DEALLOCATE PREPARE st"])
def test_en_postgres_las_formas_inertes_siguen_bloqueadas(sql):
    assert R.UNCLASSIFIED in one(sql, PG).risks


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    "sql",
    [
        "SET STATEMENT max_statement_time=1 FOR DROP TABLE t",
        "set/**/statement sort_buffer_size=1 for drop table t",
        "SET /*M!100100 STATEMENT max_statement_time=1 FOR */ DROP TABLE t",
    ],
)
def test_set_statement_de_mariadb_no_oculta_lo_que_ejecuta(sql, engine):
    assert {R.UNCLASSIFIED, R.DROP} <= set(one(sql, engine).risks)


def test_dependencias_del_bloque_idempotente():
    found = solve(CHAIN)
    assert prepared_dependencies(found, MYSQL) == {2: (1,), 3: (2,), 4: (3,)}


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SET @s := CONCAT('a'); PREPARE st FROM @s; EXECUTE st", {1: (0,), 2: (1,)}),
        ("SET @s = 'x'; SELECT 1; PREPARE st FROM @S; SELECT 2; EXECUTE `ST`", {2: (0,), 4: (2,)}),
        ("PREPARE st FROM 'DO 1'; EXECUTE st; EXECUTE st", {1: (0,), 2: (0,)}),
        ("SELECT 'x' INTO @s; PREPARE st FROM @s", {1: (0,)}),
        ("SELECT @s := 'x'; PREPARE st FROM @s", {1: (0,)}),
        ("SET @a = 1; PREPARE st FROM 'SELECT ?'; EXECUTE st USING @a", {2: (0, 1)}),
        ("/*!50000 PREPARE st FROM 'DO 1' */; /*! EXECUTE st */", {1: (0,)}),
        ("SET @s = 'DO 1'; PREPARE st FROM @s; EXECUTE IMMEDIATE @s", {1: (0,), 2: (0,)}),
        ("SET @c = 1; SET @s = IF(@c, 'a', 'b'); PREPARE st FROM @s", {1: (0,), 2: (1,)}),
        ("SELECT 1; EXECUTE otra; SELECT @s", {}),
        ("SET @`S` = 'x'; PREPARE`st`FROM@'s'; EXECUTE`st`", {1: (0,), 2: (1,)}),
        ("SET @c = 1; SET @x = IF(@c, 'a', 'b'); EXECUTE otra", {}),
        ("SET @c = 1; SET @x = IF(@c, 'a', 'b')", {}),
    ],
)
def test_dependencias_cubren_cadenas_sin_resolver(sql, expected):
    assert prepared_dependencies(parse_script(sql, MYSQL), MYSQL) == expected


@pytest.mark.parametrize(
    "where",
    ["?", "NOT ?", "? = ?", "1 = ?", "? IS NOT NULL", "id = ? OR ?", "? OR id = 5", "id > ?"],
)
@pytest.mark.parametrize("head", ["DELETE FROM demo", "UPDATE demo SET a = 1"])
def test_un_parametro_nunca_es_menos_estricto_que_una_variable(head, where):
    prepared = solve(f"PREPARE st FROM '{head} WHERE {where}'; EXECUTE st USING @a, @b")
    direct = one(f"{head} WHERE {where.replace('?', '@a')}", MYSQL)
    assert set(direct.risks) <= set(prepared[-1].risks)
    assert R.UNCLASSIFIED not in prepared[-1].risks

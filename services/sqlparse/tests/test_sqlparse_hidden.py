# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: escrituras ocultas (CTE), EXPLAIN ANALYZE y comandos opacos (falla cerrado).
# ruff: noqa: E501
import pytest
from sqlparse_helpers import ALL, MY, PG, K, R, one

DWW = {R.DELETE_WITHOUT_WHERE, R.WRITE}
UNC = {R.UNCLASSIFIED}


@pytest.mark.parametrize(
    ("sql", "kind", "expected"),
    [
        (
            "WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d",
            K.DELETE,
            DWW | {R.SELECT_WITHOUT_WHERE_OR_LIMIT},
        ),
        ("WITH d AS (DELETE FROM t RETURNING *) SELECT 1", K.DELETE, DWW),
        (
            "WITH u AS (UPDATE t SET a = 1 RETURNING *) SELECT 1",
            K.UPDATE,
            {R.UPDATE_WITHOUT_WHERE, R.WRITE},
        ),
        ("WITH d AS (DELETE FROM t WHERE a = 1 RETURNING *) SELECT 1", K.DELETE, {R.WRITE}),
        ("WITH i AS (INSERT INTO t VALUES (1) RETURNING *) SELECT 1", K.INSERT, {R.WRITE}),
        ("WITH a AS (SELECT 1), d AS (DELETE FROM t RETURNING *) SELECT 1", K.DELETE, DWW),
        ("WITH d AS (DELETE FROM t WHERE 1=1 RETURNING *) SELECT 1", K.DELETE, DWW),
        (
            "SELECT * FROM (WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d) x WHERE 1 = 0",
            K.DELETE,
            DWW,
        ),
        (
            "WITH x AS (SELECT * FROM u) DELETE FROM t WHERE id IN (SELECT id FROM x)",
            K.DELETE,
            {R.WRITE},
        ),
        ("WITH x AS (SELECT 1) DELETE FROM t", K.DELETE, DWW),
        ("WITH x AS (SELECT 1 AS a) INSERT INTO t SELECT * FROM x", K.INSERT, {R.WRITE}),
    ],
)
def test_escritura_oculta_en_cte_postgres(sql, kind, expected):
    s = one(sql, PG)
    assert s.kind is kind
    assert set(s.risks) == expected


@pytest.mark.parametrize("engine", ALL)
def test_cte_con_delete_se_marca_aunque_la_raiz_sea_select(engine):
    s = one("WITH d AS (DELETE FROM t RETURNING *) SELECT 1", engine)
    assert {R.WRITE, R.DELETE_WITHOUT_WHERE} <= set(s.risks)
    assert s.kind is not K.SELECT
    assert s.tables == ("t",)


@pytest.mark.parametrize("engine", ALL)
@pytest.mark.parametrize(
    ("sql", "kind", "expected"),
    [
        ("EXPLAIN SELECT * FROM t", K.SELECT, set()),
        ("EXPLAIN DELETE FROM t", K.SELECT, set()),
        ("EXPLAIN INSERT INTO t VALUES (1)", K.SELECT, set()),
        ("EXPLAIN ANALYZE DELETE FROM t", K.DELETE, DWW),
        ("EXPLAIN ANALYZE SELECT * FROM t", K.SELECT, {R.SELECT_WITHOUT_WHERE_OR_LIMIT}),
        ("EXPLAIN ANALYZE UPDATE t SET a = 1 WHERE id = 1", K.UPDATE, {R.WRITE}),
        ("EXPLAIN ANALYZE INSERT INTO t VALUES (1)", K.INSERT, {R.WRITE}),
        ("explain analyze delete from t", K.DELETE, DWW),
        ("EXPLAIN ANALYZE EXPLAIN ANALYZE DELETE FROM t", K.DELETE, DWW),
        ("EXPLAIN ANALYZE", K.OTHER, UNC),
        ("EXPLAIN", K.OTHER, UNC),
    ],
)
def test_explain(sql, kind, expected, engine):
    s = one(sql, engine)
    assert (s.kind, set(s.risks)) == (kind, expected)


@pytest.mark.parametrize(
    ("sql", "kind", "expected"),
    [
        ("EXPLAIN (ANALYZE) DELETE FROM t", K.DELETE, DWW),
        (
            "EXPLAIN (ANALYZE, BUFFERS) UPDATE t SET a = 1",
            K.UPDATE,
            {R.UPDATE_WITHOUT_WHERE, R.WRITE},
        ),
        ("EXPLAIN (ANALYZE false) DELETE FROM t", K.DELETE, DWW),
        ("explain analyse delete from t", K.DELETE, DWW),
        ("EXPLAIN (FORMAT JSON) DELETE FROM t", K.SELECT, set()),
        ("EXPLAIN VERBOSE SELECT 1", K.SELECT, set()),
        ("EXPLAIN ANALYZE WITH d AS (DELETE FROM t RETURNING *) SELECT 1", K.DELETE, DWW),
        ("EXPLAIN WITH d AS (DELETE FROM t RETURNING *) SELECT 1", K.SELECT, set()),
    ],
)
def test_explain_de_postgres(sql, kind, expected):
    s = one(sql, PG)
    assert (s.kind, set(s.risks)) == (kind, expected)


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    ("sql", "kind", "expected"),
    [
        ("EXPLAIN FORMAT=JSON DELETE FROM t", K.SELECT, set()),
        ("EXPLAIN ANALYZE FORMAT=TREE DELETE FROM t", K.DELETE, DWW),
        ("DESCRIBE DELETE FROM t", K.SELECT, set()),
        ("DESC ANALYZE DELETE FROM t", K.DELETE, DWW),
        ("ANALYZE DELETE FROM t", K.DELETE, DWW),
        ("ANALYZE TABLE t", K.OTHER, {R.WRITE}),
        ("EXPLAIN ANALYZE REPLACE INTO t VALUES (1)", K.INSERT, {R.WRITE}),
    ],
)
def test_explain_de_mysql(sql, kind, expected, engine):
    s = one(sql, engine)
    assert (s.kind, set(s.risks)) == (kind, expected)


OPAQUE = [
    "CALL p()", "call p()", "CALL db.p(1, 2)", "EXECUTE stmt",
    "FOO BAR", "1", "@a = 1", "'x'", "BEGIN DELETE FROM t", "SELEC * FROM t",
    ")(", "WITH", "ＤELETE FROM t", "dеlete from t",
]  # fmt: skip
OPAQUE_MY = [
    "PREPARE stmt FROM 'DELETE FROM t'", "DO SLEEP(1)", "LOCK TABLES t WRITE", "UNLOCK TABLES",
    "HANDLER t OPEN", "KILL 5", "RESET MASTER", "START SLAVE", "START REPLICA",
    "SELECT * FROM t PROCEDURE ANALYSE()", "SELECT a, b INTO @x, @y FROM t WHERE id = 1",
    "SET STATEMENT max_statement_time=1 FOR DROP TABLE t",
]  # fmt: skip
OPAQUE_PG = [
    "DO $$ BEGIN DELETE FROM t; END $$",
    "PREPARE p AS DELETE FROM t",
    "DEALLOCATE PREPARE stmt",
    "DO 'DELETE FROM t'",
    "DROP PREPARE stmt",
    "LOAD 'lib'",
    "SELECT $$ x",
]


@pytest.mark.parametrize("engine", ALL)
@pytest.mark.parametrize("sql", OPAQUE)
def test_comandos_opacos_son_unclassified(sql, engine):
    s = one(sql, engine)
    assert s.kind is K.OTHER
    assert set(s.risks) == UNC


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize("sql", OPAQUE_MY)
def test_comandos_opacos_de_mysql(sql, engine):
    assert R.UNCLASSIFIED in one(sql, engine).risks


@pytest.mark.parametrize("sql", OPAQUE_PG)
def test_comandos_opacos_de_postgres(sql):
    assert R.UNCLASSIFIED in one(sql, PG).risks


def test_select_roto_con_from_conserva_select_sin_filtro():
    s = one("SELECT * FROM t WHERE")
    assert (s.kind, set(s.risks)) == (K.OTHER, {R.SELECT_WITHOUT_WHERE_OR_LIMIT, R.UNCLASSIFIED})


@pytest.mark.parametrize(
    ("sql", "kind", "expected"),
    [
        ("DELETE FROM", K.DELETE, DWW | UNC),
        ("UPDATE", K.UPDATE, {R.UPDATE_WITHOUT_WHERE, R.WRITE} | UNC),
        ("INSERT INTO", K.INSERT, {R.WRITE} | UNC),
        ("DROP", K.DDL, {R.DROP, R.DDL, R.WRITE} | UNC),
        ("TRUNCATE", K.DDL, {R.TRUNCATE, R.DDL, R.WRITE} | UNC),
        ("DELETE FROM t WHERE a = (", K.DELETE, DWW | UNC),
    ],
)
def test_sql_roto_conserva_los_riesgos_de_la_palabra_clave(sql, kind, expected):
    s = one(sql, MY[0])
    assert (s.kind, set(s.risks)) == (kind, expected)


def test_fallo_de_delete_en_postgres_no_se_degrada():
    s = one("DELETE FROM t WHERE CURRENT OF c", PG)
    assert {R.DELETE_WITHOUT_WHERE, R.UNCLASSIFIED, R.WRITE} == set(s.risks)


@pytest.mark.parametrize("engine", MY)
def test_cuerpo_compuesto_sin_end_une_riesgos(engine):
    from sqlparse_helpers import parse

    sql = "DELIMITER $$\nCREATE PROCEDURE p() BEGIN DELETE FROM t; DROP TABLE x$$\nDELIMITER ;"
    (s,) = parse(sql, engine)
    assert {R.DDL, R.DELETE_WITHOUT_WHERE, R.DROP, R.UNCLASSIFIED} <= set(s.risks)


@pytest.mark.parametrize("engine", MY)
def test_procedimiento_con_end_es_ddl(engine):
    from sqlparse_helpers import parse

    sql = (
        "DELIMITER $$\nCREATE PROCEDURE p() BEGIN DELETE FROM t; END$$\nDELIMITER ;\nDELETE FROM u;"
    )
    stmts = parse(sql, engine)
    assert (stmts[0].kind, set(stmts[0].risks)) == (K.DDL, {R.DDL, R.WRITE})
    assert R.DELETE_WITHOUT_WHERE in stmts[1].risks


@pytest.mark.parametrize("engine", MY)
def test_replace_into_y_load_data_son_escrituras(engine):
    assert one("REPLACE INTO t VALUES (1)", engine).kind is K.INSERT
    s = one("LOAD DATA LOCAL INFILE 'x' INTO TABLE db.t FIELDS TERMINATED BY ','", engine)
    assert (s.kind, set(s.risks), s.tables) == (K.INSERT, {R.WRITE}, ("db.t",))

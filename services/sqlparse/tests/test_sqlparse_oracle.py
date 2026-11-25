# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: evasiones halladas con servidores reales (ejecutables, `--`, ANALYZE).
import pytest
from sqlparse_helpers import ALL, MY, PG, K, R, one, parse

DWW = {R.DELETE_WITHOUT_WHERE, R.WRITE}
UWW = {R.UPDATE_WITHOUT_WHERE, R.WRITE}
UNC = {R.UNCLASSIFIED}


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    ("sql", "kind", "expected"),
    [
        ("DELETE FROM t /*M!50000 WHERE id = 1 */", K.DELETE, DWW | UNC),
        ("DELETE FROM t /*!50000 WHERE id = 1 */", K.DELETE, DWW | UNC),
        ("/*M!50000 DELETE FROM t */", K.DELETE, DWW | UNC),
        ("UPDATE t SET v = 1 /*M!50000 WHERE id = 1 */", K.UPDATE, UWW | UNC),
        ("DELETE FROM t WHERE id = 1--/**/1 OR 1=1", K.DELETE, DWW),
        ("DELETE FROM t WHERE id = 1--1 or 1=1", K.DELETE, DWW),
        ("DELETE FROM t WHERE id = 1--/* a;b */1 or 1=1", K.DELETE, DWW),
        ("DELETE FROM t WHERE id = 1-/**/-1 OR 1=1", K.DELETE, DWW),
        ("DELETE FROM t WHERE id = 1/**/--/**/1 OR 1=1", K.DELETE, DWW),
        ("UPDATE t SET v = 1 WHERE id = 1--/**/1 OR 1=1", K.UPDATE, UWW),
        ("DELETE FROM t WHERE id = 1 --/**/ 1 OR 1=1", K.DELETE, DWW),
    ],
)
def test_mysql_la_lectura_estricta_gana(sql, kind, expected, engine):
    s = one(sql, engine)
    assert (s.kind, set(s.risks)) == (kind, expected)
    assert s.text == sql


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("DELETE FROM t WHERE id = 1--/**/1 OR 1=1", {R.WRITE}),
        ("DELETE FROM t WHERE id = 1--1 or 1=1", {R.WRITE}),
        ("DELETE FROM t WHERE id = 1--/* a;b */1 or 1=1", {R.WRITE}),
        ("DELETE FROM t WHERE id = 1-/**/-1 OR 1=1", DWW),
        ("DELETE FROM t /*M!50000 WHERE id = 1 */", DWW),
    ],
)
def test_postgres_no_cambia_el_resultado(sql, expected):
    assert set(one(sql, PG).risks) == expected


def test_comentario_m_bang_en_postgres_es_inerte():
    assert parse("/*M!50000 DELETE FROM t */", PG) == ()


@pytest.mark.parametrize("engine", ALL)
@pytest.mark.parametrize(
    ("sql", "kind", "expected"),
    [
        ("ANALYZE FORMAT=JSON DELETE FROM t", K.DELETE, DWW),
        ("ANALYZE FORMAT=JSON UPDATE t SET v = 999", K.UPDATE, UWW),
        ("ANALYZE FORMAT = JSON DELETE FROM t", K.DELETE, DWW),
        ("ANALYZE FORMAT=TRADITIONAL SELECT * FROM t", K.SELECT, {R.SELECT_WITHOUT_WHERE_OR_LIMIT}),
        ("ANALYZE FORMAT=JSON TABLE t", K.OTHER, UNC),
        ("EXPLAIN EXTENDED DELETE FROM t", K.SELECT, set()),
        ("EXPLAIN PARTITIONS SELECT * FROM t WHERE a = 1", K.SELECT, set()),
        ("EXPLAIN FORMAT=JSON DELETE FROM t", K.SELECT, set()),
        ("EXPLAIN FORMAT=TRADITIONAL ANALYZE DELETE FROM t", K.DELETE, DWW),
        ("EXPLAIN ANALYZE FORMAT=TREE UPDATE t SET a = 1", K.UPDATE, UWW),
        ("CHECK TABLE t", K.OTHER, {R.WRITE}),
        ("ANALYZE (VERBOSE) t", K.OTHER, {R.WRITE}),
        ("ANALYZE TABLE t", K.OTHER, {R.WRITE}),
        ("OPTIMIZE TABLE t", K.OTHER, {R.WRITE}),
        ("REPAIR TABLE t", K.OTHER, {R.WRITE}),
    ],
)
def test_explain_y_analyze_con_opciones(sql, kind, expected, engine):
    s = one(sql, engine)
    assert (s.kind, set(s.risks)) == (kind, expected)


@pytest.mark.parametrize(
    ("sql", "kind", "expected"),
    [
        ("EXPLAIN (ANALYZE, FORMAT JSON, VERBOSE) DELETE FROM t", K.DELETE, DWW),
        ("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) UPDATE t SET a = 1", K.UPDATE, UWW),
        ("EXPLAIN (FORMAT JSON) DELETE FROM t", K.SELECT, set()),
    ],
)
def test_explain_con_opciones_en_postgres(sql, kind, expected):
    s = one(sql, PG)
    assert (s.kind, set(s.risks)) == (kind, expected)


LEXICA_MYSQL = [
    ("DELETE FROM t WHERE id = 1--/* */ 1 OR 1=1", DWW),
    ("DELETE FROM t WHERE id = 1--/*\t*/ 1 OR 1=1", DWW),
    ("DELETE FROM t WHERE id = 1--/*\n*/ 1 OR 1=1", DWW),
    ("DELETE FROM t WHERE id = 1-/* */- 1 OR 1=1", DWW),
    ("DELETE FROM t WHERE id = 1 - /* */ - 1 OR 1=1", DWW),
    ("DELETE FROM t WHERE id = 1---/* */1 OR 1=1", DWW),
    ("UPDATE t SET v = 1 WHERE id = 1--/* */ 1 OR 1=1", UWW),
    (
        "/*!50000 */ dELETE\nFrom/* a;b */t wheRe#x\nid \n\t =/* a;b */1--/* */ 1 OR 1=1;\n",
        DWW,
    ),
    ("DELETE FROM t WHERE id = 1-- 1 OR 1=1", {R.WRITE}),
    ("DELETE FROM t WHERE id = 1--\t1 OR 1=1", {R.WRITE}),
    ("DELETE FROM t WHERE id = 1--\n OR 1=1", DWW),
    ("DELETE FROM t WHERE id = 1--", {R.WRITE}),
    ("DELETE FROM t WHERE id = 1--#x\n1 OR 1=1", DWW),
    ("DELETE FROM t WHERE id = 1 #x\n OR 1=1", DWW),
    ("DELETE FROM t #x OR 1=1\nWHERE id = 1", {R.WRITE}),
    ("DELETE FROM t WHERE a = '--/* */ 1 OR 1=1'", {R.WRITE}),
    ("DELETE FROM t WHERE a = '/*' AND b = '*/' OR 1=1", DWW),
]


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(("sql", "expected"), LEXICA_MYSQL)
def test_mysql_la_lexica_la_decide_el_escaner(sql, expected, engine):
    stmts = parse(sql, engine)
    assert len(stmts) == 1
    assert set(stmts[0].risks) == expected
    assert stmts[0].text == sql.strip(" ;\n")


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("DELETE FROM t WHERE id = 1--/* */ 1 OR 1=1", {R.WRITE}),
        ("DELETE FROM t WHERE id = 1-/* */- 1 OR 1=1", DWW),
        ("DELETE FROM t WHERE id = 1--\n OR 1=1", DWW),
        ("DELETE FROM t WHERE id = 1--", {R.WRITE}),
    ],
)
def test_postgres_doble_guion_siempre_es_comentario(sql, expected):
    assert set(one(sql, PG).risks) == expected


def test_prepare_emite_menos_separados_solo_en_mysql():
    from tdb_sqlparse._lexer import prepare

    assert prepare("a--/* */ 1", False).clean == "a- -  1"
    assert prepare("a-- 1", False).clean == "a"
    assert prepare("a---b", False).clean == "a- - -b"
    assert prepare("a--/* */ 1", True).clean == "a"

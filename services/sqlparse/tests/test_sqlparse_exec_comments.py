# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: comentarios ejecutables de MySQL/MariaDB (/*!NNNNN ... */, /*M!NNNNN ... */).
import pytest
from sqlparse_helpers import MY, MYSQL, PG, K, R, one, parse, risks

DWW = {R.DELETE_WITHOUT_WHERE, R.WRITE}
UNC = {R.UNCLASSIFIED}


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    ("sql", "kind", "expected"),
    [
        ("/*!50000 DELETE FROM t */", K.DELETE, DWW | UNC),
        ("/*! DELETE FROM t */", K.DELETE, DWW | UNC),
        ("/*M!100100 DELETE FROM t */", K.DELETE, DWW | UNC),
        ("/*!99999 DELETE FROM t */", K.DELETE, DWW | UNC),
        ("/*!50000 DELETE FROM t WHERE id = 1 */", K.DELETE, {R.WRITE} | UNC),
        ("/*!50000 DELETE FROM t WHERE 1=1 */", K.DELETE, DWW | UNC),
        (
            "/*!50000 UPDATE t SET a = 1 */",
            K.UPDATE,
            {R.UPDATE_WITHOUT_WHERE, R.WRITE, R.UNCLASSIFIED},
        ),
        ("/*!50000 DROP TABLE t */", K.DDL, {R.DROP, R.DDL, R.WRITE, R.UNCLASSIFIED}),
        ("/*!50000 TRUNCATE TABLE t */", K.DDL, {R.TRUNCATE, R.DDL, R.WRITE, R.UNCLASSIFIED}),
        ("DELETE /*!50000 FROM */ t", K.DELETE, DWW),
        ("DELETE /*! FROM t */", K.DELETE, DWW | UNC),
        ("/*!50000 SELECT 1 */", K.SELECT, set()),
        ("/*!40101 SET @OLD=@@CHARACTER_SET_CLIENT */", K.OTHER, set()),
        ("/*!50000 -- x\n DELETE FROM t */", K.DELETE, DWW | UNC),
    ],
)
def test_el_contenido_ejecutable_se_clasifica(sql, kind, expected, engine):
    s = one(sql, engine)
    assert s.kind is kind
    assert set(s.risks) == expected
    assert s.text == sql


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    "sql",
    [
        "DEL/*!50000 ETE*/ FROM t",
        "/*!50000 */",
        "/*!50000 DELETE FROM t",
        "/*!50000 DELETE FROM t; DROP TABLE x */",
        "/*!50000 /*!50000 DELETE FROM t */ */",
    ],
)
def test_ejecutables_dudosos_son_unclassified(sql, engine):
    assert R.UNCLASSIFIED in risks(sql, engine)


def test_multiples_sentencias_dentro_de_ejecutable_unen_riesgos():
    r = risks("/*!50000 DELETE FROM t; DROP TABLE x */")
    assert {R.DELETE_WITHOUT_WHERE, R.DROP, R.UNCLASSIFIED} <= r


def test_ejecutable_cuenta_como_contenido_y_no_se_omite():
    assert len(parse("/*!50000 */")) == 1
    assert len(parse("/*!50000 SELECT 1 */; SELECT 2")) == 2


def test_ejecutable_en_postgres_es_comentario_normal():
    assert parse("/*!50000 DELETE FROM t */", PG) == ()


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE /* WHERE x */ FROM t",
        "DELETE FROM t /* WHERE x = 1 */",
        "DELETE FROM t -- WHERE x = 1",
        "DELETE FROM t # WHERE x = 1",
        "/*+ HINT */ DELETE FROM t",
        "DELETE /*+ HINT */ FROM t",
    ],
)
def test_comentarios_normales_no_ocultan_ni_aportan(sql):
    assert set(risks(sql)) == DWW


def test_hint_no_es_ejecutable():
    assert set(risks("SELECT /*+ NO_INDEX(t) */ * FROM t WHERE a = 1")) == set()


def test_comentario_where_no_cuenta_como_where():
    assert R.DELETE_WITHOUT_WHERE in risks("DELETE FROM t -- WHERE id = 1")
    assert R.DELETE_WITHOUT_WHERE not in risks("DELETE FROM t WHERE /* x */ id = 1")


def test_doble_guion_sin_espacio_no_es_comentario_en_mysql():
    texts = [s.text for s in parse("SELECT 1 --x; DROP TABLE t", MYSQL)]
    assert texts == ["SELECT 1 --x", "DROP TABLE t"]

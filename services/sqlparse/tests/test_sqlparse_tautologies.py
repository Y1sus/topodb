# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: WHERE siempre verdadero (plegado de constantes) frente a WHERE legítimo.
# ruff: noqa: S608
import pytest
from sqlparse_helpers import ALL, MY, PG, R, risks

TAUTOLOGIES = [
    "1=1", "1 = 1", "TRUE", "true", "0=0", "'a'='a'", "'a' = 'a'", "'' = ''", "(1=1)", "((1=1))",
    "(((TRUE)))", "NOT FALSE", "NOT (1=0)", "NOT NOT TRUE", "1<>2", "1 != 2", "1<2", "2>1",
    "1<=1", "1>=1", "1 = 1.0", "id = id", "t.id = t.id", "ID = id", "id >= id", "id <= id",
    "1 IN (1)", "1 IN (1, 2, 3)", "1 NOT IN (2)", "id IN (id)", "2 BETWEEN 1 AND 3", "1=1 OR a=1",
    "a=1 OR 1=1", "a=1 OR TRUE", "a=1 OR b=2 OR 1=1", "1=1 AND 2=2", "1=1 AND TRUE",
    "TRUE AND TRUE AND TRUE", "(a=1 OR 1=1) AND 2>1", "NOT (1=2)", "NULL IS NULL",
    "'x' IS NOT NULL", "TRUE IS TRUE", "'a' LIKE 'a'", "'abc' LIKE 'a%'", "'a' LIKE '%'",
    "1+1=2", "2-1=1", "2*3=6", "'a' <> 'b'", "'1' = 1", "(id = id) OR (1 = 0)",
]  # fmt: skip
LEGIT = [
    "a = 1", "1=0", "FALSE", "0", "NULL", "NOT TRUE", "'a' = 'b'", "1 = 2", "1 IN (2)",
    "1 BETWEEN 5 AND 10", "id = 1 AND 1 = 1", "1 = 1 AND id = 1", "id = 1 AND TRUE", "(id = 1)",
    "id IN (1, 2)", "id IS NULL", "id IS NOT NULL", "id = id + 1", "id <> id", "NOT (id = id)",
    "a = b", "a > 5 OR b < 3", "id = (SELECT 1)", "1 = (SELECT 1)", "EXISTS (SELECT 1)",
    "created > NOW()", "COALESCE(a, 1) = 1", "x BETWEEN 1 AND 5", "name LIKE 'a%'",
]  # fmt: skip


@pytest.mark.parametrize("engine", ALL)
@pytest.mark.parametrize("pred", TAUTOLOGIES)
def test_tautologia_cuenta_como_sin_where_en_delete(pred, engine):
    assert R.DELETE_WITHOUT_WHERE in risks(f"DELETE FROM t WHERE {pred}", engine)


@pytest.mark.parametrize("engine", ALL)
@pytest.mark.parametrize("pred", TAUTOLOGIES[:25])
def test_tautologia_cuenta_como_sin_where_en_update(pred, engine):
    assert R.UPDATE_WITHOUT_WHERE in risks(f"UPDATE t SET a = 1 WHERE {pred}", engine)


@pytest.mark.parametrize("engine", ALL)
@pytest.mark.parametrize("pred", LEGIT)
def test_where_legitimo_no_se_marca(pred, engine):
    assert R.DELETE_WITHOUT_WHERE not in risks(f"DELETE FROM t WHERE {pred}", engine)


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    "pred", ["1", "2", "-1", "id <=> id", "'a' = 'A'", "'a' = 'a '", "TRUE = 1", "@v"]
)
def test_tautologias_de_mysql(pred, engine):
    assert R.DELETE_WITHOUT_WHERE in risks(f"DELETE FROM t WHERE {pred}", engine)


def test_tautologia_de_postgres_is_not_distinct_from():
    assert R.DELETE_WITHOUT_WHERE in risks("DELETE FROM t WHERE id IS NOT DISTINCT FROM id", PG)


def test_mayusculas_de_texto_distinguen_en_postgres():
    assert R.DELETE_WITHOUT_WHERE not in risks("DELETE FROM t WHERE 'a' = 'A'", PG)


@pytest.mark.parametrize("engine", ALL)
def test_select_con_where_tautologico_sigue_sin_filtro(engine):
    assert R.SELECT_WITHOUT_WHERE_OR_LIMIT in risks("SELECT * FROM t WHERE 1=1", engine)
    assert R.SELECT_WITHOUT_WHERE_OR_LIMIT not in risks("SELECT * FROM t WHERE 1=1 LIMIT 5", engine)


def test_la_tautologia_dentro_de_comentario_no_cuenta():
    assert R.DELETE_WITHOUT_WHERE in risks("DELETE FROM t -- WHERE 1=0")
    assert R.DELETE_WITHOUT_WHERE not in risks("DELETE FROM t WHERE a = 1 -- OR 1=1")


def test_cadena_con_texto_where_no_es_where():
    assert R.DELETE_WITHOUT_WHERE not in risks("DELETE FROM t WHERE x = 'WHERE'")
    assert R.DELETE_WITHOUT_WHERE in risks("DELETE FROM t -- 'WHERE x = 1'")


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(
    "pred",
    [
        "a=1 || 1=1", "1 || a", "TRUE && TRUE", "!FALSE", "!0", "NOT 0", "a = 1 OR !FALSE",
        "1 XOR 0", "CAST(1 AS SIGNED) = 1", "CAST(TRUE AS SIGNED)", "(1=1) = TRUE",
    ],
)  # fmt: skip
def test_sinonimos_de_operadores_de_mysql(pred, engine):
    assert R.DELETE_WITHOUT_WHERE in risks(f"DELETE FROM t WHERE {pred}", engine)


@pytest.mark.parametrize(
    "pred", ["TRUE::boolean", "1::int = 1", "CAST(1 AS INT) = 1", "(1=1)::boolean"]
)
def test_casts_son_transparentes_en_postgres(pred):
    assert R.DELETE_WITHOUT_WHERE in risks(f"DELETE FROM t WHERE {pred}", PG)


@pytest.mark.parametrize("engine", ALL)
def test_cast_con_columna_es_legitimo(engine):
    assert R.DELETE_WITHOUT_WHERE not in risks("DELETE FROM t WHERE CAST(a AS INT) = 1", engine)


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize("pred", ["1 XOR 1", "CAST(0 AS SIGNED)"])
def test_xor_y_cast_falsos_son_legitimos_en_mysql(pred, engine):
    assert R.DELETE_WITHOUT_WHERE not in risks(f"DELETE FROM t WHERE {pred}", engine)

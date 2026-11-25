# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: cada normalización y los casos en que NO debe aplicar.
import pytest
from schemadiff_support import col, fk, snap, table
from tdb_contracts import Engine
from tdb_schemadiff import diff_snapshots
from tdb_schemadiff.normalize import (
    normalize_action,
    normalize_default,
    normalize_extra,
    normalize_type,
)

M, MA, P = Engine.MYSQL, Engine.MARIADB, Engine.POSTGRESQL


def n_diff(a, b, engine=M, **kw):
    return diff_snapshots(
        snap(table("t", [a]), engine=engine), snap(table("t", [b]), engine=engine), **kw
    ).changes


@pytest.mark.parametrize("engine", [M, MA])
@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("int(11)", "int"),
        ("INT(10)", "int"),
        ("integer", "int"),
        ("INTEGER(11)", "int"),
        ("bigint(20)", "BIGINT"),
        ("smallint(6)", "smallint"),
        ("mediumint(9)", "mediumint"),
        ("tinyint(4)", "tinyint"),
        ("int(11) unsigned", "INT UNSIGNED"),
        ("  varchar( 255 )  ", "VARCHAR(255)"),
        ("decimal(10, 2)", "DECIMAL(10,2)"),
        ("enum('a', 'b')", "ENUM('a','b')"),
        ("double  precision", "DOUBLE PRECISION"),
    ],
)
def test_tipos_mysql_se_igualan(engine, a, b):
    assert n_diff(col("x", a), col("x", b), engine) == ()


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("tinyint(1)", "tinyint"),
        ("int", "bigint"),
        ("int", "int unsigned"),
        ("varchar(255)", "varchar(100)"),
        ("enum('a','b')", "enum('A','b')"),
        ("decimal(10,2)", "decimal(10,3)"),
        ("bool", "boolean"),
        ("int2", "smallint"),
    ],
)
def test_tipos_mysql_que_no_se_igualan(a, b):
    assert len(n_diff(col("x", a), col("x", b))) == 1


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("integer", "int"),
        ("int4", "INTEGER"),
        ("int", "int4"),
        ("bool", "boolean"),
        ("BOOL", "boolean"),
        ("int8", "bigint"),
        ("int2", "smallint"),
        ("integer[]", "int4[]"),
        ("varchar( 20 )", "VARCHAR(20)"),
    ],
)
def test_tipos_postgres_se_igualan(a, b):
    assert n_diff(col("x", a), col("x", b), P) == ()


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("int(11)", "int"),
        ("int", "bigint"),
        ("integer", "bigint"),
        ("int4", "int8"),
        ("int[]", "int"),
    ],
)
def test_tipos_postgres_que_no_se_igualan(a, b):
    assert len(n_diff(col("x", a), col("x", b), P)) == 1


def test_ancho_mysql_no_aplica_en_postgres():
    assert normalize_type(P, "int(11)") == "int(11)"
    assert normalize_type(M, "int(11)") == "int"


def test_alias_postgres_no_aplican_en_mysql():
    assert normalize_type(M, "int4") == "int4"
    assert normalize_type(M, "bool") == "bool"
    assert normalize_type(P, "bool") == "boolean"


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("'abc'", '"abc"'),
        ("  'abc'  ", "'abc'"),
        ("NULL", "null"),
        ("CURRENT_TIMESTAMP", "current_timestamp()"),
        ("Current_Timestamp", "CURRENT_TIMESTAMP"),
        ("CURRENT_TIMESTAMP(6)", "current_timestamp( 6 )"),
        ("TRUE", "true"),
        ("'0'", '"0"'),
    ],
)
def test_defaults_que_se_igualan(a, b):
    assert n_diff(col("x", default=a), col("x", default=b)) == ()


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("'0'", "0"),
        ("0", "'0'"),
        ("'abc'", "abc"),
        ("'abc'", "'ABC'"),
        ("'NULL'", "NULL"),
        ("0", "0.0"),
        ("CURRENT_TIMESTAMP", "CURRENT_TIMESTAMP(6)"),
        (None, "NULL"),
        (None, "''"),
        (None, "0"),
    ],
)
def test_defaults_que_no_se_igualan(a, b):
    assert len(n_diff(col("x", default=a), col("x", default=b))) == 1


def test_default_none_vs_none_igual():
    assert n_diff(col("x"), col("x")) == ()


def test_default_cero_como_texto_se_reporta_con_texto_claro():
    c = n_diff(col("x", default="0"), col("x", default="'0'"))[0]
    assert (c.left, c.right) == ("DEFAULT 0", "DEFAULT '0'")


def test_extra_mayusculas_y_espacios():
    assert n_diff(col("x", extra="AUTO_INCREMENT"), col("x", extra=" auto_increment ")) == ()
    a = col("x", extra="on update  CURRENT_TIMESTAMP")
    assert n_diff(a, col("x", extra="ON UPDATE current_timestamp")) == ()
    assert len(n_diff(col("x", extra="auto_increment"), col("x"))) == 1
    assert n_diff(col("x", extra="auto_increment"), col("x"), ignore_extra=True) == ()


def test_nulabilidad_nunca_se_normaliza():
    assert len(n_diff(col("x", nullable=True), col("x", nullable=False))) == 1


@pytest.mark.parametrize("engine", [M, MA])
def test_accion_fk_mysql_restrict_igual_no_action_igual_none(engine):
    f = [
        fk("f", ["x"], "p", ["id"], a, b)
        for a, b in (("RESTRICT", None), ("NO ACTION", "restrict"))
    ]
    a = snap(table("t", [col("x")], fks=[f[0]]), engine=engine)
    b = snap(table("t", [col("x")], fks=[f[1]]), engine=engine)
    assert diff_snapshots(a, b).changes == ()


def test_accion_fk_postgres_restrict_distinto_de_no_action():
    a = snap(table("t", [col("x")], fks=[fk("f", ["x"], "p", ["id"], "RESTRICT")]), engine=P)
    b = snap(table("t", [col("x")], fks=[fk("f", ["x"], "p", ["id"], "NO ACTION")]), engine=P)
    c = diff_snapshots(a, b).changes
    assert len(c) == 1 and c[0].left.endswith("ON DELETE RESTRICT ON UPDATE NO ACTION")


def test_accion_fk_none_igual_no_action_en_postgres():
    a = snap(table("t", [col("x")], fks=[fk("f", ["x"], "p", ["id"], None)]), engine=P)
    b = snap(table("t", [col("x")], fks=[fk("f", ["x"], "p", ["id"], "no  action")]), engine=P)
    assert diff_snapshots(a, b).changes == ()


def test_accion_fk_cascade_vs_set_null_siempre_difiere():
    for engine in (M, P):
        assert normalize_action(engine, "cascade") != normalize_action(engine, "SET NULL")


@pytest.mark.parametrize("engine", list(Engine))
@pytest.mark.parametrize(
    "raw",
    [
        "int(11)",
        "INTEGER",
        " Varchar( 20 ) ",
        "enum('A', 'b')",
        "int4[]",
        "bool",
        "tinyint(1) unsigned",
    ],
)
def test_normalizar_tipo_es_idempotente(engine, raw):
    once = normalize_type(engine, raw)
    assert normalize_type(engine, once) == once


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "0",
        "'0'",
        '"x"',
        "'it''s'",
        "NULL",
        "now()",
        "CURRENT_TIMESTAMP(3)",
        " a  b ",
        '"it\'s"',
    ],
)
def test_normalizar_default_es_idempotente(raw):
    once = normalize_default(raw)
    assert normalize_default(once) == once


def test_normalizar_extra_es_idempotente():
    once = normalize_extra("  ON  UPDATE CURRENT_TIMESTAMP ")
    assert once == "on update current_timestamp" and normalize_extra(once) == once

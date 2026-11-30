# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de filter_condition: literales hostiles, filtro previo, tipos rechazados y MongoDB.
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from table_fakes import RigT
from tdb_contracts import ArrayText, Engine, JsonText, StatementKind
from tdb_driver import parse_mongo_plan
from tdb_mongoparse import parse_script as parse_mongo
from tdb_session import FilterRejected, SessionClosed
from tdb_session._filter import filter_condition
from tdb_session._table import select_table_sql
from tdb_sqlparse import parse_script as parse_sql

SQL_ENGINES = (Engine.MYSQL, Engine.MARIADB, Engine.POSTGRESQL)
HOSTILE = (
    "",
    "'",
    "''",
    "\\",
    "\\'",
    "a\\' OR 1=1 -- ",
    "'; DROP TABLE t; --",
    "x' /* y */ # z",
    "/*! 1 */",
    "$$; $a$",
    "línea\nDROP TABLE t;\r\n-- ",
    '"` ) OR (1=1',
    "%s %(a)s ? :a",
    "ñ 漢 🎉 \u200b \u2028 \x01 \x7f \x9f",
)
HOSTILE_COLUMNS = ("c", "a`b", 'a"b', "a'b", "a\\b", "a;--b", "a) OR (1=1", "/*!x*/", "%s", "ñ $x")


def one_read(engine, where):
    text = select_table_sql(engine, "t", where=where)
    statements = parse_sql(text, engine)
    assert len(statements) == 1, text
    assert (statements[0].text, statements[0].kind) == (text, StatementKind.SELECT)
    assert statements[0].risks == (), (text, statements[0].risks)


def mongo_filter(where):
    text = select_table_sql(Engine.MONGODB, "t", where=where)
    (statement,) = parse_mongo(text)
    assert (statement.text, statement.kind, statement.risks) == (text, StatementKind.SELECT, ())
    plan = parse_mongo_plan(text)
    assert (plan.op, plan.write) == ("find", False)
    return plan.args["filter"]


@pytest.mark.parametrize("engine", SQL_ENGINES)
def test_valores_y_columnas_hostiles_siguen_siendo_una_sola_lectura(engine):
    values = [v for v in HOSTILE if "\x00" not in v]
    if engine is not Engine.POSTGRESQL:
        values.append("nul\x00' OR 1=1")
    for column in HOSTILE_COLUMNS:
        where = filter_condition(engine, column, [*values, None], base="x = 'a' OR y = 2")
        one_read(engine, where)
        assert "\x00" not in where and "\n" not in where
    for value in values:
        where = filter_condition(engine, "c", [value])
        one_read(engine, where)
        assert where.isprintable()
        literal = where.removeprefix(('"c"' if engine is Engine.POSTGRESQL else "`c`") + " = ")
        # Sin barra invertida cruda: o no hay ninguna, o va en una forma independiente del modo.
        if "\\" in literal:
            assert engine is Engine.POSTGRESQL and literal.startswith("E'")


@pytest.mark.parametrize(
    ("engine", "expected"),
    [
        (Engine.MYSQL, "`c` = _utf8mb4 X'615c62'"),
        (Engine.MARIADB, "`c` = _utf8mb4 X'615c62'"),
        (Engine.POSTGRESQL, "\"c\" = E'a\\\\b'"),
    ],
)
def test_texto_con_barra_invertida_exacto(engine, expected):
    assert filter_condition(engine, "c", ["a\\b"]) == expected


def test_null_repetidos_base_y_tipos_exactos():
    got = filter_condition(Engine.MYSQL, "c", [1, None, 1, 2], base=" a = 1 OR b = 2 ")
    assert got == "(a = 1 OR b = 2) AND (`c` IN (1, 2) OR `c` IS NULL)"
    assert filter_condition(Engine.POSTGRESQL, "c", [None, None]) == '"c" IS NULL'
    values = [
        date(2024, 1, 2),
        datetime(2024, 1, 2, 3, 4, 5, 6),
        timedelta(hours=26),
        Decimal("1E+3"),
        1.5,
        True,
        b"\x00\xff",
        uuid.UUID(int=1),
    ]
    u = "00000000-0000-0000-0000-000000000001"
    assert filter_condition(Engine.MYSQL, "c", values) == (
        "`c` IN ('2024-01-02', '2024-01-02 03:04:05.000006', '26:00:00', 1000, 1.5, TRUE, "
        f"X'00ff', '{u}')"
    )
    assert filter_condition(Engine.POSTGRESQL, "c", values) == (
        "\"c\" IN ('2024-01-02', '2024-01-02 03:04:05.000006', '26:00:00', '1000', '1.5', TRUE, "
        f"E'\\\\x00ff'::bytea, '{u}')"
    )
    for engine in SQL_ENGINES:
        one_read(engine, filter_condition(engine, "c", values))


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.parametrize(
    "base",
    [
        "a = 1 -- fin",
        "a = 1 /* fin",
        "a = 1) OR (1=1",
        "(a = 1",
        "a = 'x",
        "a = 1; DROP TABLE t",
        "a = 'x\\') OR 1=1 OR ('",
        "a = 'x\\''",
        "a = 1 /*! ) OR 1 */",
        "a = 1\x00",
    ],
)
def test_base_que_podria_escapar_se_rechaza(engine, base):
    with pytest.raises(FilterRejected):
        filter_condition(engine, "c", [1], base=base)


def test_base_peligrosa_por_motor_y_base_valida():
    for engine, base in [
        (Engine.MYSQL, "a = 1 # fin"),
        (Engine.MYSQL, 'a = "x\\") OR 1 OR ("'),
        (Engine.POSTGRESQL, "a = $q$ ) $q$"),
        (Engine.POSTGRESQL, "a = E'x'\n'\\') OR true OR ('"),
        (Engine.POSTGRESQL, "a = ARRAY[1)"),
    ]:
        with pytest.raises(FilterRejected):
            filter_condition(engine, "c", [1], base=base)
    for engine in SQL_ENGINES:
        base = "a LIKE 'x)-- /* ; %' AND (b = 'it''s' OR c IN (1, 2))\nAND d = 'a\\_b'"
        where = filter_condition(engine, "c", [1], base=base)
        assert where.startswith(f"({base}) AND ")
        again = filter_condition(engine, "c", ["x\\y"], base=where)
        assert again.startswith(f"({where}) AND ")


@pytest.mark.parametrize(
    ("engine", "value"),
    [
        (Engine.MYSQL, float("nan")),
        (Engine.POSTGRESQL, float("inf")),
        (Engine.POSTGRESQL, Decimal("NaN")),
        (Engine.MYSQL, Decimal("1E+999999")),
        (Engine.POSTGRESQL, "secreto\x00"),
        (Engine.MYSQL, "secreto\ud800"),
        (Engine.MYSQL, "0xdeadbeef"),
        (Engine.MYSQL, '{"secreto": 1}'),
        (Engine.POSTGRESQL, {"secreto": 1}),
        (Engine.POSTGRESQL, ["secreto"]),
        (Engine.MARIADB, object()),
        (Engine.MYSQL, datetime.fromisoformat("2024-01-01T00:00:00+00:00")),
        (Engine.MONGODB, '{"secreto": 1}'),
        (Engine.MONGODB, "0x00"),
        (Engine.MONGODB, 1 << 64),
        (Engine.MONGODB, date(2024, 1, 1)),
        (Engine.MONGODB, float("nan")),
        (Engine.MONGODB, "Timestamp(1, 2)"),
    ],
)
def test_valor_no_comparable_se_rechaza_sin_citarlo(engine, value):
    with pytest.raises(FilterRejected) as info:
        filter_condition(engine, "col", [1, value])
    message = str(info.value)
    assert "col" in message and type(value).__name__ in message
    assert "secreto" not in message and "deadbeef" not in message


@pytest.mark.parametrize("engine", [*SQL_ENGINES, Engine.MONGODB])
def test_lista_vacia_tope_y_columna_invalida(engine):
    for column, values in [
        ("c", []),
        ("c", "abc"),
        ("c", range(1001)),
        ("", [1]),
        ("a\nb", [1]),
        ("a\x00b", [1]),
    ]:
        with pytest.raises(FilterRejected):
            filter_condition(engine, column, values)
    assert filter_condition(engine, "c", [*range(1000), *range(1000)])
    with pytest.raises(FilterRejected):
        filter_condition(engine, "c", ["x" * 140_000, "y" * 140_000])


def test_mongo_hostiles_object_id_tipos_gemelos_y_base():
    for value in (*HOSTILE, "nul\x00", '"}]}); db.t.drop(); ({"'):
        flt = mongo_filter(filter_condition(Engine.MONGODB, 'a"\\;)', [value]))
        assert flt == {'a"\\;)': {"$in": [value]}}
    oid = "0123456789abcdef01234567"
    base = '{"n": {"$gt": 1}, "s": "}]) // x"}'
    where = filter_condition(Engine.MONGODB, "_id", [oid, None], base=base)
    both = mongo_filter(where)["$and"]
    assert both[0] == {"n": {"$gt": 1}, "s": "}]) // x"}
    got = both[1]["_id"]["$in"]
    assert [type(v).__name__ for v in got] == ["ObjectId", "str", "NoneType"]
    assert (str(got[0]), got[1]) == (oid, oid)
    shown = ["2024-01-02T03:04:05.123000+00:00", str(uuid.UUID(int=1)), "1.50", "007"]
    got = mongo_filter(filter_condition(Engine.MONGODB, "c", shown))["c"]["$in"]
    assert [type(v).__name__ for v in got] == [
        "datetime", "str", "UUID", "str", "Decimal128", "str", "str",
    ]  # fmt: skip


@pytest.mark.parametrize(
    "base",
    [
        "{a: 1}, {b: 1}",
        "{a: 1}) .drop(",
        "{a: 1} // x",
        "{a: 1} /* x",
        "{a: 1}]}",
        "{a: 1",
        '{$where: "1"}',
        "a = 1",
        "{a: 1 // x\r}",
    ],
)
def test_mongo_base_insegura_se_rechaza(base):
    with pytest.raises(FilterRejected):
        filter_condition(Engine.MONGODB, "c", [1], base=base)
    with pytest.raises(FilterRejected):
        filter_condition(Engine.MONGODB, "$where", [1])
    with pytest.raises(FilterRejected):
        filter_condition(Engine.MONGODB, "a.b", [1])


def test_la_sesion_es_pura_y_falla_cerrada():
    rig = RigT()
    s = rig.open()
    where = s.filter_condition("c", [1], base="a = 1")
    assert where in s.select_table_sql("t", where=where)
    assert rig.driver.executed == []
    s._mark_lost("x")
    assert s.filter_condition("c", [1]) == "`c` = 1"
    s.close()
    with pytest.raises(SessionClosed):
        s.filter_condition("c", [1])


@pytest.mark.parametrize(
    ("engine", "kind", "value", "expected"),
    [
        (Engine.MYSQL, "FLOAT", 1.1, "CONCAT(`c`) + 0e0 = 1.1"),
        (Engine.MARIADB, "DOUBLE", 1.1, "`c` = 1.1"),
        (Engine.MYSQL, "JSON", '{"a": 1}', "CAST(`c` AS CHAR) = '{\"a\": 1}'"),
        (Engine.MARIADB, "BIT", "0x0a", "`c` = 10"),
        (Engine.POSTGRESQL, "jsonb", "txt", '"c"::jsonb = \'"txt"\''),
        (Engine.POSTGRESQL, "json", {"a": [1]}, '"c"::jsonb = \'{"a": [1]}\''),
        (Engine.POSTGRESQL, "bytea", "0x00ff", "\"c\" = E'\\\\x00ff'::bytea"),
    ],
)
def test_el_tipo_de_la_columna_decide_como_se_compara(engine, kind, value, expected):
    assert filter_condition(engine, "c", [value], column_type=kind) == expected


def test_un_intervalo_se_rechaza_y_un_null_sigue_valiendo():
    with pytest.raises(FilterRejected, match="intervalo"):
        filter_condition(Engine.POSTGRESQL, "c", ["26:00:00"], column_type="interval")
    assert filter_condition(Engine.POSTGRESQL, "c", [None], column_type="jsonb") == '"c" IS NULL'


def test_el_texto_json_del_servidor_se_filtra_tal_cual_y_un_arreglo_se_rechaza():
    value = JsonText('{"n": 12345678901234567890.123}')
    where = filter_condition(Engine.POSTGRESQL, "c", [value], column_type="jsonb")
    assert where == f"\"c\"::jsonb = '{value}'"
    with pytest.raises(FilterRejected, match="arreglo"):
        filter_condition(Engine.POSTGRESQL, "c", [ArrayText("{a,b}")], column_type="text[]")

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de table_info, table_ddl, list_views, select/count/truncate/drop de la sesión.
import threading

import pytest
from table_fakes import DETAIL, RigT
from tdb_contracts import Engine
from tdb_driver import ConnectionLost, QueryError
from tdb_session import Scope, SessionBusy, SessionClosed, SessionError, SessionState
from tdb_session._table import select_table_sql


def test_table_info_y_ddl_delegan_en_el_driver():
    rig = RigT()
    s = rig.open()
    assert s.table_info("orders") is DETAIL
    assert s.table_info("orders", "otra") is DETAIL
    assert s.table_ddl("orders", "otra") == "CREATE TABLE orders"
    assert rig.driver.info_calls == [("orders", None), ("orders", "otra")]
    assert rig.driver.ddl_calls == [("orders", "otra")]


def test_no_registra_historial_ni_invalida_el_plan():
    rig = RigT()
    s = rig.open()
    plan = s.plan("SELECT 1", Scope.ALL)
    s.table_info("t")
    s.table_ddl("t")
    s.select_table_sql("t")
    s.count_rows_sql("t")
    assert rig.driver.executed == []
    assert s.run(plan).wait(1.5) is not None


@pytest.mark.parametrize("call", ["table_info", "table_ddl"])
def test_con_ejecucion_en_curso_lanza_session_busy(call):
    rig = RigT(driver_kwargs={"block_on": ["SELECT 1"]})
    s = rig.open()
    handle = s.run(s.plan("SELECT 1", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    with pytest.raises(SessionBusy):
        getattr(s, call)("t")
    handle.cancel()
    assert handle.wait(1.5) is not None
    assert getattr(s, call)("t")


def test_durante_otra_operacion_lanza_session_busy():
    rig = RigT()
    s = rig.open()
    gate, inside = threading.Event(), threading.Event()
    orig = rig.driver.list_tables

    def slow(database=None):
        inside.set()
        gate.wait(1.5)
        return orig(database)

    rig.driver.list_tables = slow
    t = threading.Thread(target=s.list_tables)
    t.start()
    assert inside.wait(1.5)
    with pytest.raises(SessionBusy):
        s.table_info("t")
    gate.set()
    t.join(2)


def test_lost_y_closed():
    rig = RigT()
    s = rig.open()
    s._mark_lost("x")
    with pytest.raises(SessionError, match="reconnect"):
        s.table_info("t")
    with pytest.raises(SessionError, match="reconnect"):
        s.table_ddl("t")
    assert "SELECT" in s.select_table_sql("t")
    s.close()
    for call in (
        s.table_info, s.table_ddl, s.select_table_sql, s.count_rows_sql, s.truncate_table_sql,
        s.drop_table_sql, s.drop_view_sql,
    ):  # fmt: skip
        with pytest.raises(SessionClosed):
            call("t")
    with pytest.raises(SessionClosed):
        s.list_views()


def test_connection_lost_marca_lost_y_error_del_servidor_no():
    rig = RigT()
    s = rig.open()
    rig.driver.table_error = QueryError("no existe")
    with pytest.raises(QueryError):
        s.table_info("x")
    assert s.state is SessionState.READY
    rig.driver.table_error = ConnectionLost("se cayó")
    with pytest.raises(ConnectionLost):
        s.table_ddl("x")
    assert s.state is SessionState.LOST


def test_sql_puro_no_toca_el_driver_ni_se_bloquea_con_ejecucion_en_curso():
    rig = RigT(driver_kwargs={"block_on": ["SELECT 1"]})
    s = rig.open()
    handle = s.run(s.plan("SELECT 1", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    assert s.count_rows_sql("t") == "SELECT COUNT(*) FROM `t`"
    handle.cancel()
    handle.wait(1.5)


@pytest.mark.parametrize(
    ("engine", "expected"),
    [
        ("mysql", "SELECT *\nFROM `d`.`t``x`\nWHERE a = 1\nORDER BY b\nLIMIT 10 OFFSET 20"),
        ("mariadb", "SELECT *\nFROM `d`.`t``x`\nWHERE a = 1\nORDER BY b\nLIMIT 10 OFFSET 20"),
        ("postgresql", 'SELECT *\nFROM "d"."t`x"\nWHERE a = 1\nORDER BY b\nLIMIT 10 OFFSET 20'),
    ],
)
def test_select_table_sql_cita_por_motor(engine, expected):
    s = RigT(engine).open()
    got = s.select_table_sql("t`x", "d", where="a = 1", order_by="b", limit=10, offset=20)
    assert got == expected


def test_select_table_sql_mysql_exacto():
    s = RigT("mysql").open()
    assert s.select_table_sql("t`x", "d") == "SELECT *\nFROM `d`.`t``x`\nLIMIT 200"
    assert s.select_table_sql("t") == "SELECT *\nFROM `t`\nLIMIT 200"
    assert s.select_table_sql("t", offset=0, limit=1) == "SELECT *\nFROM `t`\nLIMIT 1"


def test_select_table_sql_pg_y_mongo_exactos():
    pg = RigT("postgresql").open()
    assert pg.select_table_sql('a"b', "s") == 'SELECT *\nFROM "s"."a""b"\nLIMIT 200'
    assert pg.count_rows_sql("t", "s") == 'SELECT COUNT(*) FROM "s"."t"'
    mg = RigT("mongodb").open()
    assert mg.select_table_sql("c") == 'db.getCollection("c").find({}).skip(0).limit(200)'
    got = mg.select_table_sql('a"b\\', "d", where="{x: 1}", order_by="{x: -1}", limit=5, offset=3)
    want = 'db.getSiblingDB("d").getCollection("a\\"b\\\\")'
    assert got == want + ".find({x: 1}).sort({x: -1}).skip(3).limit(5)"
    assert mg.count_rows_sql("c") == 'db.getCollection("c").countDocuments({})'


@pytest.mark.parametrize("engine", ["mysql", "postgresql", "mongodb"])
def test_nombres_invalidos(engine):
    s = RigT(engine).open()
    for bad in ("", "a\x00", "x" * 129, "\udc80", None, 3):
        with pytest.raises(ValueError):
            s.select_table_sql(bad)
        with pytest.raises(ValueError):
            s.count_rows_sql(bad)
        if bad is not None:
            with pytest.raises(ValueError):
                s.select_table_sql("t", bad)
    assert s.select_table_sql("x" * 128)


@pytest.mark.parametrize("engine", ["mysql", "postgresql", "mongodb"])
def test_limit_y_offset_acotados(engine):
    s = RigT(engine).open()
    for kw in (
        {"limit": 0}, {"limit": -1}, {"limit": 100_001}, {"limit": True}, {"limit": 1.5},
        {"limit": "5"}, {"offset": -1}, {"offset": 10**10}, {"offset": False}, {"offset": 2.0},
    ):  # fmt: skip
        with pytest.raises(ValueError):
            s.select_table_sql("t", **kw)
    assert s.select_table_sql("t", limit=100_000, offset=1_000_000_000)


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
@pytest.mark.parametrize(
    "bad",
    [
        "1=1; drop table x", "a=1;", ";", "a='x'; select 2", "a=1 /* sin cerrar",
        "a='sin cerrar", 'a="sin cerrar', "a=1 /* x */ ; delete from t", "1=1 -- x\n; drop table t",
    ],
)  # fmt: skip
def test_where_con_segunda_sentencia_o_sin_cerrar_se_rechaza(engine, bad):
    s = RigT(engine).open()
    with pytest.raises(ValueError, match="where"):
        s.select_table_sql("t", where=bad)
    with pytest.raises(ValueError, match="order_by"):
        s.select_table_sql("t", order_by=bad)


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
@pytest.mark.parametrize(
    "ok",
    ["a = ';'", "a = 'x;y' AND b = \"z;\"", "a=1 -- comentario; con punto y coma", "a=1 /* ; */",
     "t.a IN (1, 2)", "a = 'it''s'", "x ~ ';'"],
)  # fmt: skip
def test_where_valido_con_punto_y_coma_dentro_de_cadenas(engine, ok):
    s = RigT(engine).open()
    got = s.select_table_sql("t", where=ok, order_by="a")
    assert got.endswith("LIMIT 200") and f"WHERE {ok}\n" in got


def test_pg_dollar_quote_sin_cerrar_se_rechaza():
    s = RigT("postgresql").open()
    with pytest.raises(ValueError, match="where"):
        s.select_table_sql("t", where="a = $$ abierto")
    assert "$$;$$" in s.select_table_sql("t", where="a = $$;$$")


def test_limite_sobrevive_a_un_comentario_final_en_where():
    s = RigT("mysql").open()
    got = s.select_table_sql("t", where="a=1 -- hola", limit=7)
    assert got == "SELECT *\nFROM `t`\nWHERE a=1 -- hola\nLIMIT 7"


@pytest.mark.parametrize(
    "bad",
    [
        "{}); db.x.drop(",
        "{}).hint({a:1}",
        "{}); db.dropDatabase(); (",
        "{a: 1",
        "x",
    ],
)
def test_mongo_where_que_rompe_la_lectura_se_rechaza(bad):
    s = RigT("mongodb").open()
    with pytest.raises(ValueError):
        s.select_table_sql("t", where=bad)
    with pytest.raises(ValueError):
        s.select_table_sql("t", order_by=bad)


def test_mongo_nombres_que_el_interprete_rechaza_son_value_error():
    s = RigT("mongodb").open()
    for kw in (
        {"table": "$x"},
        {"table": "t", "database": "a.b"},
        {"table": "t", "database": "a b"},
    ):
        with pytest.raises(ValueError):
            s.select_table_sql(**kw)


def test_funcion_pura_acepta_enum_y_rechaza_mongo_sin_motor_valido():
    assert select_table_sql(Engine.MYSQL, "t").startswith("SELECT")
    with pytest.raises(ValueError):
        select_table_sql("otro", "t")


def test_mysql_barra_invertida_en_cadena_se_rechaza_pero_doble_barra_y_comilla_doble_pasan():
    s = RigT("mysql").open()
    with pytest.raises(ValueError, match="una sola sentencia"):
        s.select_table_sql("t", where="n = 'O\\'Brien'")
    assert s.select_table_sql("t", where="n = 'O''Brien'")
    assert s.select_table_sql("t", where="p LIKE 'C:\\\\%'")


EXPECTED = {
    "mysql": ("TRUNCATE TABLE `d`.`t``x`", "DROP TABLE `d`.`t``x`", "DROP VIEW `d`.`t``x`"),
    "mariadb": ("TRUNCATE TABLE `d`.`t``x`", "DROP TABLE `d`.`t``x`", "DROP VIEW `d`.`t``x`"),
    "postgresql": ('TRUNCATE TABLE "d"."t`x"', 'DROP TABLE "d"."t`x"', 'DROP VIEW "d"."t`x"'),
}


@pytest.mark.parametrize("engine", ["mysql", "mariadb", "postgresql"])
def test_truncate_y_drop_sql_citan_por_motor(engine):
    s = RigT(engine).open()
    name = "t`x" if engine != "postgresql" else "t`x"
    got = (s.truncate_table_sql(name, "d"), s.drop_table_sql(name, "d"), s.drop_view_sql(name, "d"))
    assert got == EXPECTED[engine]
    assert s.truncate_table_sql("t") == (
        'TRUNCATE TABLE "t"' if engine == "postgresql" else "TRUNCATE TABLE `t`"
    )


def test_truncate_y_drop_mongo_exactos():
    s = RigT("mongodb").open()
    assert s.truncate_table_sql("c") == 'db.getCollection("c").deleteMany({})'
    assert s.drop_table_sql('a"b', "d") == 'db.getSiblingDB("d").getCollection("a\\"b").drop()'
    assert s.drop_view_sql("v") == 'db.getCollection("v").drop()'


@pytest.mark.parametrize("engine", ["mysql", "postgresql", "mongodb"])
def test_destructivos_rechazan_nombres_invalidos(engine):
    s = RigT(engine).open()
    for call in (s.truncate_table_sql, s.drop_table_sql, s.drop_view_sql):
        for bad in ("", "a\x00", "x" * 129, "\udc80", None, 3):
            with pytest.raises(ValueError):
                call(bad)
            if bad is not None:
                with pytest.raises(ValueError):
                    call("t", bad)
    with pytest.raises(ValueError):
        s.drop_table_sql("$x") if engine == "mongodb" else s.drop_table_sql("")


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_destructivos_son_texto_puro_con_ejecucion_en_curso(engine):
    rig = RigT(engine, driver_kwargs={"block_on": ["SELECT 1"]})
    s = rig.open()
    handle = s.run(s.plan("SELECT 1", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    assert s.truncate_table_sql("t") and s.drop_table_sql("t") and s.drop_view_sql("t")
    handle.cancel()
    handle.wait(1.5)


@pytest.mark.parametrize("engine", ["mysql", "postgresql", "mongodb"])
def test_destructivos_funcionan_en_lost_y_no_ejecutan_nada(engine):
    rig = RigT(engine)
    s = rig.open()
    s._mark_lost("x")
    assert s.drop_table_sql("t") and s.truncate_table_sql("t") and s.drop_view_sql("t")
    assert rig.driver.executed == []


@pytest.mark.parametrize(
    ("engine", "tail"),
    [("mysql", "`t`"), ("postgresql", '"t"')],
)
def test_select_sin_limit_omite_limit(engine, tail):
    s = RigT(engine).open()
    assert s.select_table_sql("t", limit=None) == f"SELECT *\nFROM {tail}"
    got = s.select_table_sql("t", where="a = 1", order_by="b", limit=None)
    assert got == f"SELECT *\nFROM {tail}\nWHERE a = 1\nORDER BY b"


def test_select_sin_limit_mongo_omite_limit_y_conserva_las_validaciones():
    s = RigT("mongodb").open()
    assert s.select_table_sql("c", limit=None) == 'db.getCollection("c").find({}).skip(0)'
    assert s.select_table_sql("c", where="{a: 1}", limit=None).endswith(".find({a: 1}).skip(0)")
    with pytest.raises(ValueError):
        s.select_table_sql("c", where="{}); db.x.drop(", limit=None)


@pytest.mark.parametrize("engine", ["mysql", "postgresql", "mongodb"])
def test_select_sin_limit_rechaza_offset_y_where_roto(engine):
    s = RigT(engine).open()
    with pytest.raises(ValueError, match="offset"):
        s.select_table_sql("t", limit=None, offset=5)
    bad = "{}); db.x.drop(" if engine == "mongodb" else "1=1; drop table x"
    with pytest.raises(ValueError):
        s.select_table_sql("t", where=bad, limit=None)
    for bad_limit in (0, True, "5", 1.0):
        with pytest.raises(ValueError):
            s.select_table_sql("t", limit=bad_limit)


def test_list_views_delega_en_el_driver_y_respeta_session_busy_y_lost():
    rig = RigT()
    s = rig.open()
    assert s.list_views("a") == ["v1"] and s.list_tables("a") == ["t1"]
    assert "list_views:a" in rig.driver.calls
    s._mark_lost("x")
    with pytest.raises(SessionError, match="reconnect"):
        s.list_views()


def test_list_views_durante_otra_operacion_lanza_session_busy():
    rig = RigT()
    s = rig.open()
    gate, inside = threading.Event(), threading.Event()
    orig = rig.driver.list_tables

    def slow(database=None):
        inside.set()
        gate.wait(1.5)
        return orig(database)

    rig.driver.list_tables = slow
    t = threading.Thread(target=s.list_tables)
    t.start()
    assert inside.wait(1.5)
    with pytest.raises(SessionBusy):
        s.list_views()
    gate.set()
    t.join(2)

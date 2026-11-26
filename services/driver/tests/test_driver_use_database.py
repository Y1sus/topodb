# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de use_database/current_database por motor, y del eval determinista con sabotaje.
import importlib.util
from pathlib import Path

import psycopg
import pymysql
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Result, make_conn
from driver_mongo_fakes import FakeMongoServer
from tdb_contracts import Statement
from tdb_driver import (
    ConnectError,
    ConnectionLost,
    DatabaseSwitch,
    DriverError,
    InvalidDatabaseName,
    QueryError,
    open_driver,
)
from tdb_driver.mysql_driver import MySqlDriver, is_use_statement

SPEC = importlib.util.spec_from_file_location(
    "driver_run_database_evals",
    Path(__file__).parents[1] / "evals" / "run_database_evals.py",
)
assert SPEC and SPEC.loader
EVAL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EVAL)

BAD = ["", "   ", None, 5, "a\x00b", "a\nb", "a\tb", "a" * 65]


def my(**kw):
    srv = FakeMySqlServer()
    return srv, open_driver(make_conn(), PASSWORD, connect_factory=srv.connect, **kw)


def pg(**kw):
    srv = FakePgServer()
    drv = open_driver(
        make_conn("postgresql"), PASSWORD, ("127.0.0.1", 6000), connect_factory=srv.connect, **kw
    )
    return srv, drv


@pytest.mark.parametrize("bad", BAD)
def test_nombre_invalido_se_rechaza_sin_tocar_el_servidor(bad):
    for srv, drv in (my(), pg()):
        before = (len(srv.log), len(srv.connect_kwargs))
        with pytest.raises(InvalidDatabaseName):
            drv.use_database(bad)
        assert (len(srv.log), len(srv.connect_kwargs)) == before
        assert isinstance(InvalidDatabaseName("x"), (DriverError, QueryError, ValueError))


def test_mysql_current_database_sigue_a_use_database():
    srv, drv = my(database="app")
    assert drv.current_database() == "app"
    drv.use_database("otra")
    assert drv.current_database() == "otra"
    assert srv.connections[0].db == "otra" and len(srv.connections) == 1


def test_mysql_sin_base_inicial_es_none():
    assert my()[1].current_database() is None


def test_mysql_base_inexistente_es_query_error_y_no_cambia():
    srv, drv = my(database="app")
    srv.select_db_error = pymysql.err.OperationalError(1049, "Unknown database 'zz'")
    with pytest.raises(QueryError) as ei:
        drv.use_database("zz")
    assert ei.value.code == 1049
    assert drv.current_database() == "app"
    srv.select_db_error = None
    assert drv.ping()


def test_mysql_sin_permiso_es_query_error():
    srv, drv = my(database="app")
    srv.select_db_error = pymysql.err.OperationalError(1044, "Access denied for user to 'x'")
    with pytest.raises(QueryError, match="Access denied"):
        drv.use_database("x")
    assert drv.current_database() == "app"


def test_mysql_conexion_perdida_al_cambiar_marca_lost():
    srv, drv = my(database="app")
    srv.select_db_error = pymysql.err.OperationalError(2013, "Lost connection")
    with pytest.raises(ConnectionLost):
        drv.use_database("x")
    assert not drv.ping()


def test_mysql_con_transaccion_abierta_falla_sin_select_db():
    srv, drv = my(database="app")
    drv.begin()
    with pytest.raises(DriverError, match="transacción abierta"):
        drv.use_database("x")
    assert not any(e[1] == "SELECT_DB" for e in srv.log)
    assert drv.current_database() == "app"


def test_mysql_read_only_se_mantiene_en_la_misma_conexion():
    srv, drv = my(database="app", read_only=True)
    drv.use_database("otra")
    assert len(srv.connections) == 1
    assert [q for q in srv.queries() if "READ ONLY" in q] == ["SET SESSION TRANSACTION READ ONLY"]


def test_mysql_nunca_arma_sql_con_el_nombre():
    srv, drv = my()
    evil = "x`; DROP DATABASE a; --"
    drv.use_database(evil)
    assert srv.log[-1][1:] == ("SELECT_DB", evil)
    assert all(evil not in q for q in srv.queries() if q != "SELECT_DB")


def test_pg_current_database_es_la_de_la_conexion():
    srv, drv = pg(database="app")
    assert drv.current_database() == "app"
    drv.use_database("otra")
    assert drv.current_database() == "otra"


def test_pg_conserva_credenciales_endpoint_timeout_y_autocommit():
    srv, drv = pg(database="app", read_only=True, connect_timeout=3.0)
    drv.use_database("otra")
    first, second = srv.connect_kwargs
    assert {k: v for k, v in second.items() if k != "database"} == {
        k: v for k, v in first.items() if k != "database"
    }
    assert second["database"] == "otra" and second["read_only"] is True


def test_pg_cierra_la_vieja_solo_si_la_nueva_conecto():
    srv, drv = pg(database="app")
    old = srv.connections[0]
    srv.connect_error = psycopg.OperationalError(f"fatal: password {PASSWORD} incorrecta")
    with pytest.raises(ConnectError) as ei:
        drv.use_database("zz")
    assert PASSWORD not in str(ei.value)
    assert not old.closed and drv.current_database() == "app"
    srv.connect_error = None
    drv.use_database("zz")
    assert old.closed and not srv.connections[1].closed


@pytest.mark.parametrize("name", ["host=evil port=1", "postgresql://u@evil/x", "-c x=1", "a'b"])
def test_pg_nombre_hostil_va_como_valor_de_dbname_no_como_texto(name):
    srv, drv = pg(database="app")
    drv.use_database(name)
    assert srv.connect_kwargs[-1]["database"] == name
    assert drv.current_database() == name


def test_pg_con_transaccion_abierta_falla_y_no_abre_conexion():
    srv, drv = pg(database="app")
    drv.begin()
    with pytest.raises(DriverError, match="transacción abierta"):
        drv.use_database("x")
    assert len(srv.connect_kwargs) == 1


def test_mongo_current_database_por_defecto_y_tras_cambiar():
    srv = FakeMongoServer()
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, ("127.0.0.1", 1),
        connect_factory=srv.connect,
    )  # fmt: skip
    assert drv.current_database() == "test"
    drv.use_database("otra")
    assert drv.current_database() == "otra"
    with pytest.raises(InvalidDatabaseName):
        drv.use_database("a.b")
    assert drv.current_database() == "otra"


def test_use_database_con_driver_cerrado_es_driver_closed():
    from tdb_driver import DriverClosed

    _, drv = my()
    drv.close()
    with pytest.raises(DriverClosed):
        drv.use_database("x")


def test_eval_use_database_supera_umbral():
    report = EVAL.run()
    assert report["total"] == 360
    assert report["failed"] == []


def test_eval_es_determinista():
    a, b = EVAL.run(), EVAL.run()
    assert (a["total"], a["passed"], a["failed"]) == (b["total"], b["passed"], b["failed"])


def test_sabotaje_mysql_con_use_concatenado_hace_fallar_el_eval(monkeypatch):
    def use_sql(self, name):
        cur = self._raw.cursor()
        cur.execute("USE `" + name + "`")
        cur.close()

    monkeypatch.setattr(MySqlDriver, "_switch_database", use_sql)
    assert EVAL.run()["failed"]


def test_sabotaje_pg_que_cierra_la_vieja_antes_no_pasa_el_eval(monkeypatch):
    from tdb_driver.pg_driver import PgDriver

    def close_first(self, name):
        self._raw.close()
        self._raw = self._factory(**self._connect_kwargs(name))

    monkeypatch.setattr(PgDriver, "_switch_database", close_first)
    assert EVAL.run()["failed"]


@pytest.mark.parametrize(
    "sql",
    [
        "USE b",
        "  use`b`",
        "-- nota\n# otra\n/* y otra */ uSe\tb",
        "/*!40000 USE b */",
        "/*M!100100 use b */",
        "/*!99999 SELECT 1 */ USE b",
    ],
)
def test_mysql_detecta_use_con_comentarios_y_mayusculas(sql):
    assert is_use_statement(sql)


@pytest.mark.parametrize(
    "sql",
    ["SELECT 'use b'", "USER()", "used", "-- use b\nSELECT 1", "/* use b */ SELECT 1", "/* use b"],
)
def test_mysql_no_confunde_otra_sentencia_con_use(sql):
    assert not is_use_statement(sql)


def test_mysql_use_como_sentencia_pregunta_la_base_al_servidor_y_solo_entonces():
    srv, drv = my(database="app")
    srv.on("SELECT DATABASE()", Result([("db", 253, "text")], [("Real",)]))
    assert drv.execute(Statement("SELECT 1")).database_switch is None
    assert srv.queries() == ["SELECT 1"]
    cursor = drv.execute(Statement("use real"))
    assert cursor.database_switch == DatabaseSwitch("Real")
    assert drv.current_database() == "Real"
    assert srv.queries() == ["SELECT 1", "use real", "SELECT DATABASE()"]


def test_mysql_use_sin_respuesta_del_servidor_deja_la_base_desconocida():
    srv, drv = my(database="app")
    assert drv.execute(Statement("USE b")).database_switch == DatabaseSwitch(None)
    assert drv.current_database() is None

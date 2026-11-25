# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de open_driver: despacho por motor, endpoint, parámetros y errores de conexión.
import psycopg
import pymysql
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, make_conn
from tdb_driver import ConnectError, open_driver
from tdb_driver.mysql_driver import MySqlDriver
from tdb_driver.pg_driver import PgDriver


@pytest.mark.parametrize(
    ("engine", "cls"),
    [("mysql", MySqlDriver), ("mariadb", MySqlDriver), ("postgresql", PgDriver)],
)
def test_despacha_por_motor(engine, cls):
    srv = FakePgServer() if engine == "postgresql" else FakeMySqlServer()
    drv = open_driver(make_conn(engine), PASSWORD, connect_factory=srv.connect)
    assert isinstance(drv, cls)
    assert len(srv.connections) == 1


def test_sin_endpoint_usa_host_y_puerto_de_la_conexion():
    srv = FakeMySqlServer()
    open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    kw = srv.connect_kwargs[0]
    assert (kw["host"], kw["port"]) == ("db.internal", 3306)


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_endpoint_sobreescribe_host_y_puerto(engine):
    srv = FakePgServer() if engine == "postgresql" else FakeMySqlServer()
    open_driver(make_conn(engine), PASSWORD, ("127.0.0.1", 40123), connect_factory=srv.connect)
    kw = srv.connect_kwargs[0]
    assert (kw["host"], kw["port"]) == ("127.0.0.1", 40123)


@pytest.mark.parametrize("endpoint", [("", 1), ("h", 0), ("h", 70000), (None, 3306)])
def test_endpoint_invalido(endpoint):
    srv = FakeMySqlServer()
    with pytest.raises(ValueError, match="endpoint"):
        open_driver(make_conn(), PASSWORD, endpoint, connect_factory=srv.connect)
    assert srv.connections == []


def test_parametros_de_conexion():
    srv = FakeMySqlServer()
    open_driver(
        make_conn(),
        PASSWORD,
        connect_timeout=3.5,
        autocommit=False,
        database="shop",
        connect_factory=srv.connect,
    )
    kw = srv.connect_kwargs[0]
    assert kw["user"] == "app"
    assert kw["password"] == PASSWORD
    assert kw["database"] == "shop"
    assert kw["connect_timeout"] == 3.5
    assert kw["autocommit"] is False


def test_valores_por_defecto():
    srv = FakePgServer()
    open_driver(make_conn("postgresql"), connect_factory=srv.connect)
    kw = srv.connect_kwargs[0]
    assert kw["password"] is None
    assert kw["database"] is None
    assert kw["autocommit"] is True
    assert kw["connect_timeout"] == 10.0


def test_error_de_conexion_mysql_es_connect_error_sin_password():
    srv = FakeMySqlServer()
    srv.connect_error = pymysql.err.OperationalError(
        1045, f"Access denied for user 'app' (using password: YES) {PASSWORD}"
    )
    with pytest.raises(ConnectError) as ei:
        open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    assert ei.value.code == 1045
    assert PASSWORD not in str(ei.value)
    assert "db.internal:3306" in str(ei.value)
    assert ei.value.__cause__ is None


def test_error_de_conexion_pg_y_os_error():
    srv = FakePgServer()
    srv.connect_error = psycopg.OperationalError(f"connection failed {PASSWORD}")
    with pytest.raises(ConnectError) as ei:
        open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    assert PASSWORD not in str(ei.value)
    srv.connect_error = ConnectionRefusedError("refused")
    with pytest.raises(ConnectError, match="refused"):
        open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)


def test_error_no_relacionado_con_la_bd_no_se_traga():
    srv = FakeMySqlServer()
    srv.connect_error = RuntimeError("bug")
    with pytest.raises(RuntimeError):
        open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)


def test_context_manager_cierra():
    srv = FakeMySqlServer()
    with open_driver(make_conn(), PASSWORD, connect_factory=srv.connect) as drv:
        assert drv.ping()
    assert srv.connections[0].closed


def test_server_info():
    my = open_driver(make_conn(), PASSWORD, connect_factory=FakeMySqlServer().connect)
    assert my.server_info() == "8.0.36-fake"
    pg = open_driver(make_conn("postgresql"), PASSWORD, connect_factory=FakePgServer().connect)
    assert pg.server_info() == "PostgreSQL 16.2"


@pytest.mark.parametrize("engine", ["mysql", "mariadb", "postgresql"])
def test_database_none_usa_la_de_la_conexion(engine):
    srv = FakePgServer() if engine == "postgresql" else FakeMySqlServer()
    open_driver(make_conn(engine, database="shop"), PASSWORD, connect_factory=srv.connect)
    assert srv.connect_kwargs[0]["database"] == "shop"


@pytest.mark.parametrize("engine", ["mysql", "mariadb", "postgresql"])
def test_database_explicita_tiene_prioridad(engine):
    srv = FakePgServer() if engine == "postgresql" else FakeMySqlServer()
    conn = make_conn(engine, database="shop")
    open_driver(conn, PASSWORD, database="other", connect_factory=srv.connect)
    assert srv.connect_kwargs[0]["database"] == "other"


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_sin_database_en_ninguna_parte_sigue_siendo_none(engine):
    srv = FakePgServer() if engine == "postgresql" else FakeMySqlServer()
    open_driver(make_conn(engine), PASSWORD, connect_factory=srv.connect)
    assert srv.connect_kwargs[0]["database"] is None

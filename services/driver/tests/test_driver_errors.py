# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del mapeo de errores de PyMySQL y psycopg, ConnectionLost y estados del driver.
import psycopg
import pymysql
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, make_conn, table
from psycopg import errors as pg_errors
from tdb_contracts import Statement
from tdb_driver import (
    ConnectionLost,
    DriverClosed,
    DriverError,
    QueryCancelled,
    QueryError,
    open_driver,
)

Q = Statement("SELECT boom")


def mysql(err):
    srv = FakeMySqlServer()
    srv.on(Q.text, err)
    return srv, open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)


def pg(err):
    srv = FakePgServer()
    srv.on(Q.text, err)
    return srv, open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)


def test_mysql_error_de_servidor_es_query_error_con_codigo():
    _, drv = mysql(pymysql.err.ProgrammingError(1064, "You have an error in your SQL syntax"))
    with pytest.raises(QueryError) as ei:
        drv.execute(Q)
    assert ei.value.code == 1064
    assert "syntax" in str(ei.value)
    assert drv.ping()


def test_mysql_sqlstate_si_lo_trae():
    _, drv = mysql(pymysql.err.OperationalError(1146, "no table", sqlstate="42S02"))
    with pytest.raises(QueryError) as ei:
        drv.execute(Q)
    assert ei.value.sqlstate == "42S02"


def test_mysql_1317_es_query_cancelled():
    _, drv = mysql(pymysql.err.OperationalError(1317, "Query execution was interrupted"))
    with pytest.raises(QueryCancelled) as ei:
        drv.execute(Q)
    assert ei.value.code == 1317


@pytest.mark.parametrize(
    "exc",
    [
        pymysql.err.OperationalError(2013, "Lost connection to MySQL server during query"),
        pymysql.err.OperationalError(2006, "MySQL server has gone away"),
        pymysql.err.InterfaceError(0, ""),
        BrokenPipeError(32, "Broken pipe"),
        ConnectionResetError("reset"),
        TimeoutError("timed out"),
    ],
)
def test_mysql_conexion_caida_es_connection_lost_y_deja_el_driver_inutilizable(exc):
    srv, drv = mysql(exc)
    with pytest.raises(ConnectionLost, match="túnel"):
        drv.execute(Q)
    assert srv.connections[0].closed
    assert not drv.ping()
    assert not drv.in_transaction
    with pytest.raises(ConnectionLost):
        drv.execute(Statement("SELECT 1"))
    with pytest.raises(ConnectionLost):
        drv.begin()
    drv.close()
    drv.close()
    with pytest.raises(DriverClosed):
        drv.execute(Statement("SELECT 1"))


def test_pg_error_de_servidor_trae_sqlstate_y_mensaje():
    _, drv = pg(pg_errors.UndefinedTable("relation x does not exist"))
    with pytest.raises(QueryError) as ei:
        drv.execute(Q)
    assert ei.value.sqlstate == "42P01"
    assert "does not exist" in str(ei.value)
    assert drv.ping()


def test_pg_query_canceled():
    _, drv = pg(pg_errors.QueryCanceled("canceling statement"))
    with pytest.raises(QueryCancelled) as ei:
        drv.execute(Q)
    assert ei.value.sqlstate == "57014"


@pytest.mark.parametrize(
    "exc",
    [
        psycopg.OperationalError("server closed the connection unexpectedly"),
        pg_errors.AdminShutdown("terminating connection"),
        pg_errors.ConnectionFailure("connection failure"),
        psycopg.InterfaceError("connection is closed"),
        BrokenPipeError("pipe"),
    ],
)
def test_pg_conexion_caida_es_connection_lost(exc):
    srv, drv = pg(exc)
    with pytest.raises(ConnectionLost):
        drv.execute(Q)
    assert srv.connections[0].closed
    with pytest.raises(ConnectionLost):
        drv.execute(Statement("SELECT 1"))
    assert not drv.ping()


def test_pg_error_operacional_de_servidor_no_es_perdida():
    _, drv = pg(pg_errors.LockNotAvailable("could not obtain lock"))
    with pytest.raises(QueryError) as ei:
        drv.execute(Q)
    assert ei.value.sqlstate == "55P03"
    assert drv.ping()


def test_error_de_programacion_no_se_traduce():
    _, drv = mysql(RuntimeError("bug propio"))
    with pytest.raises(RuntimeError):
        drv.execute(Q)
    assert drv.ping()


def test_mensajes_de_error_no_incluyen_password():
    _, drv = mysql(pymysql.err.OperationalError(1105, f"unknown {PASSWORD} error"))
    with pytest.raises(QueryError) as ei:
        drv.execute(Q)
    assert PASSWORD not in str(ei.value)
    assert "***" in str(ei.value)


def test_cursor_se_cierra_si_la_conexion_cae_en_fetch():
    srv = FakeMySqlServer()
    srv.on("S", table(10))
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    cur = drv.execute(Statement("S"), fetch_size=2)
    cur.fetch()

    def boom(size=None):
        raise pymysql.err.OperationalError(2013, "Lost connection")

    srv.connections[0].cursors[-1].fetchmany = boom
    with pytest.raises(ConnectionLost):
        cur.fetch()
    assert cur.closed
    cur.close()
    with pytest.raises(DriverError):
        cur.fetch()


def test_cerrado_idempotente_y_driver_closed():
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    drv.close()
    drv.close()
    assert not drv.ping()
    for call in (
        lambda: drv.execute(Statement("SELECT 1")),
        drv.list_databases,
        drv.begin,
        drv.commit,
        drv.server_info,
        lambda: drv.use_database("x"),
    ):
        with pytest.raises(DriverClosed):
            call()


@pytest.mark.parametrize(
    ("message", "sqlstate"),
    [
        ('connection failed: FATAL:  password authentication failed for user "u"', "28P01"),
        ("FATAL:  no pg_hba.conf entry for host", "28P01"),
        ("FATAL:  la autentificación password falló para el usuario «u»", "28P01"),
        ("connection refused", None),
        ("timeout expired", None),
    ],
)
def test_pg_fallo_de_autenticacion_al_conectar_trae_sqlstate(message, sqlstate):
    def refuse(**_kw):
        raise psycopg.OperationalError(message)

    with pytest.raises(DriverError) as ei:
        open_driver(make_conn("postgresql"), PASSWORD, connect_factory=refuse)
    assert getattr(ei.value, "sqlstate", None) == sqlstate

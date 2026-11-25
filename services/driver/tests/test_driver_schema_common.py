# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas transversales del snapshot: conteo de consultas, nombres hostiles, errores y cancelación.
# ruff: noqa: S311
import random
import threading

import psycopg
import pymysql
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Hold, Result, make_conn
from driver_schema_rows import mysql_script, pg_script, random_tables, shuffle_rows, sorted_expected
from psycopg import errors as pg_errors
from tdb_contracts import ColumnSchema, Engine, SchemaSnapshot, TableSchema
from tdb_driver import (
    ConnectionLost,
    DriverClosed,
    QueryCancelled,
    QueryError,
    open_driver,
)

HOSTILE = ["x`; DROP TABLE users; --", '"; DROP TABLE users; --', "ñandú_日本", "a\tb", "%s", "'"]


def my(**kw):
    srv = FakeMySqlServer()
    return srv, open_driver(make_conn(), PASSWORD, connect_factory=srv.connect, **kw)


def pg(**kw):
    srv = FakePgServer()
    drv = open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect, **kw)
    return srv, drv


def script(kind, srv, drv, db, tables):
    (mysql_script if kind == "mysql" else pg_script)(srv, drv, db, tables)


def simple_tables(n):
    return [
        TableSchema(f"t{i:04d}", (ColumnSchema("id", "int", False),), ("id",)) for i in range(n)
    ]


@pytest.mark.parametrize("kind", ["mysql", "pg"])
def test_numero_de_consultas_constante_con_1_y_500_tablas(kind):
    counts = []
    for n in (1, 500):
        srv, drv = (my if kind == "mysql" else pg)()
        script(kind, srv, drv, "app", simple_tables(n))
        before = len(srv.log)
        got = drv.schema_snapshot("app")
        assert len(got.tables) == n
        counts.append(len(srv.log) - before)
    assert counts[0] == counts[1] <= 6


@pytest.mark.parametrize("kind", ["mysql", "pg"])
def test_orden_determinista_sin_importar_el_orden_de_filas(kind):
    engine = Engine.MYSQL if kind == "mysql" else Engine.POSTGRESQL
    tables = random_tables(random.Random(7), engine, 12)
    results = []
    for seed in range(4):
        srv, drv = (my if kind == "mysql" else pg)()
        script(kind, srv, drv, "app", tables)
        shuffle_rows(random.Random(seed), srv)
        results.append(drv.schema_snapshot("app"))
    assert all(r == results[0] for r in results)
    assert results[0].tables == tuple(sorted_expected(tables))
    names = [t.name for t in results[0].tables]
    assert names == sorted(names)


@pytest.mark.parametrize("name", HOSTILE)
def test_mysql_nombre_hostil_va_vinculado(name):
    srv, drv = my()
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[(name,)]))
    srv.on(drv.SQL_SCHEMA_TABLES, Result(rows=[(name,)]))
    srv.on(drv.SQL_SCHEMA_COLUMNS, Result(rows=[(name, name, 1, "int", "YES", name, "", None)]))
    got = drv.schema_snapshot(name)
    assert got.database == name
    assert got.tables[0].name == name
    assert got.tables[0].columns[0].default == name
    allowed = {
        drv.SQL_SCHEMA_NAME,
        drv.SQL_SCHEMA_TABLES,
        drv.SQL_SCHEMA_COLUMNS,
        drv.SQL_SCHEMA_INDEXES,
        drv.SQL_SCHEMA_FKS,
    }
    sent = srv.log[-5:]
    assert {q for _, q, _ in sent} == allowed
    assert all(a == (name,) for _, _, a in sent)


@pytest.mark.parametrize("name", HOSTILE)
def test_pg_nombre_hostil_va_vinculado(name):
    srv, drv = pg()
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[(name,)]))
    srv.on(drv.SQL_SCHEMA_COLUMNS, Result(rows=[(name, name, 1, "text", False, name, "", "")]))
    got = drv.schema_snapshot(name)
    assert got.database == name
    assert got.tables[0].name == name
    sent = srv.log[-5:]
    assert {q for _, q, _ in sent} == {
        drv.SQL_SCHEMA_NAME,
        drv.SQL_SCHEMA_COLUMNS,
        drv.SQL_SCHEMA_INDEXES,
        drv.SQL_SCHEMA_PKS,
        drv.SQL_SCHEMA_FKS,
    }
    assert all(a == (name,) for _, _, a in sent)


@pytest.mark.parametrize("kind", ["mysql", "pg"])
def test_base_inexistente_es_error_claro_y_no_consulta_mas(kind):
    srv, drv = (my if kind == "mysql" else pg)()
    with pytest.raises(QueryError, match="no existe"):
        drv.schema_snapshot("fantasma")
    assert len(srv.log) == 1


@pytest.mark.parametrize("kind", ["mysql", "pg"])
def test_sin_base_actual_es_error_claro(kind):
    srv, drv = (my if kind == "mysql" else pg)()
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[(None,)]))
    with pytest.raises(QueryError, match="actual"):
        drv.schema_snapshot()


@pytest.mark.parametrize("kind", ["mysql", "pg"])
def test_base_existente_sin_tablas_es_snapshot_vacio(kind):
    srv, drv = (my if kind == "mysql" else pg)()
    script(kind, srv, drv, "vacia", [])
    got = drv.schema_snapshot("vacia")
    assert got.tables == ()
    assert got.database == "vacia"


def test_none_se_vincula_como_none_y_usa_el_nombre_resuelto():
    srv, drv = my()
    mysql_script(srv, drv, "actual", simple_tables(1))
    got = drv.schema_snapshot()
    assert srv.log[-5][2] == (None,)
    assert all(a == ("actual",) for _, _, a in srv.log[-4:])
    assert got.database == "actual"


@pytest.mark.parametrize("kind", ["mysql", "pg"])
def test_error_del_servidor_se_traduce_a_query_error(kind):
    srv, drv = (my if kind == "mysql" else pg)()
    script(kind, srv, drv, "app", simple_tables(1))
    if kind == "mysql":
        srv.on(drv.SQL_SCHEMA_COLUMNS, pymysql.err.OperationalError(1142, "SELECT denied"))
        with pytest.raises(QueryError, match="denied") as ei:
            drv.schema_snapshot("app")
        assert ei.value.code == 1142
    else:
        srv.on(drv.SQL_SCHEMA_INDEXES, pg_errors.InsufficientPrivilege("permission denied"))
        with pytest.raises(QueryError, match="denied") as ei:
            drv.schema_snapshot("app")
        assert ei.value.sqlstate == "42501"
    script(kind, srv, drv, "app", simple_tables(1))
    assert len(drv.schema_snapshot("app").tables) == 1


def test_mysql_conexion_perdida_marca_el_driver_como_perdido():
    srv, drv = my()
    mysql_script(srv, drv, "app", simple_tables(1))
    srv.on(drv.SQL_SCHEMA_COLUMNS, pymysql.err.OperationalError(2013, "Lost connection"))
    with pytest.raises(ConnectionLost):
        drv.schema_snapshot("app")
    with pytest.raises(ConnectionLost):
        drv.schema_snapshot("app")


def test_pg_conexion_perdida_marca_el_driver_como_perdido():
    srv, drv = pg()
    pg_script(srv, drv, "public", simple_tables(1))
    srv.on(drv.SQL_SCHEMA_PKS, psycopg.OperationalError("server closed the connection"))
    with pytest.raises(ConnectionLost):
        drv.schema_snapshot()
    with pytest.raises(ConnectionLost):
        drv.schema_snapshot()


def test_driver_cerrado_lanza_driver_closed():
    srv, drv = my()
    drv.close()
    with pytest.raises(DriverClosed):
        drv.schema_snapshot()


@pytest.mark.parametrize("kind", ["mysql", "pg"])
def test_read_only_solo_emite_selects(kind):
    srv, drv = (my if kind == "mysql" else pg)(read_only=True)
    script(kind, srv, drv, "app", simple_tables(2))
    got = drv.schema_snapshot("app")
    assert len(got.tables) == 2
    texts = [q for _, q, _ in srv.log if q.strip().upper().split()[0] not in ("SET", "PING")]
    assert texts
    assert all(q.lstrip().upper().startswith("SELECT") for q in texts)


@pytest.mark.parametrize("kind", ["mysql", "pg"])
def test_cancelar_a_mitad_del_snapshot_lanza_query_cancelled(kind):
    srv, drv = (my if kind == "mysql" else pg)()
    script(kind, srv, drv, "app", simple_tables(1))
    hold = Hold()
    srv.on(drv.SQL_SCHEMA_COLUMNS, hold)
    box = {}

    def run():
        try:
            drv.schema_snapshot("app")
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    th = threading.Thread(target=run)
    th.start()
    assert hold.started.wait(2)
    drv.cancel()
    th.join(3)
    assert isinstance(box.get("error"), QueryCancelled)
    srv.on(drv.SQL_SCHEMA_COLUMNS, Result())
    assert drv.schema_snapshot("app").database == "app"


def test_cancel_con_resultado_parcial_igual_cancela():
    srv, drv = my()
    mysql_script(srv, drv, "app", simple_tables(1))
    hold = Hold(soft=Result())
    srv.on(drv.SQL_SCHEMA_TABLES, hold)
    box = {}

    def run():
        try:
            drv.schema_snapshot("app")
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    th = threading.Thread(target=run)
    th.start()
    assert hold.started.wait(2)
    drv.cancel()
    th.join(3)
    assert isinstance(box.get("error"), QueryCancelled)


def test_snapshot_es_un_schema_snapshot_del_motor_de_la_conexion():
    srv, drv = my()
    mysql_script(srv, drv, "app", simple_tables(1))
    got = drv.schema_snapshot("app")
    assert isinstance(got, SchemaSnapshot)
    assert got.engine is Engine.MYSQL

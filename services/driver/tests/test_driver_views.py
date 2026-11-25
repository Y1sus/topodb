# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de list_views y de que list_tables deje fuera las vistas, por motor.
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Result, make_conn
from driver_mongo_fakes import FakeMongoServer
from tdb_driver import open_driver

EVIL = "x`; DROP DATABASE a; --"


def _sql(engine):
    srv = FakePgServer() if engine == "postgresql" else FakeMySqlServer()
    return srv, open_driver(make_conn(engine), PASSWORD, connect_factory=srv.connect)


@pytest.mark.parametrize("engine", ["mysql", "mariadb", "postgresql"])
def test_list_views_vincula_la_base_y_devuelve_los_nombres(engine):
    srv, drv = _sql(engine)
    srv.on(drv.SQL_VIEWS, Result([("v", 253, "")], [("v1",), ("v2",)]))
    assert drv.list_views(EVIL) == ["v1", "v2"]
    assert drv.list_views() == ["v1", "v2"]
    assert [p for _, q, p in srv.log if q == drv.SQL_VIEWS] == [(EVIL,), (None,)]
    assert EVIL not in drv.SQL_VIEWS and "%s" in drv.SQL_VIEWS


@pytest.mark.parametrize("engine", ["mysql", "mariadb", "postgresql"])
def test_list_tables_excluye_vistas_y_list_views_solo_las_incluye(engine):
    _, drv = _sql(engine)
    assert "<> 'VIEW'" in drv.SQL_TABLES
    assert drv.SQL_TABLES != drv.SQL_VIEWS


def test_pg_incluye_vistas_materializadas_del_esquema():
    _, drv = _sql("postgresql")
    assert "relkind IN ('v', 'm')" in drv.SQL_VIEWS
    assert "current_schema()" in drv.SQL_VIEWS


def test_mysql_filtra_por_table_type_view():
    _, drv = _sql("mysql")
    assert "table_type = 'VIEW'" in drv.SQL_VIEWS


def test_mongo_list_views_solo_colecciones_view_sin_system():
    srv = FakeMongoServer()
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, database="app", connect_factory=srv.connect
    )
    srv.collections["app"] = [
        {"name": "z", "type": "view"}, {"name": "a", "type": "collection"},
        {"name": "b", "type": "view"}, {"name": "system.views", "type": "collection"},
        {"name": "t", "type": "timeseries"},
    ]  # fmt: skip
    assert drv.list_views() == ["b", "z"]
    assert drv.list_tables() == ["a"]
    assert drv.list_views("otra") == []
    assert srv.names("list_collections")[-1][1] == "otra"

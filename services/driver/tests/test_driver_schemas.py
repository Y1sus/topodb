# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de list_schemas por motor y gate del eval de esquemas con sabotajes.
import importlib.util
import logging
from pathlib import Path

import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Result, make_conn
from driver_mongo_fakes import FakeMongoServer
from tdb_driver import QueryError, open_driver

SPEC = importlib.util.spec_from_file_location(
    "driver_run_table_evals_schemas", Path(__file__).parents[1] / "evals" / "run_table_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


@pytest.fixture(autouse=True)
def _quiet_sqlglot():
    logging.getLogger("sqlglot").setLevel(logging.CRITICAL)


def _pg(database="app"):
    srv = FakePgServer()
    drv = open_driver(
        make_conn("postgresql"), PASSWORD, database=database, connect_factory=srv.connect
    )
    return srv, drv


def _failed(cases):
    return [name for name, ok in cases if not ok]


def test_pg_lista_los_esquemas_ordenados_sin_internos():
    srv, drv = _pg()
    rows = [("z",), ("public",), ("pg_catalog",), ("information_schema",), ("pg_toast",), ("a",)]
    srv.on(drv.SQL_SCHEMAS, Result([("nspname", 19, "")], rows))
    assert drv.list_schemas() == ["a", "public", "z"]
    assert drv.list_schemas("app") == ["a", "public", "z"]


def test_pg_sql_filtra_internos_y_exige_usage():
    _, drv = _pg()
    assert "has_schema_privilege" in drv.SQL_SCHEMAS and "'USAGE'" in drv.SQL_SCHEMAS
    assert "information_schema" in drv.SQL_SCHEMAS and "'pg_'" in drv.SQL_SCHEMAS
    assert "%s" not in drv.SQL_SCHEMAS


def test_pg_otra_base_es_error_claro_y_no_consulta():
    srv, drv = _pg()
    with pytest.raises(QueryError, match="use_database"):
        drv.list_schemas("otra")
    assert not [e for e in srv.log if e[1] == drv.SQL_SCHEMAS]


@pytest.mark.parametrize("engine", ["mysql", "mariadb"])
def test_mysql_y_mariadb_devuelven_vacio_sin_consultar(engine):
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(engine), PASSWORD, connect_factory=srv.connect)
    assert drv.list_schemas() == [] and drv.list_schemas("otra") == []
    assert srv.log == []


def test_mongo_devuelve_vacio():
    srv = FakeMongoServer()
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, database="app", connect_factory=srv.connect
    )
    assert drv.list_schemas() == []


def test_pg_table_info_usa_el_esquema_y_no_la_base():
    _, drv = _pg("app")
    for sql in (drv.SQL_TABLES, drv.SQL_VIEWS, drv.SQL_COLUMNS, drv.SQL_SCHEMA_NAME):
        assert "COALESCE(%s::text, current_schema()::text)" in sql


def test_eval_esquemas_pasa():
    cases = MOD.part_schemas()
    assert len(cases) >= 1000 and _failed(cases) == []
    assert MOD.part_schemas(20) == MOD.part_schemas(20)


def test_sabotaje_sin_filtrar_internos_falla_el_eval(monkeypatch):
    import tdb_driver.pg_driver as pg

    def sin_filtro(self, database=None):
        return [str(r[0]) for r in self._query_all(self.SQL_SCHEMAS, ())]

    monkeypatch.setattr(pg.PgDriver, "list_schemas", sin_filtro)
    assert any(n.startswith("pg-schemas") for n in _failed(MOD.part_schemas(30)))


def test_sabotaje_aceptar_otra_base_falla_el_eval(monkeypatch):
    import tdb_driver.pg_driver as pg

    monkeypatch.setattr(pg.PgDriver, "current_database", lambda self: None)
    assert any(n.startswith("pg-schemas") for n in _failed(MOD.part_schemas(30)))

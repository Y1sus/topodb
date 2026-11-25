# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Gate del eval de tablas del driver (Fase 7.3) y sabotajes que deben hacerlo fallar.
import importlib.util
import logging
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "driver_run_table_evals", Path(__file__).parents[1] / "evals" / "run_table_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


@pytest.fixture(autouse=True)
def _quiet_sqlglot():
    logging.getLogger("sqlglot").setLevel(logging.CRITICAL)


def _failed(cases):
    return [name for name, ok in cases if not ok]


def test_eval_ddl_pg_reparsea_con_todas_las_columnas_y_la_pk():
    cases = MOD.part_pg_ddl()
    assert len(cases) >= 300 and _failed(cases) == []


def test_eval_table_info_y_ddl_con_nombres_hostiles():
    cases = MOD.part_io()
    assert len(cases) >= 600 and _failed(cases) == []


def test_eval_es_determinista():
    assert MOD.part_pg_ddl(30) == MOD.part_pg_ddl(30)


def test_sabotaje_ddl_sin_duplicar_comillas_falla_el_eval(monkeypatch):
    monkeypatch.setattr(MOD.ddl, "quote_pg", lambda n: '"' + n + '"')
    assert _failed(MOD.part_pg_ddl(60))


def test_sabotaje_sin_pk_en_el_ddl_falla_el_eval(monkeypatch):
    real = MOD.ddl.pg_table_ddl

    def sin_pk(schema, table):
        return real(schema, MOD.TableDetail(table.name, table.columns, (), table.indexes, ()))

    monkeypatch.setattr(MOD.ddl, "pg_table_ddl", sin_pk)
    assert _failed(MOD.part_pg_ddl(60))


def test_sabotaje_mysql_sin_duplicar_backticks_falla_el_eval(monkeypatch):
    import tdb_driver.mysql_driver as my

    monkeypatch.setattr(my, "quote_mysql", lambda n: "`" + n + "`")
    assert any(n.startswith("mysql-io") for n in _failed(MOD.part_io(30)))


def test_sabotaje_show_create_con_parametros_vacios_falla_el_eval(monkeypatch):
    import tdb_driver.mysql_driver as my

    real = my.MySqlDriver._meta

    def con_tupla(self, sql, params):
        return real(self, sql, () if params is None else params)

    monkeypatch.setattr(my.MySqlDriver, "_meta", con_tupla)
    assert any("mysql-io" in n and n.endswith(":ddl") for n in _failed(MOD.part_io(10)))


def test_eval_list_views_con_bases_hostiles_vinculadas():
    cases = MOD.part_views()
    assert sum(1 for n, _ in cases if n.startswith("mysql-views")) >= 300
    assert sum(1 for n, _ in cases if n.startswith("postgresql-views")) >= 300
    assert sum(1 for n, _ in cases if n.startswith("mongo-views")) >= 300
    assert _failed(cases) == []


def test_sabotaje_list_views_que_interpola_la_base_falla_el_eval(monkeypatch):
    import tdb_driver.base as base

    def interpolado(self, database=None):
        return [str(r[0]) for r in self._query_all(self.SQL_VIEWS + f" /* {database} */", ())]

    monkeypatch.setattr(base.Driver, "list_views", interpolado)
    assert any(
        n.startswith(("mysql-views", "postgresql-views")) for n in _failed(MOD.part_views(20))
    )


def test_sabotaje_list_views_mongo_que_mezcla_colecciones_falla_el_eval(monkeypatch):
    import tdb_driver.mongo_driver as mg

    monkeypatch.setattr(mg.MongoDriver, "list_views", mg.MongoDriver.list_tables)
    assert any(n.startswith("mongo-views") for n in _failed(MOD.part_views(20)))


def test_sabotaje_list_tables_que_vuelve_a_incluir_vistas_falla_el_eval(monkeypatch):
    import tdb_driver.mysql_driver as my

    monkeypatch.setattr(
        my.MySqlDriver, "SQL_TABLES", "SELECT table_name FROM information_schema.tables"
    )
    assert any(n.startswith("mysql-views") for n in _failed(MOD.part_views(20)))

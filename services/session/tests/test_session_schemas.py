# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de list_schemas de la sesión y gate del eval con sabotajes.
import importlib.util
from pathlib import Path

import pytest
from table_fakes import RigT
from tdb_contracts import Engine
from tdb_driver import ConnectionLost
from tdb_session import DatabaseError, SessionBusy, SessionState
from tdb_session._table import select_table_sql

SPEC = importlib.util.spec_from_file_location(
    "session_run_table_evals_schemas", Path(__file__).parents[1] / "evals" / "run_table_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def _failed(cases):
    return [name for name, ok in cases if not ok]


def _open(engine="postgresql", database="app"):
    rig = RigT(engine=engine, driver_kwargs={"database": database})
    return rig, rig.open()


def test_list_schemas_delega_en_el_driver():
    rig, s = _open()
    assert s.list_schemas() == ["public", "ventas"]
    assert s.list_schemas("app") == ["public", "ventas"]
    assert rig.driver.calls[-2:] == ["list_schemas:None", "list_schemas:app"]


def test_pg_otra_base_lanza_database_error_sin_llegar_al_driver():
    rig, s = _open()
    with pytest.raises(DatabaseError, match="use_database"):
        s.list_schemas("otra")
    assert "list_schemas:otra" not in rig.driver.calls


@pytest.mark.parametrize("engine", ["mysql", "mariadb", "mongodb"])
def test_otros_motores_delegan_sin_comparar(engine):
    rig, s = _open(engine)
    s.list_schemas("otra")
    assert rig.driver.calls[-1] == "list_schemas:otra"


def test_con_ejecucion_en_curso_lanza_session_busy():
    rig = RigT(engine="postgresql", driver_kwargs={"block_on": ["SELECT 1"]})
    s = rig.open()
    from tdb_session import Scope

    handle = s.run(s.plan("SELECT 1", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    with pytest.raises(SessionBusy):
        s.list_schemas()
    handle.cancel()
    assert handle.wait(1.5) is not None


def test_conexion_perdida_pasa_la_sesion_a_lost():
    rig, s = _open()
    rig.driver.fail_on = {"list_schemas:None"}
    rig.driver.lost = True
    with pytest.raises(ConnectionLost):
        s.list_schemas()
    assert s.state is SessionState.LOST


def test_pg_el_parametro_database_es_el_esquema_citado_sin_base():
    text = select_table_sql(Engine.POSTGRESQL, "t", 'es"quema')
    assert 'FROM "es""quema"."t"' in text
    assert 'FROM "t"' in select_table_sql(Engine.POSTGRESQL, "t")


def test_eval_esquemas_pasa():
    cases = MOD.part_schemas(40)
    assert len(cases) >= 120 and _failed(cases) == []
    assert MOD.part_schemas(10) == MOD.part_schemas(10)


def test_sabotaje_pg_sin_comparar_la_base_falla_el_eval(monkeypatch):
    import table_fakes

    monkeypatch.setattr(table_fakes.FakeTableDriver, "current_database", lambda self: None)
    assert any(n.startswith("postgresql-schemas") for n in _failed(MOD.part_schemas(10)))

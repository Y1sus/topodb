# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de la base activa de session: database, use_database, evento y eval con sabotaje.
# ruff: noqa: S105, S106
import importlib.util
from pathlib import Path

import pytest
from session_fakes import PASSWORD, Rig
from tdb_driver import ConnectionLost, DriverClosed
from tdb_session import (
    DatabaseChanged,
    DatabaseError,
    Scope,
    SessionBusy,
    SessionClosed,
    SessionError,
    SessionState,
)

SPEC = importlib.util.spec_from_file_location(
    "session_run_database_evals", Path(__file__).parents[1] / "evals" / "run_database_evals.py"
)
assert SPEC and SPEC.loader
EVAL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EVAL)


def go(**driver_kwargs):
    rig = Rig(driver_kwargs=driver_kwargs)
    return rig, rig.open()


def changes(rig):
    return [e for e in rig.events if isinstance(e, DatabaseChanged)]


def test_database_al_abrir_es_la_de_la_conexion():
    _, s = go()
    assert s.database == "app"


def test_database_sin_base_es_none():
    from dataclasses import replace

    from session_fakes import ENV, connection

    rig = Rig()
    s = rig.open(replace(connection(), database=None, environment=ENV.name))
    assert s.database is None


def test_use_database_ok_actualiza_emite_y_llega_al_driver():
    rig, s = go()
    s.use_database("b")
    assert s.database == "b"
    assert rig.driver.calls == ["use:b"]
    assert changes(rig) == [DatabaseChanged("b")]


def test_use_database_con_fallo_no_cambia_ni_emite_y_no_filtra_la_contrasena():
    rig, s = go(fail_use=["zz"])
    with pytest.raises(DatabaseError) as ei:
        s.use_database("zz")
    assert PASSWORD not in str(ei.value) and "***" in str(ei.value)
    assert s.database == "app" and changes(rig) == []
    assert s.state is SessionState.READY
    assert s.list_databases() == ["a", "b"]


@pytest.mark.parametrize("bad", ["", "   ", None, 5, b"x"])
def test_nombre_vacio_o_de_tipo_incorrecto_es_database_error(bad):
    rig, s = go()
    with pytest.raises(DatabaseError):
        s.use_database(bad)
    assert rig.driver.calls == [] and s.database == "app"


def test_con_transaccion_abierta_es_error_claro_y_no_llega_al_driver():
    rig, s = go()
    s.begin()
    with pytest.raises(DatabaseError, match="transacción abierta"):
        s.use_database("b")
    assert "use:b" not in rig.driver.calls and s.database == "app" and changes(rig) == []
    s.rollback()
    s.use_database("b")
    assert s.database == "b"


def test_con_ejecucion_en_curso_es_busy_y_no_cambia():
    rig, s = go(block_on=["SELECT 2"])
    handle = s.run(s.plan("SELECT 2", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    with pytest.raises(SessionBusy):
        s.use_database("b")
    assert s.database == "app"
    handle.cancel()
    handle.wait(1.5)


def test_conexion_perdida_al_cambiar_marca_lost_y_no_cambia():
    rig, s = go(lost_use=["b"])
    with pytest.raises(ConnectionLost):
        s.use_database("b")
    assert s.state is SessionState.LOST
    assert s.database == "app" and changes(rig) == []
    with pytest.raises(SessionError):
        s.use_database("c")


def test_sesion_cerrada():
    _, s = go()
    s.close()
    with pytest.raises(SessionClosed):
        s.use_database("b")
    assert issubclass(DriverClosed, Exception)


def test_el_exito_invalida_el_plan_anterior():
    from tdb_session import PlanRejected

    _, s = go()
    plan = s.plan("SELECT 1", Scope.ALL)
    s.use_database("b")
    with pytest.raises(PlanRejected):
        s.run(plan)
    assert s.run(s.plan("SELECT 1", Scope.ALL)).wait(1.5) is not None


def test_el_fallo_no_invalida_el_plan():
    _, s = go(fail_use=["zz"])
    plan = s.plan("SELECT 1", Scope.ALL)
    with pytest.raises(DatabaseError):
        s.use_database("zz")
    assert s.run(plan).wait(1.5) is not None


def test_reconnect_conserva_la_ultima_base_elegida():
    rig, s = go()
    s.use_database("b")
    rig.driver.lost = True
    with pytest.raises(ConnectionLost):
        s.list_databases()
    s.reconnect()
    assert rig.driver_calls[-1]["database"] == "b"
    assert s.database == "b"


def test_reconnect_sin_cambio_no_pasa_database_al_driver():
    rig, s = go()
    s.reconnect()
    assert "database" not in rig.driver_calls[-1]


def test_database_tras_perdida_devuelve_la_ultima_conocida():
    rig, s = go()
    s.use_database("b")
    rig.driver.lost = True
    with pytest.raises(ConnectionLost):
        s.list_databases()
    assert s.database == "b"


def test_eval_use_database_supera_umbral_y_es_determinista():
    a, b = EVAL.run(), EVAL.run()
    assert a["total"] == 360 and a["failed"] == []
    assert (a["total"], a["passed"], a["failed"]) == (b["total"], b["passed"], b["failed"])


def test_sabotaje_session_que_actualiza_antes_de_confirmar_hace_fallar_el_eval(monkeypatch):
    from tdb_session._session import RealSession

    orig = RealSession.use_database

    def eager(self, name):
        self._chosen_db = name
        try:
            orig(self, name)
        except Exception:
            raise

    monkeypatch.setattr(RealSession, "use_database", eager)
    monkeypatch.setattr(
        RealSession, "database", property(lambda self: self._chosen_db or self.connection.database)
    )
    assert EVAL.run()["failed"]


def test_sabotaje_sin_scrub_la_contrasena_del_driver_llegaria_al_mensaje(monkeypatch):
    from tdb_session import _open

    monkeypatch.setattr(_open, "scrub", lambda text, secrets: str(text))
    _, s = go(fail_use=["zz"])
    with pytest.raises(DatabaseError) as ei:
        s.use_database("zz")
    assert PASSWORD in str(ei.value)

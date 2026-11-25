# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de Session.schema_snapshot: delegación al driver, estados y ausencia de historial.
import threading

import pytest
from phase5_fakes import SNAPSHOT, Recorder, Rig5
from tdb_driver import ConnectionLost, QueryError
from tdb_session import Scope, SessionBusy, SessionClosed, SessionError, SessionState


def test_delega_en_el_driver_con_la_base_indicada_o_none():
    rig = Rig5()
    s = rig.open()
    assert s.schema_snapshot() is SNAPSHOT
    assert s.schema_snapshot("otra") is SNAPSHOT
    assert rig.driver.snapshot_calls == [None, "otra"]


def test_no_registra_historial_ni_toca_el_plan():
    rec, rig = Recorder(), Rig5()
    s = rig.open(recorder=rec)
    plan = s.plan("SELECT 1", Scope.ALL)
    s.schema_snapshot()
    assert rec.entries == [] and rig.driver.executed == []
    assert s.run(plan).wait(1.5) is not None


def test_con_ejecucion_en_curso_lanza_session_busy():
    rig = Rig5(driver_kwargs={"block_on": ["SELECT 1"]})
    s = rig.open()
    handle = s.run(s.plan("SELECT 1", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    with pytest.raises(SessionBusy):
        s.schema_snapshot()
    handle.cancel()
    assert handle.wait(1.5) is not None
    assert s.schema_snapshot() is SNAPSHOT


def test_durante_otra_operacion_lanza_session_busy():
    rig = Rig5()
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
        s.schema_snapshot()
    gate.set()
    t.join(2)


def test_lost_y_closed_lanzan_errores_claros():
    rig = Rig5()
    s = rig.open()
    s._mark_lost("x")
    with pytest.raises(SessionError, match="reconnect"):
        s.schema_snapshot()
    s.close()
    with pytest.raises(SessionClosed):
        s.schema_snapshot()


def test_connection_lost_marca_la_sesion_lost():
    rig = Rig5()
    s = rig.open()
    rig.driver.snapshot_error = ConnectionLost("se cayó")
    with pytest.raises(ConnectionLost):
        s.schema_snapshot()
    assert s.state is SessionState.LOST


def test_error_del_servidor_se_propaga_y_la_sesion_sigue_lista():
    rig = Rig5()
    s = rig.open()
    rig.driver.snapshot_error = QueryError("no existe la base")
    with pytest.raises(QueryError):
        s.schema_snapshot("x")
    assert s.state is SessionState.READY

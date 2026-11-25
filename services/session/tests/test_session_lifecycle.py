# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de cancelación, conexión perdida, reconnect, cierre, operaciones y concurrencia.
# ruff: noqa: S105, S106
import threading
import time

import pytest
from session_fakes import PASSWORD, FakeStore, Rig, connect_error
from tdb_contracts import Column
from tdb_driver import ConnectionLost
from tdb_session import (
    ConnectFailed,
    OnFailure,
    PlanRejected,
    RunFinished,
    RunStatus,
    Scope,
    SessionBusy,
    SessionClosed,
    SessionError,
    SessionState,
    StateChanged,
    StatementFinished,
)


def go(**driver_kwargs):
    rig = Rig(driver_kwargs=driver_kwargs)
    return rig, rig.open()


def finish(handle):
    result = handle.wait(1.5)
    assert result is not None, "la ejecución no terminó"
    return result


def test_cancel_a_mitad_con_driver_bloqueante():
    rig, s = go(block_on=["SELECT 2"])
    handle = s.run(s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    handle.cancel()
    done = finish(handle)
    assert done.status is RunStatus.CANCELLED
    assert rig.driver.executed == ["SELECT 1", "SELECT 2"]
    assert rig.driver.cancel_calls >= 1
    assert len(done.reports) == 2 and done.reports[1].error
    assert s.state is SessionState.READY and handle.done


def test_session_cancel_equivale_a_handle_cancel():
    rig, s = go(block_on=["SELECT 2"])
    handle = s.run(s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    s.cancel()
    assert finish(handle).status is RunStatus.CANCELLED
    s.cancel()
    handle.cancel()


def test_cancel_que_cae_entre_sentencias_detiene_la_siguiente():
    rig, s = go()
    rig.driver.on_execute = lambda t: s.cancel() if t == "SELECT 1" else None
    done = finish(s.run(s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL)))
    assert done.status is RunStatus.CANCELLED and rig.driver.executed == ["SELECT 1"]
    assert done.reports[0].error is None


def test_query_cancelled_es_cancelled_no_failed():
    rig, s = go(cancel_on=["SELECT 2"])
    done = finish(s.run(s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL)))
    assert done.status is RunStatus.CANCELLED and rig.driver.executed == ["SELECT 1", "SELECT 2"]


def test_cancel_con_rollback_propio_hace_rollback():
    rig, s = go(block_on=["SELECT 2"])
    handle = s.run(s.plan("SELECT 1; SELECT 2", Scope.ALL), on_failure=OnFailure.ROLLBACK)
    assert rig.driver.entered.wait(1.5)
    handle.cancel()
    done = finish(handle)
    assert done.status is RunStatus.CANCELLED
    assert rig.driver.calls[0] == "begin" and rig.driver.calls[-1] == "rollback"
    assert "commit" not in rig.driver.calls


def test_cancel_con_transaccion_del_usuario_no_la_toca():
    rig, s = go(block_on=["SELECT 2"])
    s.begin()
    handle = s.run(s.plan("SELECT 1; SELECT 2", Scope.ALL), on_failure=OnFailure.ROLLBACK)
    assert rig.driver.entered.wait(1.5)
    handle.cancel()
    finish(handle)
    assert "rollback" not in rig.driver.calls and s.in_transaction


def test_cancel_sin_ejecucion_no_hace_nada():
    rig, s = go()
    s.cancel()
    assert rig.driver.cancel_calls == 0


def test_conexion_perdida_marca_lost_y_no_reintenta():
    rig, s = go(lost_on=["SELECT 2"])
    handle = s.run(s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL))
    done = finish(handle)
    assert done.status is RunStatus.FAILED and "perdió" in done.message
    assert rig.driver.executed == ["SELECT 1", "SELECT 2"]
    assert s.state is SessionState.LOST and not s.in_transaction
    states = [e.state for e in rig.events if isinstance(e, StateChanged)]
    assert states[-1] is SessionState.LOST
    assert rig.events[-1] == done
    assert isinstance(rig.events[-2], StateChanged) and rig.events[-2].state is SessionState.LOST
    first = rig.of(StatementFinished)[0].result
    assert first.closed
    with pytest.raises(SessionError, match="perdió"):
        first.fetch(1)
    plan = s.plan("SELECT 1", Scope.ALL)
    with pytest.raises(PlanRejected):
        s.run(plan)
    with pytest.raises(SessionError):
        s.list_databases()
    assert len(rig.drivers) == 1


def test_perdida_cierra_tambien_el_ultimo_resultado_abierto():
    rig, s = go(lost_on=["SELECT 3"])
    finish(s.run(s.plan("SELECT 1; SELECT 3", Scope.ALL)))
    assert all(f.result.closed for f in rig.of(StatementFinished) if f.result)
    rig2, s2 = go()
    finish(s2.run(s2.plan("SELECT 1", Scope.ALL)))
    result = rig2.of(StatementFinished)[0].result
    assert not result.closed
    rig2.driver.lost = True
    with pytest.raises(ConnectionLost):
        rig2.driver.begin()
    s2._mark_lost("simulada")
    assert result.closed


def test_perdida_en_rollback_no_intenta_rollback():
    rig, s = go(lost_on=["SELECT 2"])
    finish(s.run(s.plan("SELECT 1; SELECT 2", Scope.ALL), on_failure=OnFailure.ROLLBACK))
    assert "rollback" not in rig.driver.calls and s.state is SessionState.LOST


def test_reconnect_reabre_tunel_y_driver_con_el_mismo_secreto():
    store = FakeStore({"tdb/dev-db": PASSWORD})
    rig = Rig(driver_kwargs={"lost_on": ["SELECT 2"]})
    s = rig.open(store=store)
    finish(s.run(s.plan("SELECT 1; SELECT 2", Scope.ALL)))
    old_result = rig.of(StatementFinished)[0].result
    asked = list(store.requested)
    rig.driver_kwargs = {}
    s.reconnect()
    assert s.state is SessionState.READY
    assert len(rig.drivers) == 2 and rig.drivers[0].closed and rig.tunnels[0].closed
    assert store.requested == asked
    assert rig.driver_calls[1]["password"] == PASSWORD
    assert rig.driver_calls[1]["endpoint"] == ("127.0.0.1", 40001)
    states = [e.state for e in rig.events if isinstance(e, StateChanged)]
    assert states[-3:] == [SessionState.LOST, SessionState.CONNECTING, SessionState.READY]
    assert old_result.closed
    with pytest.raises(SessionError, match="reconect"):
        old_result.fetch(1)
    done = finish(s.run(s.plan("SELECT 7", Scope.ALL)))
    assert done.status is RunStatus.COMPLETED and rig.drivers[1].executed == ["SELECT 7"]


def test_reconnect_fallido_deja_lost_y_se_puede_reintentar():
    rig, s = go()
    rig.driver_fail.append(connect_error())
    with pytest.raises(ConnectFailed):
        s.reconnect()
    assert s.state is SessionState.LOST
    s.reconnect()
    assert s.state is SessionState.READY


def test_reconnect_en_ready_y_estados_invalidos():
    rig, s = go(block_on=["SELECT 2"])
    s.reconnect()
    assert s.state is SessionState.READY and len(rig.drivers) == 2
    handle = s.run(s.plan("SELECT 2", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    with pytest.raises(SessionBusy):
        s.reconnect()
    handle.cancel()
    finish(handle)
    s.close()
    with pytest.raises(SessionClosed):
        s.reconnect()


def test_operaciones_del_driver_y_transacciones():
    rig, s = go()
    assert s.list_databases() == ["a", "b"]
    assert s.list_tables("a") == ["t1"] and s.describe("t1", "a") == [Column("id", "int")]
    s.use_database("b")
    assert not s.in_transaction
    s.begin()
    assert s.in_transaction
    s.rollback()
    s.begin()
    s.commit()
    assert rig.driver.calls == [
        "list_databases",
        "list_tables:a",
        "describe:t1:a",
        "use:b",
        "begin",
        "rollback",
        "begin",
        "commit",
    ]


def test_operaciones_con_ejecucion_en_curso_son_busy():
    rig, s = go(block_on=["SELECT 2"])
    handle = s.run(s.plan("SELECT 2", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    for op in (s.list_databases, s.begin, s.commit, s.rollback, lambda: s.use_database("x")):
        with pytest.raises(SessionBusy):
            op()
    handle.cancel()
    finish(handle)


def test_operacion_en_curso_bloquea_run_con_busy():
    rig, s = go()
    plan = s.plan("SELECT 1", Scope.ALL)
    gate = threading.Event()
    inside = threading.Event()

    def slow(_):
        inside.set()
        gate.wait(1.5)
        return []

    t = threading.Thread(target=lambda: s._op(slow))
    t.start()
    assert inside.wait(1.5)
    with pytest.raises(SessionBusy):
        s.run(plan)
    gate.set()
    t.join(1.5)
    finish(s.run(plan))


def test_perdida_durante_operacion_marca_lost():
    rig, s = go()
    rig.driver.list_databases = lambda: (_ for _ in ()).throw(ConnectionLost("caído"))
    with pytest.raises(ConnectionLost):
        s.list_databases()
    assert s.state is SessionState.LOST


def test_close_idempotente_cierra_todo_y_borra_secretos():
    rig, s = go()
    s.close()
    s.close()
    assert s.state is SessionState.CLOSED
    assert rig.driver.closed and rig.tunnels[0].closed
    assert rig.order == ["tunnel.open", "driver.open", "tunnel.close"]
    assert rig.driver.calls.count("close") == 1
    assert [e.state for e in rig.events if isinstance(e, StateChanged)].count(
        SessionState.CLOSED
    ) == 1
    assert s._password is None and s._passphrase is None
    assert s._driver is None and s._tunnel is None


def test_tras_close_todo_lanza_sessionclosed():
    rig, s = go()
    plan = s.plan("SELECT 1", Scope.ALL)
    finish(s.run(plan))
    result = rig.of(StatementFinished)[0].result
    assert not result.closed
    s.close()
    assert result.closed
    for op in (
        lambda: s.run(plan),
        lambda: s.plan("SELECT 1", Scope.ALL),
        s.list_databases,
        s.begin,
        s.reconnect,
        lambda: result.fetch(1),
    ):
        with pytest.raises(SessionClosed):
            op()
    assert not s.in_transaction


def test_close_durante_ejecucion_cancela_y_espera():
    rig, s = go(block_on=["SELECT 2"])
    handle = s.run(s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    s.close()
    done = finish(handle)
    assert done.status is RunStatus.CANCELLED and rig.driver.closed
    assert s.state is SessionState.CLOSED
    assert rig.driver.executed == ["SELECT 1", "SELECT 2"]


def test_close_desde_el_consumidor_de_eventos_no_se_bloquea():
    rig = Rig()
    s = rig.open()
    s._sink = lambda e: s.close() if isinstance(e, RunFinished) else None
    handle = s.run(s.plan("SELECT 1", Scope.ALL))
    assert handle.wait(1.5) is not None
    assert s.state is SessionState.CLOSED and rig.driver.closed


def test_close_durante_reconnect_no_deja_recursos_abiertos():
    rig, s = go()
    release = threading.Event()
    inside = threading.Event()
    original = rig.driver_factory

    def slow_factory(*a, **k):
        inside.set()
        release.wait(1.5)
        return original(*a, **k)

    s._driver_factory = slow_factory
    errors = []

    def reconnect():
        try:
            s.reconnect()
        except SessionClosed as exc:
            errors.append(exc)

    t = threading.Thread(target=reconnect)
    t.start()
    assert inside.wait(1.5)
    s.close()
    release.set()
    t.join(1.5)
    assert errors and all(d.closed for d in rig.drivers) and all(x.closed for x in rig.tunnels)


def test_run_concurrente_solo_uno_gana():
    rig, s = go(block_on=["SELECT 2"])
    plan = s.plan("SELECT 2", Scope.ALL)
    barrier = threading.Barrier(8)
    outcomes = []

    def attempt():
        barrier.wait(1.5)
        try:
            outcomes.append(s.run(plan))
        except SessionBusy as exc:
            outcomes.append(exc)

    threads = [threading.Thread(target=attempt) for _ in range(8)]
    [t.start() for t in threads]
    [t.join(1.5) for t in threads]
    handles = [o for o in outcomes if not isinstance(o, SessionBusy)]
    assert len(handles) == 1 and len(outcomes) == 8
    handles[0].cancel()
    finish(handles[0])
    assert rig.driver.executed == ["SELECT 2"]


def _timed(fn):
    t0 = time.perf_counter()
    fn()
    return (time.perf_counter() - t0) * 1000


def test_el_hilo_consumidor_no_se_bloquea_mientras_el_driver_ejecuta():
    rig, s = go(block_on=["SELECT 2"])
    handle = s.run(s.plan("SELECT 1; SELECT 2", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    calls = [
        lambda: s.state,
        lambda: s.in_transaction,
        lambda: s.read_only,
        lambda: handle.done,
        lambda: s.plan("SELECT 9", Scope.ALL),
        lambda: s.cancel() if False else None,
    ]
    assert max(_timed(c) for c in calls) < 50
    assert _timed(handle.cancel) < 50
    finish(handle)

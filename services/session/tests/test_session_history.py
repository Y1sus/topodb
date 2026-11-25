# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del registro en el historial: una entrada por sentencia e intento, orden y campos.
# ruff: noqa: S105, S106
from datetime import UTC, datetime, timedelta, timezone

import pytest
from phase5_fakes import Recorder, Rig5
from session_fakes import PASSWORD, POLICY_OPEN, POLICY_RO, POLICY_STRICT
from tdb_contracts import Action, HistoryEntry, HistoryOutcome, Risk, StatementKind
from tdb_session import (
    Confirmation,
    HistoryFailed,
    OnFailure,
    PlanRejected,
    RunStatus,
    Scope,
    SessionClosed,
    SessionState,
)
from tdb_session._history import NOT_RUN


def setup(policy=POLICY_OPEN, recorder="new", **driver_kwargs):
    rec = Recorder() if recorder == "new" else recorder
    rig = Rig5(driver_kwargs=driver_kwargs)
    return rig, rec, rig.open(policy=policy, recorder=rec)


def finish(handle):
    result = handle.wait(1.5)
    assert result is not None
    return result


def test_script_completo_una_entrada_por_sentencia_en_orden_con_todos_los_campos():
    rig, rec, s = setup()
    plan = s.plan("SELECT 1; UPDATE t SET a=1 WHERE id=1; SELECT 3", Scope.ALL)
    assert rec.entries == []
    finish(s.run(plan))
    assert rec.texts() == [st.text for st in plan.statements] == rig.driver.executed
    assert rec.outcomes() == ["completed"] * 3
    first, second, _ = rec.entries
    assert (first.connection_id, first.environment) == ("dev-db", "develop")
    assert (first.kind, second.kind) == (StatementKind.SELECT, StatementKind.UPDATE)
    assert second.tables == ("t",) and second.rows_affected == 1
    assert first.rows_affected is None and first.elapsed is not None
    assert all(
        e.action is Action.ALLOW and not e.confirmed and e.error is None for e in rec.entries
    )
    for e in rec.entries:
        assert HistoryEntry.from_dict(e.to_dict()) == e


def test_ts_es_utc_con_z_y_usa_el_reloj_inyectado():
    ticks = iter(
        [
            datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo=UTC),
            datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(hours=-6))),
            datetime(2026, 1, 2, 3, 4, 5),
        ]
    )
    rec = Recorder()
    s = Rig5().open(recorder=rec, clock=lambda: next(ticks))
    finish(s.run(s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL)))
    assert [e.ts for e in rec.entries] == [
        "2026-01-02T03:04:05.000006Z",
        "2026-01-02T09:04:05.000000Z",
        "2026-01-02T03:04:05.000000Z",
    ]


def test_ts_por_defecto_es_valido():
    rig, rec, s = setup()
    finish(s.run(s.plan("SELECT 1", Scope.ALL)))
    assert HistoryEntry.from_dict(rec.entries[0].to_dict()).ts.endswith("Z")


def test_stop_falla_la_sentencia_y_el_resto_queda_cancelado_sin_duplicar():
    rig, rec, s = setup(fail_on=["UPDATE bad SET a=1 WHERE id=1"])
    plan = s.plan("SELECT 1; UPDATE bad SET a=1 WHERE id=1; SELECT 3; SELECT 4", Scope.ALL)
    done = finish(s.run(plan))
    assert done.status is RunStatus.FAILED
    assert rec.outcomes() == ["completed", "failed", "cancelled", "cancelled"]
    assert rec.texts() == [st.text for st in plan.statements]
    assert rec.entries[1].error and "UPDATE bad SET a=1 WHERE id=1" in rec.entries[1].error
    assert rec.entries[2].error == NOT_RUN and rec.entries[3].rows_affected is None
    assert rig.driver.executed == ["SELECT 1", "UPDATE bad SET a=1 WHERE id=1"]


def test_continue_registra_cada_resultado():
    rig, rec, s = setup(fail_on=["UPDATE bad SET a=1 WHERE id=1"])
    finish(
        s.run(
            s.plan("SELECT 1; UPDATE bad SET a=1 WHERE id=1; SELECT 3", Scope.ALL),
            on_failure=OnFailure.CONTINUE,
        )
    )
    assert rec.outcomes() == ["completed", "failed", "completed"]


def test_rollback_falla_y_las_restantes_quedan_canceladas():
    rig, rec, s = setup(fail_on=["UPDATE bad SET a=1 WHERE id=1"])
    finish(
        s.run(
            s.plan("SELECT 1; UPDATE bad SET a=1 WHERE id=1; SELECT 3", Scope.ALL),
            on_failure=OnFailure.ROLLBACK,
        )
    )
    assert rec.outcomes() == ["completed", "failed", "cancelled"]
    assert "rollback" in rig.driver.calls


def test_cancelar_en_curso_registra_cancelled_y_las_restantes_tambien():
    rig, rec, s = setup(block_on=["SELECT 2"])
    handle = s.run(s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    handle.cancel()
    assert finish(handle).status is RunStatus.CANCELLED
    assert rec.outcomes() == ["completed", "cancelled", "cancelled"]
    assert rec.entries[2].error == NOT_RUN and len(rec.entries) == 3


def test_conexion_perdida_registra_failed_y_cancela_el_resto():
    rig, rec, s = setup(lost_on=["SELECT 2"])
    finish(s.run(s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL)))
    assert rec.outcomes() == ["completed", "failed", "cancelled"]


def test_error_del_servidor_no_filtra_la_contrasena():
    rig, rec, s = setup(leak_on=["SELECT 2"])
    finish(s.run(s.plan("SELECT 1; SELECT 2", Scope.ALL)))
    assert PASSWORD not in repr(rec.entries) and "***" in rec.entries[1].error


def test_plan_bloqueado_se_registra_en_plan_y_una_sola_vez():
    rig, rec, s = setup(POLICY_STRICT)
    plan = s.plan("SELECT 1; DROP TABLE x", Scope.ALL)
    assert plan.blocked
    assert rec.outcomes() == ["blocked", "blocked"]
    assert [e.action for e in rec.entries] == [Action.ALLOW, Action.BLOCK]
    assert Risk.DROP in rec.entries[1].risks and rec.entries[1].text == "DROP TABLE x"
    for _ in range(3):
        with pytest.raises(PlanRejected):
            s.run(plan)
    assert len(rec.entries) == 2 and rig.driver.executed == []


def test_bloqueo_por_reevaluacion_se_registra_una_vez():
    rig, rec, s = setup()
    plan = s.plan("UPDATE t SET a=1 WHERE id=1", Scope.ALL)
    assert rec.entries == []
    s.policy = POLICY_RO
    for _ in range(2):
        with pytest.raises(PlanRejected):
            s.run(plan)
    assert rec.outcomes() == ["blocked"] and rec.entries[0].action is Action.BLOCK
    assert rig.driver.executed == []


def test_plan_no_bloqueado_sin_ejecutar_no_registra():
    rig, rec, s = setup(POLICY_STRICT)
    s.plan("SELECT 1", Scope.ALL)
    s.plan("TRUNCATE t", Scope.ALL)
    s.plan("", Scope.ALL)
    assert rec.entries == []


def test_rechazos_sin_bloqueo_no_registran():
    rig, rec, s = setup(POLICY_STRICT)
    plan = s.plan("TRUNCATE t", Scope.ALL)
    with pytest.raises(PlanRejected):
        s.run(plan)
    with pytest.raises(PlanRejected):
        s.run(plan, Confirmation(plan.plan_id + 5))
    assert rec.entries == []


def test_declined_registra_cada_intento_con_la_accion_del_guard():
    rig, rec, s = setup(POLICY_STRICT)
    plan = s.plan("SELECT 1; TRUNCATE t", Scope.ALL)
    s.record_declined(plan)
    assert rec.outcomes() == ["declined", "declined"]
    assert [e.action for e in rec.entries] == [Action.ALLOW, Action.CONFIRM]
    assert not any(e.confirmed for e in rec.entries)
    s.record_declined(plan)
    assert len(rec.entries) == 4 and rig.driver.executed == []


def test_declined_de_plan_ajeno_viejo_o_cerrado_y_noop_si_vacio_o_bloqueado():
    rig, rec, s = setup(POLICY_STRICT)
    old = s.plan("TRUNCATE t", Scope.ALL)
    s.plan("DROP TABLE x", Scope.ALL)
    n = len(rec.entries)
    with pytest.raises(PlanRejected):
        s.record_declined(old)
    s.record_declined(s.plan("DROP TABLE y", Scope.ALL))
    s.record_declined(s.plan("", Scope.ALL))
    assert rec.outcomes()[n:] == ["blocked"]
    s.close()
    with pytest.raises(SessionClosed):
        s.record_declined(old)


def test_confirmado_marca_confirmed_y_conserva_la_accion():
    rig, rec, s = setup(POLICY_STRICT)
    plan = s.plan("SELECT 1; DELETE FROM t", Scope.ALL)
    assert plan.action is Action.CONFIRM_TYPING_NAME
    finish(s.run(plan, Confirmation(plan.plan_id, plan.confirm_text)))
    assert [e.action for e in rec.entries] == [Action.ALLOW, Action.CONFIRM_TYPING_NAME]
    assert all(e.confirmed for e in rec.entries) and rec.outcomes() == ["completed"] * 2


@pytest.mark.parametrize("exc", [OSError("disco lleno"), RuntimeError(PASSWORD), KeyError("x")])
def test_recorder_que_lanza_no_interrumpe_y_emite_history_failed(exc):
    rec = Recorder(raises=exc)
    rig = Rig5()
    s = rig.open(policy=POLICY_STRICT, recorder=rec)
    plan = s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL)
    done = finish(s.run(plan))
    assert done.status is RunStatus.COMPLETED and rig.driver.executed == [
        "SELECT 1",
        "SELECT 2",
        "SELECT 3",
    ]
    failed = rig.of(HistoryFailed)
    assert len(failed) == 3 and rec.calls == 3
    assert all("SELECT" not in f.reason and PASSWORD not in f.reason for f in failed)
    assert type(exc).__name__ in failed[0].reason


def test_recorder_que_lanza_en_plan_bloqueado_devuelve_el_plan():
    rec = Recorder(raises=OSError("x"))
    rig = Rig5()
    s = rig.open(policy=POLICY_STRICT, recorder=rec)
    plan = s.plan("DROP TABLE x", Scope.ALL)
    assert plan.blocked and len(rig.of(HistoryFailed)) == 1


def test_sin_recorder_no_registra_ni_emite_nada():
    rig = Rig5()
    s = rig.open(policy=POLICY_STRICT)
    plan = s.plan("DROP TABLE x", Scope.ALL)
    s.record_declined(s.plan("TRUNCATE t", Scope.ALL))
    finish(s.run(s.plan("SELECT 1", Scope.ALL)))
    assert not rig.of(HistoryFailed) and plan.blocked


def test_history_failed_llega_antes_de_run_finished():
    rec = Recorder(raises=OSError("x"))
    rig = Rig5()
    s = rig.open(recorder=rec)
    finish(s.run(s.plan("SELECT 1", Scope.ALL)))
    kinds = [type(e).__name__ for e in rig.events]
    assert kinds.index("HistoryFailed") < kinds.index("RunFinished")


def test_texto_con_secreto_va_tal_cual_al_recorder_y_la_contrasena_no_aparece_en_eventos():
    rig, rec, s = setup()
    finish(s.run(s.plan("SELECT 1", Scope.ALL)))
    assert PASSWORD not in repr(rig.events) and PASSWORD not in repr(rec.entries)


def test_con_historystore_real(tmp_path):
    from tdb_history import HistoryStore

    store = HistoryStore(tmp_path / "h.db")
    rig = Rig5()
    s = rig.open(policy=POLICY_STRICT, recorder=store.record)
    finish(s.run(s.plan("SELECT 1; UPDATE t SET a=1 WHERE id=1", Scope.ALL)))
    s.plan("DROP TABLE x", Scope.ALL)
    found = store.search(connection_id="dev-db", limit=10)
    assert sorted(e.outcome.value for e in found) == ["blocked", "completed", "completed"]
    assert not rig.of(HistoryFailed)
    store.close()
    assert PASSWORD.encode() not in (tmp_path / "h.db").read_bytes()
    assert {e.outcome for e in found} >= {HistoryOutcome.BLOCKED}


# ---- statements(): solo selección, sin efectos en el historial ----

_BLOQUEADA = "UPDATE t SET a=1 WHERE id=1"


def test_statements_con_sentencia_bloqueada_no_registra_nada_y_plan_si():
    rig, rec, s = setup(policy=POLICY_RO)
    got = s.statements(f"SELECT 1; {_BLOQUEADA}", Scope.ALL)
    assert [x.text for x in got] == ["SELECT 1", _BLOQUEADA]
    assert rec.entries == [] and rec.calls == 0
    plan = s.plan(f"SELECT 1; {_BLOQUEADA}", Scope.ALL)
    assert plan.blocked and plan.statements == got
    assert rec.outcomes() == ["blocked", "blocked"]


def test_statements_no_crea_plan_ni_consume_ids_ni_reemplaza_el_ultimo():
    rig, rec, s = setup()
    first = s.plan("SELECT 1", Scope.ALL)
    s.statements("SELECT 2", Scope.ALL)
    s.statements("SELECT 3", Scope.CURSOR, cursor=2)
    assert s.plan("SELECT 1", Scope.ALL).plan_id == first.plan_id + 1
    stale = s.plan("SELECT 4", Scope.ALL)
    s.statements("SELECT 5")
    finish(s.run(stale))
    assert rig.driver.executed == ["SELECT 4"]


@pytest.mark.parametrize("scope", list(Scope))
def test_statements_igual_a_plan_en_cada_alcance(scope):
    rig, rec, s = setup()
    script = "SELECT 1; SELECT 2;\nSELECT 3"
    kw = {"start": 3, "end": 20, "cursor": 11}
    assert s.statements(script, scope, **kw) == s.plan(script, scope, **kw).statements


def test_statements_valida_rangos_y_tipo_como_plan():
    _, _, s = setup()
    with pytest.raises(ValueError):
        s.statements("SELECT 1", Scope.SELECTION, start=5, end=2)
    with pytest.raises(ValueError):
        s.statements("SELECT 1", Scope.CURSOR, cursor=99)
    with pytest.raises(TypeError):
        s.statements(None)  # type: ignore[arg-type]


def test_statements_no_requiere_ready_pero_falla_si_esta_cerrada():
    rig, rec, s = setup()
    s._state = SessionState.RUNNING
    assert s.statements("SELECT 1")
    s._state = SessionState.LOST
    assert s.statements("SELECT 1")
    s._state = SessionState.READY
    s.close()
    with pytest.raises(SessionClosed):
        s.statements("SELECT 1")

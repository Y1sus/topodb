# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de run(): guardia, confirmaciones, texto exacto, eventos, políticas de fallo y resultados.
# ruff: noqa: S105, S106
from dataclasses import replace

import pytest
from session_fakes import (
    PASSWORD,
    POLICY_OPEN,
    POLICY_RO,
    POLICY_STRICT,
    FakeStore,
    Rig,
    connection,
)
from tdb_contracts import Action, Risk
from tdb_session import (
    Confirmation,
    OnFailure,
    PlanRejected,
    RunFinished,
    RunStatus,
    Scope,
    SessionBusy,
    SessionClosed,
    SessionState,
    StateChanged,
    StatementFinished,
    StatementStarted,
)


def go(rig_kwargs=None, **open_kw):
    rig = Rig(driver_kwargs=rig_kwargs or {})
    return rig, rig.open(**open_kw)


def finish(handle):
    result = handle.wait(1.5)
    assert result is not None, "la ejecución no terminó"
    return result


def test_texto_exacto_llega_al_driver_y_en_orden():
    rig, s = go()
    script = "  SELECT 1 /* c */ ;\n\n\tUPDATE   t SET a=1 WHERE id=2 ;\n-- fin\nSELECT 'x;y'  "
    plan = s.plan(script, Scope.ALL)
    finish(s.run(plan))
    assert rig.driver.executed == [st.text for st in plan.statements]
    for text, st in zip(rig.driver.executed, plan.statements, strict=True):
        assert text == script[st.start : st.end]


def test_eventos_en_orden_y_reporte_por_sentencia():
    rig, s = go()
    plan = s.plan("SELECT 1; UPDATE t SET a=1 WHERE id=1; SELECT 3", Scope.ALL)
    done = finish(s.run(plan))
    kinds = [type(e).__name__ for e in rig.events]
    assert kinds[-9:] == [
        "StateChanged",
        "StatementStarted",
        "StatementFinished",
        "StatementStarted",
        "StatementFinished",
        "StatementStarted",
        "StatementFinished",
        "StateChanged",
        "RunFinished",
    ]
    assert rig.events[-2] == StateChanged(SessionState.READY)
    started = rig.of(StatementStarted)
    assert [(e.index, e.total) for e in started] == [(0, 3), (1, 3), (2, 3)]
    assert done.status is RunStatus.COMPLETED and len(done.reports) == 3
    assert rig.of(RunFinished) == [done]
    sel, upd, _ = done.reports
    assert sel.rows_affected is None and sel.error is None
    assert upd.rows_affected == 1
    assert all(r.elapsed >= 0 for r in done.reports)
    assert [r.statement for r in done.reports] == list(plan.statements)
    assert s.state is SessionState.READY


def test_resultado_solo_con_columnas_y_solo_el_ultimo_queda_abierto():
    rig, s = go()
    plan = s.plan("SELECT 1; SELECT 2; UPDATE t SET a=1 WHERE id=1; SELECT 4", Scope.ALL)
    finish(s.run(plan))
    fins = rig.of(StatementFinished)
    assert [f.result is not None for f in fins] == [True, True, False, True]
    assert [f.result.closed for f in fins if f.result] == [True, True, False]
    last = fins[-1].result
    assert last.columns[0].name == "n" and last.fetch(2).rows == ((0,), (1,))
    last.close()
    assert last.closed


def test_commit_de_rollback_cierra_el_ultimo_resultado_y_fetch_falla_claro():
    rig, s = go()
    plan = s.plan("SELECT 1", Scope.ALL)
    finish(s.run(plan, on_failure=OnFailure.ROLLBACK))
    result = rig.of(StatementFinished)[0].result
    assert result.closed
    with pytest.raises(Exception, match="cerrado"):
        result.fetch(1)


def test_bloqueado_nunca_llega_al_driver():
    rig, s = go(policy=POLICY_STRICT)
    plan = s.plan("SELECT 1; DROP TABLE t", Scope.ALL)
    assert plan.blocked
    for confirmation in (None, Confirmation(plan.plan_id, "develop")):
        with pytest.raises(PlanRejected):
            s.run(plan, confirmation)
    assert rig.driver.executed == [] and s.state is SessionState.READY


def test_plan_vacio_se_rechaza():
    rig, s = go()
    with pytest.raises(PlanRejected):
        s.run(s.plan("", Scope.ALL))
    assert rig.driver.executed == []


def test_confirm_exige_confirmacion_del_mismo_plan():
    rig, s = go(policy=POLICY_STRICT)
    plan = s.plan("TRUNCATE TABLE t", Scope.ALL)
    assert plan.action is Action.CONFIRM
    for bad in (None, Confirmation(plan.plan_id + 1), Confirmation(0, "develop"), "si", True):
        with pytest.raises(PlanRejected):
            s.run(plan, bad)  # type: ignore[arg-type]
    assert rig.driver.executed == []
    finish(s.run(plan, Confirmation(plan.plan_id)))
    assert rig.driver.executed == ["TRUNCATE TABLE t"]


@pytest.mark.parametrize(
    "typed", [None, "", "Develop", "DEVELOP", " develop", "develop ", "develop\n", "devel0p", "dev"]
)
def test_typing_name_exige_texto_exacto_sin_normalizar(typed):
    rig, s = go(policy=POLICY_STRICT)
    plan = s.plan("DELETE FROM t", Scope.ALL)
    assert plan.action is Action.CONFIRM_TYPING_NAME
    with pytest.raises(PlanRejected):
        s.run(plan, Confirmation(plan.plan_id, typed))
    assert rig.driver.executed == []


def test_typing_name_exacto_ejecuta():
    rig, s = go(policy=POLICY_STRICT)
    plan = s.plan("DELETE FROM t", Scope.ALL)
    finish(s.run(plan, Confirmation(plan.plan_id, "develop")))
    assert rig.driver.executed == ["DELETE FROM t"]


def test_plan_viejo_ajeno_o_falsificado_se_rechaza():
    rig, s = go()
    old = s.plan("SELECT 1", Scope.ALL)
    new = s.plan("SELECT 2", Scope.ALL)
    with pytest.raises(PlanRejected):
        s.run(old)
    rig2, other = go()
    other.plan("SELECT 1", Scope.ALL)
    foreign = other.plan("SELECT 2", Scope.ALL)
    assert foreign.plan_id == new.plan_id and foreign == new
    with pytest.raises(PlanRejected):
        s.run(foreign)
    evil = replace(new.statements[0], text="DROP TABLE t")
    forged = replace(new, statements=(evil,))
    with pytest.raises(PlanRejected):
        s.run(forged)
    assert rig.driver.executed == [] and rig2.driver.executed == []
    finish(s.run(new))
    assert rig.driver.executed == ["SELECT 2"]


def test_decision_falsificada_se_rechaza():
    rig, s = go()
    plan = s.plan("DELETE FROM t", Scope.ALL)
    forged = replace(plan, decision=replace(plan.decision, action=Action.ALLOW, decisions=()))
    with pytest.raises(PlanRejected):
        s.run(forged)
    assert rig.driver.executed == []


def test_reevaluacion_rechaza_si_la_politica_se_volvio_mas_estricta():
    rig, s = go()
    plan = s.plan("UPDATE t SET a=1 WHERE id=1", Scope.ALL)
    assert plan.action is Action.ALLOW
    s.policy = POLICY_RO
    with pytest.raises(PlanRejected):
        s.run(plan)
    s.policy = POLICY_OPEN
    plan = s.plan("DELETE FROM t", Scope.ALL)
    assert plan.action is Action.CONFIRM
    s.policy = replace(
        POLICY_OPEN, rules=((Risk.DELETE_WITHOUT_WHERE, Action.CONFIRM_TYPING_NAME),)
    )
    with pytest.raises(PlanRejected):
        s.run(plan, Confirmation(plan.plan_id, "develop"))
    assert rig.driver.executed == []


def test_reevaluacion_con_politica_de_otro_nombre_se_rechaza():
    rig, s = go()
    plan = s.plan("SELECT 1", Scope.ALL)
    s.policy = replace(POLICY_OPEN, name="otra")
    with pytest.raises(PlanRejected):
        s.run(plan)
    assert rig.driver.executed == []


def test_sesion_ocupada_perdida_y_cerrada():
    rig, s = go({"block_on": ["SELECT 2"]})
    plan = s.plan("SELECT 2", Scope.ALL)
    handle = s.run(plan)
    assert rig.driver.entered.wait(1.5)
    assert s.state is SessionState.RUNNING
    with pytest.raises(SessionBusy):
        s.run(plan)
    handle.cancel()
    finish(handle)
    s.close()
    with pytest.raises(SessionClosed):
        s.run(plan)


def test_politica_stop_para_en_la_primera_falla():
    rig, s = go({"fail_on": ["SELECT 2"]})
    plan = s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL)
    done = finish(s.run(plan, on_failure=OnFailure.STOP))
    assert rig.driver.executed == ["SELECT 1", "SELECT 2"]
    assert done.status is RunStatus.FAILED and len(done.reports) == 2
    assert done.reports[1].error and "error simulado" in done.reports[1].error
    assert "2 de 3" in done.message
    assert rig.driver.calls == []
    assert s.state is SessionState.READY


def test_politica_continue_sigue_y_reporta_todas():
    rig, s = go({"fail_on": ["SELECT 2", "SELECT 4"]})
    plan = s.plan("SELECT 1; SELECT 2; SELECT 3; SELECT 4; SELECT 5", Scope.ALL)
    done = finish(s.run(plan, on_failure=OnFailure.CONTINUE))
    assert rig.driver.executed == [f"SELECT {i}" for i in range(1, 6)]
    assert [r.error is not None for r in done.reports] == [False, True, False, True, False]
    assert done.status is RunStatus.FAILED and "2 de 5" in done.message


def test_continue_sin_fallas_completa():
    rig, s = go()
    done = finish(s.run(s.plan("SELECT 1; SELECT 2", Scope.ALL), on_failure=OnFailure.CONTINUE))
    assert done.status is RunStatus.COMPLETED and done.message == ""


def test_rollback_sin_transaccion_hace_begin_y_commit_al_terminar_bien():
    rig, s = go()
    plan = s.plan("UPDATE t SET a=1 WHERE id=1; UPDATE t SET a=2 WHERE id=1", Scope.ALL)
    done = finish(s.run(plan, on_failure=OnFailure.ROLLBACK))
    assert done.status is RunStatus.COMPLETED
    assert rig.driver.calls == ["begin", "commit"]
    assert not s.in_transaction


def test_rollback_ante_falla_hace_rollback_y_no_sigue():
    rig, s = go({"fail_on": ["SELECT 2"]})
    plan = s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL)
    done = finish(s.run(plan, on_failure=OnFailure.ROLLBACK))
    assert rig.driver.executed == ["SELECT 1", "SELECT 2"]
    assert rig.driver.calls == ["begin", "rollback"]
    assert done.status is RunStatus.FAILED and "rollback" in done.message


def test_rollback_con_transaccion_del_usuario_no_la_toca_si_todo_sale_bien():
    rig, s = go()
    s.begin()
    plan = s.plan("SELECT 1; SELECT 2", Scope.ALL)
    done = finish(s.run(plan, on_failure=OnFailure.ROLLBACK))
    assert done.status is RunStatus.COMPLETED
    assert rig.driver.calls == ["begin"] and s.in_transaction


def test_rollback_con_transaccion_del_usuario_hace_rollback_ante_falla():
    rig, s = go({"fail_on": ["SELECT 2"]})
    s.begin()
    done = finish(s.run(s.plan("SELECT 1; SELECT 2", Scope.ALL), on_failure=OnFailure.ROLLBACK))
    assert done.status is RunStatus.FAILED
    assert rig.driver.calls == ["begin", "rollback"] and not s.in_transaction


def test_stop_y_continue_no_tocan_la_transaccion():
    rig, s = go()
    finish(s.run(s.plan("SELECT 1", Scope.ALL), on_failure=OnFailure.STOP))
    finish(s.run(s.plan("SELECT 1", Scope.ALL), on_failure=OnFailure.CONTINUE))
    assert rig.driver.calls == []


def test_rollback_falla_el_begin_no_ejecuta_nada():
    rig, s = go({"fail_begin": True})
    done = finish(s.run(s.plan("SELECT 1", Scope.ALL), on_failure=OnFailure.ROLLBACK))
    assert done.status is RunStatus.FAILED and rig.driver.executed == []
    assert "transacción" in done.message


def test_rollback_falla_el_commit_hace_rollback_y_reporta_fallo():
    rig, s = go({"fail_commit": True})
    done = finish(s.run(s.plan("SELECT 1", Scope.ALL), on_failure=OnFailure.ROLLBACK))
    assert done.status is RunStatus.FAILED and "commit" in done.message
    assert rig.driver.calls == ["begin", "commit", "rollback"]


def test_errores_nunca_incluyen_la_contrasena():
    rig, s = go({"leak_on": ["SELECT 2"]})
    done = finish(s.run(s.plan("SELECT 1; SELECT 2", Scope.ALL)))
    blob = repr(done) + repr(rig.events)
    assert PASSWORD not in blob and "***" in blob


def test_excepcion_inesperada_del_driver_es_una_falla_normal():
    def boom(text):
        if text == "SELECT 2":
            raise RuntimeError("bug del driver")

    rig, s = go({"on_execute": boom})
    done = finish(s.run(s.plan("SELECT 1; SELECT 2; SELECT 3", Scope.ALL)))
    assert done.status is RunStatus.FAILED and "RuntimeError" in done.reports[1].error
    assert s.state is SessionState.READY


def test_consumidor_de_eventos_que_falla_no_rompe_la_ejecucion():
    rig = Rig()
    s = rig.open()
    s._sink = lambda e: 1 / 0
    done = finish(s.run(s.plan("SELECT 1; SELECT 2", Scope.ALL)))
    assert done.status is RunStatus.COMPLETED and s.state is SessionState.READY


def test_segunda_ejecucion_tras_la_primera_y_mismo_plan_reutilizable():
    rig, s = go()
    plan = s.plan("SELECT 1", Scope.ALL)
    finish(s.run(plan))
    finish(s.run(plan))
    assert rig.driver.executed == ["SELECT 1", "SELECT 1"]
    assert [e.run_id for e in rig.of(RunFinished)] == [1, 2]


def test_sin_secreto_en_el_almacen_default_no_se_usa_el_keyring_real():
    rig = Rig()
    rig.open(connection(tunnel="none"), store=FakeStore({"tdb/dev-db": PASSWORD}))
    assert rig.driver_calls[0]["password"] == PASSWORD


def test_advertencias_y_filas_llegan_al_reporte_redactadas_y_acotadas():
    leaked = f"Warning 1265: truncado con {PASSWORD}\nsegunda línea " + "x" * 300
    text = "UPDATE t SET a=1 WHERE id=1"
    rig, s = go({"warnings_on": {text: (leaked, *("w",) * 40)}})
    done = finish(s.run(s.plan(f"SELECT 1; {text}", Scope.ALL)))
    first, second = done.reports
    assert first.warnings == () and second.rows_affected == 1
    assert len(second.warnings) == 20
    assert PASSWORD not in second.warnings[0] and "\n" not in second.warnings[0]
    assert len(second.warnings[0]) <= 200
    finished = [e for e in rig.events if isinstance(e, StatementFinished)]
    assert finished[1].report.warnings == second.warnings

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de las cadenas PREPARE en la sesión: alcances, guard de producción y aborto por fallo.
# ruff: noqa: S105, S106, S608
from dataclasses import replace

import pytest
from session_fakes import Rig, connection
from tdb_contracts import Action, HistoryOutcome, Policy, Risk
from tdb_session import Confirmation, OnFailure, PlanRejected, RunStatus, Scope

PRODUCTION = Policy(
    name="dev",
    rules=(
        (Risk.DELETE_WITHOUT_WHERE, Action.BLOCK),
        (Risk.UPDATE_WITHOUT_WHERE, Action.BLOCK),
        (Risk.DROP, Action.BLOCK),
        (Risk.TRUNCATE, Action.BLOCK),
        (Risk.DDL, Action.CONFIRM_TYPING_NAME),
        (Risk.SELECT_WITHOUT_WHERE_OR_LIMIT, Action.CONFIRM),
    ),
)
ADD = "ALTER TABLE demo ADD COLUMN x double(24,8) DEFAULT NULL, ADD INDEX ix_x (x)"


def block(other: str = "DO 1") -> str:
    return (
        "-- agrega la columna si falta\n"
        "SET @c := (SELECT COUNT(*) FROM information_schema.columns WHERE table_name = 'demo');\n"
        f"SET @s := IF(@c = 0, '{ADD}', '{other}');\n"
        "PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;\n"
    )


SCRIPT = block() + block()


def _open(policy=PRODUCTION, **driver):
    rig = Rig(driver_kwargs=driver)
    return rig, rig.open(policy=policy)


def _run(session, plan, **kw):
    done = session.run(plan, Confirmation(plan.plan_id, "develop"), **kw).wait(1.5)
    assert done is not None, "la ejecución no terminó"
    return done


def _texts(script=SCRIPT):
    _, s = _open()
    return [st.text for st in s.plan(script, Scope.ALL).statements]


def test_produccion_pide_confirmar_ddl_y_envia_el_texto_exacto():
    rig, s = _open()
    plan = s.plan(SCRIPT, Scope.ALL)
    assert not plan.blocked and plan.action is Action.CONFIRM_TYPING_NAME
    runs = [i for i, st in enumerate(plan.statements) if st.text == "EXECUTE st"]
    assert [plan.decision.decisions[i].action for i in runs] == [Action.CONFIRM_TYPING_NAME] * 2
    with pytest.raises(PlanRejected):
        s.run(plan)
    assert rig.driver.executed == []
    assert _run(s, plan).status is RunStatus.COMPLETED
    assert rig.driver.executed == [st.text for st in plan.statements]


def test_una_rama_con_drop_bloquea_todo_el_script():
    rig, s = _open()
    plan = s.plan(block("DROP TABLE x"), Scope.ALL)
    assert plan.blocked
    assert Risk.DROP in plan.decision.decisions[3].risks
    with pytest.raises(PlanRejected):
        s.run(plan, Confirmation(plan.plan_id, "develop"))
    assert rig.driver.executed == []


def test_seleccion_del_bloque_completo_se_resuelve_y_con_offsets():
    _, s = _open()
    start = SCRIPT.index(block(), 1)
    plan = s.plan(SCRIPT, Scope.SELECTION, start=start, end=len(SCRIPT))
    assert plan.action is Action.CONFIRM_TYPING_NAME and len(plan.statements) == 5
    assert all(SCRIPT[st.start : st.end] == st.text for st in plan.statements)


@pytest.mark.parametrize("first", ["PREPARE st", "EXECUTE st"])
def test_seleccion_sin_el_origen_sigue_bloqueada(first):
    rig, s = _open()
    plan = s.plan(SCRIPT, Scope.SELECTION, start=SCRIPT.index(first), end=len(block()))
    assert plan.blocked and rig.driver.executed == []


def test_cursor_en_execute_no_hereda_el_prepare_de_arriba():
    rig, s = _open()
    plan = s.plan(SCRIPT, Scope.CURSOR, cursor=SCRIPT.index("EXECUTE st") + 2)
    assert [st.text for st in plan.statements] == ["EXECUTE st"]
    assert plan.blocked and plan.statements[0].risks == (Risk.UNCLASSIFIED,)
    assert rig.driver.executed == []


def test_statements_resuelve_igual_que_plan():
    _, s = _open()
    assert s.statements(SCRIPT) == s.plan(SCRIPT, Scope.ALL).statements


def test_postgres_sigue_bloqueado():
    rig = Rig()
    s = rig.open(replace(connection(engine="postgresql"), environment="develop"), PRODUCTION)
    assert s.plan("PREPARE st AS SELECT 1; EXECUTE st", Scope.ALL).blocked
    assert s.plan("DO $$ BEGIN END $$", Scope.ALL).blocked


@pytest.mark.parametrize(
    "broken",
    [0, 1, 2],
    ids=["set_condicion", "set_sentencia", "prepare"],
)
def test_continuar_no_ejecuta_el_eslabon_que_depende_del_fallido(broken):
    texts = _texts()
    sent: list[str] = []

    def fail(text):
        if len(sent) == broken:
            rig.driver.fail_on.add(text)
        sent.append(text)

    entries = []
    rig = Rig(driver_kwargs={"on_execute": fail})
    s = rig.open(policy=PRODUCTION, recorder=entries.append)
    done = _run(s, s.plan(SCRIPT, Scope.ALL), on_failure=OnFailure.CONTINUE)
    assert rig.driver.executed == texts[: broken + 1]
    assert done.status is RunStatus.FAILED and len(done.reports) == broken + 1
    assert f"la sentencia {broken + 1} de 10 falló y la {broken + 2} depende" in done.message
    assert [e.outcome for e in entries] == [
        *[HistoryOutcome.COMPLETED] * broken,
        HistoryOutcome.FAILED,
        *[HistoryOutcome.CANCELLED] * (9 - broken),
    ]


def test_fallo_del_segundo_prepare_no_reejecuta_la_sentencia_anterior():
    texts = _texts()
    seen: list[str] = []

    def fail(text):
        seen.append(text)
        if len(seen) == 8:
            rig.driver.fail_on.add(text)

    rig = Rig(driver_kwargs={"on_execute": fail})
    s = rig.open(policy=PRODUCTION)
    done = _run(s, s.plan(SCRIPT, Scope.ALL), on_failure=OnFailure.CONTINUE)
    assert rig.driver.executed == texts[:8] and rig.driver.executed.count("EXECUTE st") == 1
    assert "la sentencia 8 de 10 falló y la 9 depende" in done.message


def test_continuar_sigue_si_nada_depende_del_fallo():
    rig, s = _open(fail_on=["EXECUTE st"])
    plan = s.plan(SCRIPT, Scope.ALL)
    done = _run(s, plan, on_failure=OnFailure.CONTINUE)
    assert rig.driver.executed == [st.text for st in plan.statements]
    assert done.message == "2 de 10 sentencias fallaron"


def test_cadena_sin_resolver_confirmada_tambien_aborta():
    script = "SET @s := CONCAT('DO ', '1'); PREPARE st FROM @s; SELECT 1; EXECUTE st; SELECT 2"
    rig, s = _open(Policy(name="dev"), fail_on=["PREPARE st FROM @s"])
    plan = s.plan(script, Scope.ALL)
    assert plan.action is Action.CONFIRM
    done = _run(s, plan, on_failure=OnFailure.CONTINUE)
    assert rig.driver.executed == [st.text for st in plan.statements][:3]
    assert "la sentencia 2 de 5 falló y la 4 depende" in done.message


@pytest.mark.parametrize("mode", [OnFailure.STOP, OnFailure.ROLLBACK])
def test_detener_y_rollback_conservan_su_mensaje(mode):
    rig, s = _open(fail_on=["PREPARE st FROM @s"])
    done = _run(s, s.plan(SCRIPT, Scope.ALL), on_failure=mode)
    assert len(rig.driver.executed) == 3
    assert "la sentencia 3 de 10 falló: " in done.message

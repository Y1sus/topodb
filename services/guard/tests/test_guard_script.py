# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Scripts: se evalúa cada sentencia, la acción es el máximo y vacío permite.
from guard_helpers import LOCAL, PRODUCTION, A, K, R, env_for, stmt
from tdb_contracts import ScriptDecision
from tdb_guard import evaluate, evaluate_script

ENV = env_for(PRODUCTION)


def test_script_vacio_permite_sin_decisiones():
    d = evaluate_script([], ENV, PRODUCTION)
    assert d.action is A.ALLOW and d.decisions == ()


def test_script_mixto_toma_el_maximo_y_conserva_orden():
    ss = [
        stmt(K.SELECT),
        stmt(K.SELECT, R.SELECT_WITHOUT_WHERE_OR_LIMIT),
        stmt(K.DDL, R.DDL),
        stmt(K.INSERT, R.WRITE),
    ]
    d = evaluate_script(ss, ENV, PRODUCTION)
    assert [x.action for x in d.decisions] == [A.ALLOW, A.CONFIRM, A.CONFIRM_TYPING_NAME, A.ALLOW]
    assert d.action is A.CONFIRM_TYPING_NAME


def test_una_bloqueada_al_final_bloquea_todo():
    ss = [stmt(K.SELECT)] * 5 + [stmt(K.DELETE, R.DELETE_WITHOUT_WHERE)]
    assert evaluate_script(ss, ENV, PRODUCTION).action is A.BLOCK


def test_una_bloqueada_al_inicio_no_oculta_las_demas():
    ss = [stmt(K.DELETE, R.DELETE_WITHOUT_WHERE), stmt(K.DDL, R.DDL)]
    d = evaluate_script(ss, ENV, PRODUCTION)
    assert d.action is A.BLOCK and len(d.decisions) == 2
    assert d.decisions[1].action is A.CONFIRM_TYPING_NAME


def test_cada_decision_coincide_con_evaluate():
    ss = [stmt(K.UPDATE, R.UPDATE_WITHOUT_WHERE), stmt(K.OTHER, R.UNCLASSIFIED), stmt(K.SELECT)]
    d = evaluate_script(ss, ENV, PRODUCTION)
    assert d.decisions == tuple(evaluate(s, ENV, PRODUCTION) for s in ss)


def test_acepta_tupla_y_pasa_la_validacion_del_contrato():
    d = evaluate_script((stmt(K.DDL, R.DDL),), ENV, PRODUCTION)
    assert ScriptDecision.from_dict(d.to_dict()) == d


def test_script_en_local():
    env = env_for(LOCAL, "local")
    d = evaluate_script([stmt(K.DELETE, R.DELETE_WITHOUT_WHERE), stmt(K.SELECT)], env, LOCAL)
    assert d.action is A.CONFIRM

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de plan(): alcances, offsets exactos, plan vacío, ids y decisión del guard.
# ruff: noqa: S105, S106
import threading

import pytest
from session_fakes import POLICY_STRICT, Rig
from tdb_contracts import Action
from tdb_session import Scope, SessionClosed

SCRIPT = "SELECT 1;\nUPDATE t SET a = 1;\n  DELETE FROM x WHERE id = 1  ;\n"


def _open(**kw):
    rig = Rig()
    return rig, rig.open(**kw)


def test_all_devuelve_todo_con_offsets_del_script():
    _, s = _open()
    plan = s.plan(SCRIPT, Scope.ALL)
    assert [st.text for st in plan.statements] == [
        "SELECT 1",
        "UPDATE t SET a = 1",
        "DELETE FROM x WHERE id = 1",
    ]
    for st in plan.statements:
        assert SCRIPT[st.start : st.end] == st.text
    assert plan.scope is Scope.ALL and plan.script == SCRIPT


def test_selection_desplaza_los_offsets_al_script():
    _, s = _open()
    a = SCRIPT.index("UPDATE")
    b = SCRIPT.index("  DELETE")
    plan = s.plan(SCRIPT, Scope.SELECTION, start=a, end=b)
    assert [st.text for st in plan.statements] == ["UPDATE t SET a = 1"]
    st = plan.statements[0]
    assert st.start == a and SCRIPT[st.start : st.end] == st.text


def test_selection_sin_end_llega_al_final_y_conserva_offsets_de_varias():
    _, s = _open()
    a = SCRIPT.index("UPDATE")
    plan = s.plan(SCRIPT, Scope.SELECTION, start=a)
    assert len(plan.statements) == 2
    for st in plan.statements:
        assert SCRIPT[st.start : st.end] == st.text


def test_selection_parcial_dentro_de_una_sentencia_parsea_solo_lo_seleccionado():
    _, s = _open()
    script = "DELETE FROM t WHERE id = 1"
    a = 0
    b = script.index(" WHERE")
    plan = s.plan(script, Scope.SELECTION, start=a, end=b)
    assert [st.text for st in plan.statements] == ["DELETE FROM t"]
    assert plan.action is Action.CONFIRM
    tail = s.plan(script, Scope.SELECTION, start=b + 1, end=len(script))
    assert tail.statements[0].start == b + 1
    assert script[tail.statements[0].start : tail.statements[0].end] == tail.statements[0].text


def test_selection_invalida_falla():
    _, s = _open()
    for start, end in ((-1, 3), (5, 2), (0, len(SCRIPT) + 1), (len(SCRIPT) + 1, None)):
        with pytest.raises(ValueError):
            s.plan(SCRIPT, Scope.SELECTION, start=start, end=end)


@pytest.mark.parametrize(
    ("cursor", "expected"),
    [
        (0, "SELECT 1"),
        (4, "SELECT 1"),
        (8, "SELECT 1"),
        (9, "SELECT 1"),
        (10, "UPDATE t SET a = 1"),
        (SCRIPT.index("UPDATE"), "UPDATE t SET a = 1"),
        (SCRIPT.index("UPDATE") + 18, "UPDATE t SET a = 1"),
        (SCRIPT.index("UPDATE") + 19, "UPDATE t SET a = 1"),
        (SCRIPT.index("  DELETE"), "UPDATE t SET a = 1"),
        (SCRIPT.index("DELETE") + 3, "DELETE FROM x WHERE id = 1"),
        (len(SCRIPT), "DELETE FROM x WHERE id = 1"),
    ],
)
def test_cursor_elige_la_sentencia_que_lo_contiene_o_la_anterior(cursor, expected):
    _, s = _open()
    plan = s.plan(SCRIPT, Scope.CURSOR, cursor=cursor)
    assert [st.text for st in plan.statements] == [expected]
    st = plan.statements[0]
    assert SCRIPT[st.start : st.end] == st.text


def test_cursor_antes_de_la_primera_o_script_vacio_da_plan_vacio():
    _, s = _open()
    plan = s.plan("   \n SELECT 1", Scope.CURSOR, cursor=1)
    assert plan.empty
    for script in ("", "   \n  ", ";;"):
        assert s.plan(script, Scope.CURSOR, cursor=0).empty


def test_cursor_fuera_del_script_falla():
    _, s = _open()
    for cursor in (-1, len(SCRIPT) + 1):
        with pytest.raises(ValueError):
            s.plan(SCRIPT, Scope.CURSOR, cursor=cursor)


def test_plan_vacio_es_allow_sin_decisiones():
    _, s = _open()
    plan = s.plan("", Scope.ALL)
    assert plan.empty and plan.action is Action.ALLOW
    assert plan.decision.decisions == () and not plan.blocked and not plan.needs_confirmation


def test_decision_del_guard_viaja_en_el_plan():
    _, s = _open(policy=POLICY_STRICT)
    plan = s.plan("DELETE FROM t", Scope.ALL)
    assert plan.action is Action.CONFIRM_TYPING_NAME
    assert plan.confirm_text == "develop"
    assert s.plan("DROP TABLE t", Scope.ALL).blocked
    assert s.plan("TRUNCATE TABLE t", Scope.ALL).action is Action.CONFIRM
    assert s.plan("SELECT 1", Scope.ALL).action is Action.ALLOW


def test_script_mixto_toma_la_accion_mas_severa():
    _, s = _open(policy=POLICY_STRICT)
    plan = s.plan("SELECT 1; DROP TABLE t; SELECT 2", Scope.ALL)
    assert plan.blocked and len(plan.decision.decisions) == 3


def test_plan_id_unico_y_creciente_tambien_entre_hilos():
    _, s = _open()
    ids: list[int] = []
    lock = threading.Lock()

    def work():
        for _ in range(20):
            p = s.plan("SELECT 1", Scope.ALL)
            with lock:
                ids.append(p.plan_id)

    threads = [threading.Thread(target=work) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(set(ids)) == 80
    first = s.plan("SELECT 1", Scope.ALL).plan_id
    assert s.plan("SELECT 1", Scope.ALL).plan_id == first + 1


def test_plan_en_sesion_cerrada_lanza_sessionclosed():
    _, s = _open()
    s.close()
    with pytest.raises(SessionClosed):
        s.plan("SELECT 1", Scope.ALL)


def test_plan_no_toca_el_driver():
    rig, s = _open()
    s.plan(SCRIPT, Scope.ALL)
    assert rig.driver.executed == [] and rig.driver.calls == []


def test_mongodb_usa_mongoparse_y_el_guard_exige_nombre_en_deletemany_vacio():
    from session_fakes import connection

    s = Rig().open(connection(engine="mongodb"), POLICY_STRICT)
    plan = s.plan("db.users.deleteMany({})", Scope.ALL)
    assert plan.statements[0].text == "db.users.deleteMany({})"
    assert plan.action is Action.CONFIRM_TYPING_NAME
    ok = s.plan("db.users.find({a: 1}).limit(5)", Scope.ALL)
    assert ok.action is not Action.BLOCK

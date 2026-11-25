# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Entradas inválidas: PolicyMismatch, TypeError y determinismo sin estado.
import pytest
from guard_helpers import EMPTY, LOCAL, PRODUCTION, A, K, R, env_for, stmt
from tdb_contracts import Environment, Policy, Statement
from tdb_guard import PolicyMismatch, evaluate, evaluate_script

S = stmt(K.SELECT)
ENV = env_for(PRODUCTION)


def test_policy_mismatch_es_value_error():
    assert issubclass(PolicyMismatch, ValueError)
    with pytest.raises(PolicyMismatch) as exc:
        evaluate(S, ENV, LOCAL)
    assert "production" in str(exc.value) and "local" in str(exc.value)


def test_policy_mismatch_en_script_incluso_vacio():
    with pytest.raises(PolicyMismatch):
        evaluate_script([], ENV, LOCAL)
    with pytest.raises(PolicyMismatch):
        evaluate_script([S], ENV, LOCAL)


def test_mismatch_gana_aunque_la_politica_equivocada_permita():
    p = Policy("otra", False)
    with pytest.raises(PolicyMismatch):
        evaluate(stmt(K.DELETE, R.DELETE_WITHOUT_WHERE), ENV, p)


@pytest.mark.parametrize(
    ("statement", "env", "policy"),
    [
        (None, ENV, PRODUCTION),
        ("select 1", ENV, PRODUCTION),
        ({"text": "x"}, ENV, PRODUCTION),
        (S, None, PRODUCTION),
        (S, {"name": "production"}, PRODUCTION),
        (S, ENV, None),
        (S, ENV, "production"),
        (S, ENV, {"name": "production"}),
        (Statement("x", "select"), ENV, PRODUCTION),
        (Statement("x", K.SELECT, risks=("drop",)), ENV, PRODUCTION),
        (Statement("x", K.SELECT, risks=["drop"]), ENV, PRODUCTION),
        (S, ENV, Policy("production", "no")),
        (S, ENV, Policy("production", False, (("drop", "block"),))),
        (S, ENV, Policy("production", False, [(R.DROP, A.BLOCK)])),
        (S, Environment(1, "red", "production"), PRODUCTION),
    ],
)
def test_tipos_invalidos_lanzan_type_error(statement, env, policy):
    with pytest.raises(TypeError):
        evaluate(statement, env, policy)


@pytest.mark.parametrize("bad", [None, "select 1", b"x", 3, [None], [S, "x"], (S, None)])
def test_script_tipos_invalidos(bad):
    with pytest.raises(TypeError):
        evaluate_script(bad, ENV, PRODUCTION)


def test_script_con_un_elemento_invalido_no_devuelve_nada():
    with pytest.raises(TypeError):
        evaluate_script([stmt(K.DELETE, R.DELETE_WITHOUT_WHERE), object()], ENV, PRODUCTION)


def test_determinismo_y_sin_estado():
    s = stmt(K.DDL, R.DDL, R.UNCLASSIFIED)
    first = evaluate(s, ENV, PRODUCTION)
    for _ in range(50):
        assert evaluate(s, ENV, PRODUCTION) == first
    evaluate(stmt(K.OTHER, R.DROP), env_for(EMPTY), EMPTY)
    assert evaluate(s, ENV, PRODUCTION) == first


def test_no_muta_las_entradas():
    s = stmt(K.DDL, R.DDL, R.WRITE)
    before = (s, ENV, PRODUCTION)
    evaluate(s, ENV, PRODUCTION)
    assert (s, ENV, PRODUCTION) == before

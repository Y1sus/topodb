# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Matriz ambiente x riesgo x acción, pisos por defecto, razón y confirm_text del guard.
import pytest
from guard_helpers import (
    DESTRUCTIVE,
    EMPTY,
    LOCAL,
    NON_DESTRUCTIVE,
    PRODUCTION,
    A,
    K,
    R,
    env_for,
    stmt,
)
from tdb_contracts import Policy
from tdb_guard import evaluate

PROD_EXPECTED = {
    R.DELETE_WITHOUT_WHERE: A.BLOCK,
    R.UPDATE_WITHOUT_WHERE: A.BLOCK,
    R.DROP: A.BLOCK,
    R.TRUNCATE: A.BLOCK,
    R.DDL: A.CONFIRM_TYPING_NAME,
    R.SELECT_WITHOUT_WHERE_OR_LIMIT: A.CONFIRM,
    R.WRITE: A.ALLOW,
}
LOCAL_EXPECTED = {
    R.DELETE_WITHOUT_WHERE: A.CONFIRM,
    R.UPDATE_WITHOUT_WHERE: A.CONFIRM,
    R.DROP: A.CONFIRM,
    R.TRUNCATE: A.CONFIRM,
    R.DDL: A.ALLOW,
    R.SELECT_WITHOUT_WHERE_OR_LIMIT: A.ALLOW,
    R.WRITE: A.ALLOW,
}


@pytest.mark.parametrize("risk", list(PROD_EXPECTED))
def test_produccion_un_riesgo(risk):
    d = evaluate(stmt(K.OTHER, risk), env_for(PRODUCTION), PRODUCTION)
    assert d.action is PROD_EXPECTED[risk]
    assert d.risks == (risk,)


@pytest.mark.parametrize("risk", list(LOCAL_EXPECTED))
def test_local_un_riesgo(risk):
    d = evaluate(stmt(K.OTHER, risk), env_for(LOCAL, "local"), LOCAL)
    assert d.action is LOCAL_EXPECTED[risk]


@pytest.mark.parametrize("risk", DESTRUCTIVE)
def test_destructivo_sin_regla_toma_piso_confirm(risk):
    assert evaluate(stmt(K.OTHER, risk), env_for(EMPTY), EMPTY).action is A.CONFIRM


@pytest.mark.parametrize("risk", NON_DESTRUCTIVE)
def test_no_destructivo_sin_regla_permite(risk):
    assert evaluate(stmt(K.OTHER, risk), env_for(EMPTY), EMPTY).action is A.ALLOW


def test_sin_riesgos_permite():
    for kind in K:
        d = evaluate(stmt(kind), env_for(PRODUCTION), PRODUCTION)
        assert d.action is A.ALLOW and d.risks == () and d.confirm_text is None


@pytest.mark.parametrize("risk", DESTRUCTIVE)
def test_regla_explicita_se_respeta_sobre_el_piso(risk):
    for action in A:
        p = Policy("p", False, ((risk, action),))
        assert evaluate(stmt(K.OTHER, risk), env_for(p), p).action is action


def test_varios_riesgos_toma_la_mas_severa_y_lista_todos():
    s = stmt(K.DELETE, R.SELECT_WITHOUT_WHERE_OR_LIMIT, R.DDL, R.DELETE_WITHOUT_WHERE)
    d = evaluate(s, env_for(PRODUCTION), PRODUCTION)
    assert d.action is A.BLOCK
    assert set(d.risks) == {R.SELECT_WITHOUT_WHERE_OR_LIMIT, R.DDL, R.DELETE_WITHOUT_WHERE}
    assert "delete_without_where" in d.reason


def test_confirm_text_solo_con_typing_name():
    env = env_for(PRODUCTION, "produccion-mx")
    d = evaluate(stmt(K.DDL, R.DDL), env, PRODUCTION)
    assert d.action is A.CONFIRM_TYPING_NAME and d.confirm_text == "produccion-mx"
    for risk in (R.DROP, R.SELECT_WITHOUT_WHERE_OR_LIMIT, R.WRITE):
        assert evaluate(stmt(K.OTHER, risk), env, PRODUCTION).confirm_text is None


def test_nombre_de_ambiente_vacio_no_permite_confirmar():
    env = env_for(PRODUCTION, "  ")
    d = evaluate(stmt(K.DDL, R.DDL), env, PRODUCTION)
    assert d.action is A.BLOCK and d.confirm_text is None


def test_razon_en_espanol_y_no_vacia():
    for risk in R:
        d = evaluate(stmt(K.OTHER, risk), env_for(PRODUCTION), PRODUCTION)
        assert d.reason
    assert "piso" in evaluate(stmt(K.OTHER, R.DROP), env_for(EMPTY), EMPTY).reason


def test_ambiente_distinto_misma_sentencia():
    s = stmt(K.DELETE, R.DELETE_WITHOUT_WHERE)
    assert evaluate(s, env_for(PRODUCTION), PRODUCTION).action is A.BLOCK
    assert evaluate(s, env_for(LOCAL, "local"), LOCAL).action is A.CONFIRM

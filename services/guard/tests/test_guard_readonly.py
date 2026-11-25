# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# read_only como lista permitida: solo SELECT con riesgos dentro de {select_without_where_or_limit}.
import pytest
from guard_helpers import PRODUCTION, A, K, R, all_subsets, env_for, stmt
from tdb_contracts import Policy
from tdb_guard import evaluate

ALLOWED = {(), (R.SELECT_WITHOUT_WHERE_OR_LIMIT,)}


@pytest.mark.parametrize("kind", list(K))
@pytest.mark.parametrize("risks", all_subsets())
def test_solo_lectura_pura_pasa(kind, risks):
    p = Policy("ro", True)
    d = evaluate(stmt(kind, *risks), env_for(p), p)
    if kind is K.SELECT and tuple(risks) in ALLOWED:
        assert d.action is A.ALLOW
    else:
        assert d.action is A.BLOCK


def test_select_puro_con_reglas_normales():
    p = Policy("ro", True, PRODUCTION.rules)
    assert evaluate(stmt(K.SELECT), env_for(p), p).action is A.ALLOW
    s = stmt(K.SELECT, R.SELECT_WITHOUT_WHERE_OR_LIMIT)
    assert evaluate(s, env_for(p), p).action is A.CONFIRM


def test_select_sin_limit_endurecido_a_block_en_read_only():
    p = Policy("ro", True, ((R.SELECT_WITHOUT_WHERE_OR_LIMIT, A.BLOCK),))
    s = stmt(K.SELECT, R.SELECT_WITHOUT_WHERE_OR_LIMIT)
    assert evaluate(s, env_for(p), p).action is A.BLOCK


@pytest.mark.parametrize("kind", [k for k in K if k is not K.SELECT])
def test_no_select_sin_riesgos_se_bloquea(kind):
    p = Policy("ro", True)
    d = evaluate(stmt(kind), env_for(p), p)
    assert d.action is A.BLOCK and "solo lectura" in d.reason


def test_regla_allow_explicita_no_abre_read_only():
    p = Policy("ro", True, tuple((r, A.ALLOW) for r in R))
    for risk in (R.WRITE, R.DDL, R.DROP, R.TRUNCATE, R.DELETE_WITHOUT_WHERE, R.UNCLASSIFIED):
        assert evaluate(stmt(K.SELECT, risk), env_for(p), p).action is A.BLOCK

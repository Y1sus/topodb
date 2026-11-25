# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# UNCLASSIFIED falla cerrado: nunca ALLOW, política vacía, endurecimiento y read_only.
import pytest
from guard_helpers import EMPTY, LOCAL, PRODUCTION, A, K, R, env_for, stmt
from tdb_contracts import Policy
from tdb_guard import evaluate


def _ev(policy, *risks, kind=K.OTHER):
    return evaluate(stmt(kind, *risks), env_for(policy), policy)


@pytest.mark.parametrize("kind", list(K))
def test_politica_vacia_aplica_el_piso_confirm(kind):
    assert _ev(EMPTY, R.UNCLASSIFIED, kind=kind).action is A.CONFIRM


def test_politica_produccion_toma_la_mas_severa_configurada():
    assert _ev(PRODUCTION, R.UNCLASSIFIED).action is A.BLOCK


def test_politica_local_toma_confirm():
    assert _ev(LOCAL, R.UNCLASSIFIED).action is A.CONFIRM


def test_la_mas_severa_es_typing_name():
    p = Policy("p", False, ((R.DDL, A.CONFIRM_TYPING_NAME), (R.WRITE, A.ALLOW)))
    d = _ev(p, R.UNCLASSIFIED)
    assert d.action is A.CONFIRM_TYPING_NAME and d.confirm_text == "production"


def test_politica_solo_allow_sigue_con_piso_confirm():
    p = Policy("p", False, ((R.WRITE, A.ALLOW), (R.DDL, A.ALLOW)))
    assert _ev(p, R.UNCLASSIFIED).action is A.CONFIRM


@pytest.mark.parametrize("explicit", list(A))
def test_regla_unclassified_nunca_relaja(explicit):
    p = Policy("p", False, ((R.UNCLASSIFIED, explicit), (R.DROP, A.BLOCK)))
    assert _ev(p, R.UNCLASSIFIED).action is A.BLOCK


@pytest.mark.parametrize("explicit", list(A))
def test_regla_unclassified_puede_endurecer(explicit):
    p = Policy("p", False, ((R.UNCLASSIFIED, explicit),))
    assert _ev(p, R.UNCLASSIFIED).action is max(A.CONFIRM, explicit)


def test_unclassified_con_otros_riesgos_combina():
    p = Policy("p", False, ((R.DDL, A.CONFIRM_TYPING_NAME),))
    assert _ev(p, R.UNCLASSIFIED, R.DDL).action is A.CONFIRM_TYPING_NAME
    q = Policy("q", False, ((R.DROP, A.BLOCK),))
    assert _ev(q, R.UNCLASSIFIED, R.DROP).action is A.BLOCK


@pytest.mark.parametrize("kind", list(K))
@pytest.mark.parametrize("rules", [(), ((R.UNCLASSIFIED, A.ALLOW),), PRODUCTION.rules])
def test_read_only_bloquea_unclassified(kind, rules):
    p = Policy("ro", True, rules)
    assert _ev(p, R.UNCLASSIFIED, kind=kind).action is A.BLOCK

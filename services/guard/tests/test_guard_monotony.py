# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Monotonía exhaustiva: más riesgos o reglas más duras nunca bajan la acción.
from guard_helpers import DESTRUCTIVE, REPRESENTATIVE, A, K, R, all_subsets, env_for, stmt
from tdb_contracts import Policy
from tdb_guard import evaluate


def _act(kind, risks, policy):
    return evaluate(stmt(kind, *risks), env_for(policy), policy).action


def test_agregar_riesgo_nunca_baja_la_accion():
    checked = 0
    for policy in REPRESENTATIVE:
        for kind in K:
            for risks in all_subsets():
                base = _act(kind, risks, policy)
                for extra in R:
                    if extra not in risks:
                        assert _act(kind, (*risks, extra), policy) >= base
                        checked += 1
    assert checked == 5 * 6 * (256 * 8 // 2)


def test_endurecer_una_regla_nunca_baja_la_accion():
    subsets = all_subsets()
    for policy in REPRESENTATIVE:
        for risk in R:
            for new in A:
                current = policy.action_for(risk)
                floor = (
                    current
                    if current is not None
                    else (A.CONFIRM if risk in DESTRUCTIVE else A.ALLOW)
                )
                if new < floor:
                    continue
                rules = tuple((r, a) for r, a in policy.rules if r is not risk) + ((risk, new),)
                harder = Policy(policy.name, policy.read_only, rules)
                for kind in K:
                    for risks in subsets[::7]:
                        assert _act(kind, risks, harder) >= _act(kind, risks, policy)


def test_activar_read_only_nunca_baja_la_accion():
    for policy in REPRESENTATIVE:
        ro = Policy(policy.name, True, policy.rules)
        open_ = Policy(policy.name, False, policy.rules)
        for kind in K:
            for risks in all_subsets():
                assert _act(kind, risks, ro) >= _act(kind, risks, open_)

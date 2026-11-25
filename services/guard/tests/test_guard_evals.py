# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ejecuta el eval determinístico del guard dentro de la puerta (cada bloque <2 s).
import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "guard_run_evals", Path(__file__).parents[1] / "evals" / "run_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def _check(cases, total):
    report = MOD.summarize(cases)
    assert report["total"] == total
    assert report["failed"] == []
    assert report["rate"] >= report["threshold"]


def test_eval_matriz_contra_oraculo():
    policies = MOD.policy_set()
    assert len(policies) >= 80  # 40 políticas x read_only
    _check(MOD.run_matrix(), len(policies) * 256 * 6)


def test_eval_propiedades():
    _check(MOD.run_properties(), 5000)


def test_eval_scripts():
    _check(MOD.run_scripts(), 300)


def test_eval_es_determinista():
    a, b = MOD.summarize(MOD.run_scripts()), MOD.summarize(MOD.run_scripts())
    assert (a["total"], a["passed"], a["failed"]) == (b["total"], b["passed"], b["failed"])

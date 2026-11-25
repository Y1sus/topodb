# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ejecuta el eval determinístico de schemadiff dentro de la puerta.
import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "schemadiff_run_evals", Path(__file__).parents[1] / "evals" / "run_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def test_eval_schemadiff_supera_umbral():
    report = MOD.run()
    assert report["failed"] == []
    assert report["total"] >= 4000
    assert report["rate"] >= report["threshold"]


def test_eval_cubre_300_snapshots_y_500_pares_identicos():
    assert MOD.CASES >= 300
    assert MOD.CASES * 2 >= 500


def test_eval_es_determinista():
    a, b = MOD.run(40), MOD.run(40)
    assert (a["total"], a["passed"], a["failed"]) == (b["total"], b["passed"], b["failed"])

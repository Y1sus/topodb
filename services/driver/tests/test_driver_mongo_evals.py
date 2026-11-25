# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ejecuta el eval determinístico de MongoDB del servicio driver dentro de la puerta.
import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "driver_run_mongo_evals", Path(__file__).parents[1] / "evals" / "run_mongo_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def test_eval_mongo_supera_umbral():
    report = MOD.run()
    assert report["total"] == 990
    assert report["failed"] == []
    assert report["rate"] >= report["threshold"]


def test_eval_mongo_es_determinista():
    a, b = MOD.run(), MOD.run()
    assert (a["total"], a["passed"], a["failed"]) == (b["total"], b["passed"], b["failed"])

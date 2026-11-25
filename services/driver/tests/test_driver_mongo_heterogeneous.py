# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Puerta del eval de colecciones heterogéneas: driver + export sin pérdida silenciosa de claves.
import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "driver_run_heterogeneous_evals",
    Path(__file__).parents[1] / "evals" / "run_heterogeneous_evals.py",
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def test_eval_heterogeneas_supera_umbral():
    report = MOD.run()
    assert report["failed"] == []
    assert report["total"] >= 1500
    assert report["rate"] >= report["threshold"]


def test_eval_heterogeneas_es_determinista():
    a, b = MOD.run(40), MOD.run(40)
    assert (a["total"], a["passed"], a["failed"]) == (b["total"], b["passed"], b["failed"])


def test_el_eval_detecta_la_perdida_si_se_reintroduce(monkeypatch):
    from tdb_driver import mongo_driver

    monkeypatch.setattr(mongo_driver._MongoRaw, "_widen", lambda self, docs: None)
    report = MOD.run(60)
    assert report["failed"], "el eval no detectó la pérdida de claves tardías"

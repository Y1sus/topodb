# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ejecuta el eval determinístico de contratos dentro de la puerta (sin escribir resultados).
import importlib.util
from pathlib import Path

RUNNER = Path(__file__).parent.parent / "evals" / "run_evals.py"


def test_contract_evals_meet_threshold():
    spec = importlib.util.spec_from_file_location("contracts_run_evals", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = module.run()
    assert report["total"] > 100
    assert report["failed"] == [], report["failed"]
    assert report["rate"] >= report["threshold"]

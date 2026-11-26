# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval con nvim real (marca `eval`, fuera de la puerta): una muestra pequeña del eval completo.
import importlib.util
import shutil
from pathlib import Path

import pytest

EVALS = Path(__file__).parents[1] / "evals"


def _load():
    # Se carga dentro de la prueba: la puerta no debe tocar sys.path ni importar el oráculo.
    spec = importlib.util.spec_from_file_location("vimedit_run_evals", EVALS / "run_evals.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.eval
@pytest.mark.timeout(120)
@pytest.mark.skipif(shutil.which("nvim") is None, reason="nvim no está instalado")
def test_motor_coincide_con_nvim_en_casos_aleatorios():
    mod = _load()
    cases = mod.gen.make_cases(mod.SEED, 120)
    bad, _known, skipped = mod.compare(cases, mod.run(cases, 8))
    total = len(cases) - skipped
    assert total > 100
    assert (total - len(bad)) / total >= mod.THRESHOLD, mod.show(bad, 3)

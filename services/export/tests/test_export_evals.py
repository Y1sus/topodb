# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Corre el eval determinístico del servicio export dentro de la puerta, sin rendimiento.
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "export_run_evals", Path(__file__).parents[1] / "evals" / "run_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


@pytest.mark.timeout(30)
def test_eval_export_supera_umbral():
    report = MOD.run()
    assert report["failed"] == []
    assert report["total"] >= 3000
    assert report["rate"] >= report["threshold"]
    assert "perf" not in report


@pytest.mark.timeout(30)
def test_eval_es_determinista():
    a, b = MOD.run(30), MOD.run(30)
    assert (a["total"], a["passed"], a["failed"]) == (b["total"], b["passed"], b["failed"])


def test_parser_independiente_lee_csv_dificil():
    data = b'a,"b ""x"" \r\n",\r\n"",,"1,2"\r\n'
    assert MOD.parse_csv(data) == [["a", 'b "x" \r\n', ""], ["", "", "1,2"]]
    with pytest.raises(ValueError):
        MOD.parse_csv(b'"sin cerrar')

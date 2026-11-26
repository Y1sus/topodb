# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Gate del eval de edición de filas del driver y un sabotaje que debe hacerlo fallar.
import importlib.util
import logging
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "driver_run_edit_evals", Path(__file__).parents[1] / "evals" / "run_edit_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


@pytest.fixture(autouse=True)
def _quiet_sqlglot():
    logging.getLogger("sqlglot").setLevel(logging.CRITICAL)


def test_eval_sql_de_edicion_hostil_reparsea_exacto_y_es_determinista():
    cases = MOD.part_render()
    assert len(cases) == 300 and [n for n, ok in cases if not ok] == []
    assert MOD.part_render(20) == MOD.part_render(20)


def test_sabotaje_sin_duplicar_comillas_en_literales_falla_el_eval(monkeypatch):
    import tdb_driver.edits as edits

    monkeypatch.setattr(edits, "escape_string", lambda text: text)
    cases = MOD.part_render(40)
    assert [n for n, ok in cases if not ok]

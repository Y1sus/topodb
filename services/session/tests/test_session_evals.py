# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ejecuta en la puerta el eval determinístico de session (seguridad, script largo y latido).
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "session_run_evals", Path(__file__).parents[1] / "evals" / "run_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def _failed(cases):
    return [name for name, ok in cases if not ok]


def test_eval_seguridad_ninguna_sentencia_llega_sin_permiso():
    cases = MOD.part_safety()
    assert len(cases) >= 3000
    assert _failed(cases) == []
    assert MOD.STATS["ran"] > 300 and MOD.STATS["rejected"] > 300


def test_eval_apertura_cierra_todo_y_no_filtra_secretos():
    cases = MOD.part_open()
    assert len(cases) >= 300
    assert _failed(cases) == []


def test_eval_prompt_cancelado_o_fallido_lanza_la_excepcion_exacta():
    cases = MOD.part_prompt()
    assert len(cases) >= 100
    assert _failed(cases) == []


def test_eval_script_largo_reporte_orden_politicas_y_cancelacion():
    cases = MOD.part_long()
    assert len(cases) >= 25
    assert _failed(cases) == []


@pytest.mark.timing
def test_eval_latido_del_consumidor_no_se_bloquea():
    import gc

    # El proceso de la puerta carga todo el repo: una recolección completa dura decenas de ms
    # y se contaba como bloqueo del consumidor. Se congela lo existente para medir solo la sesión.
    gc.collect()
    gc.freeze()
    try:
        cases, metrics = MOD.part_heartbeat()
    finally:
        gc.unfreeze()
    assert _failed(cases) == []
    assert metrics["events"] >= 2 * MOD.STATEMENTS


def test_eval_agregado_cumple_el_contrato_de_reporte_y_es_determinista():
    small = {"combos": 150, "statements": 200, "history": 120, "rotated": 40, "exports": 40}
    a = MOD.run(**small)
    b = MOD.run(**small)
    assert set(a) >= {"total", "passed", "rate", "threshold", "failed"}
    assert a["failed"] == [] and a["rate"] >= a["threshold"]
    assert (a["total"], a["passed"], a["safety"], a["history"], a["export"]) == (
        b["total"],
        b["passed"],
        b["safety"],
        b["history"],
        b["export"],
    )


def test_eval_historial_una_entrada_por_sentencia_y_la_ejecucion_no_depende_del_recorder():
    cases = MOD.part_history()
    assert len(cases) >= 600
    assert _failed(cases) == []
    stats = MOD.HIST_STATS
    for outcome in ("completed", "failed", "cancelled", "blocked", "declined"):
        assert stats[outcome] > 50, outcome
    assert min(stats["mode_ok"], stats["mode_raises"], stats["mode_flaky"], stats["mode_none"]) > 50


def test_eval_contrasena_rotada_pregunta_una_vez_y_solo_ante_fallo_de_autenticacion():
    cases = MOD.part_rotated()
    assert len(cases) >= 150
    assert _failed(cases) == []


def test_eval_export_barreras_sin_parciales_y_una_entrada_por_export():
    cases = MOD.part_export()
    assert len(cases) >= 150
    assert _failed(cases) == []
    stats = MOD.EXPORT_STATS
    for key in ("accepted", "rejected", "completed", "failed", "cancelled"):
        assert stats[key] > 10, key


def test_eval_statements_igual_a_plan_y_sin_rastro_en_el_historial():
    cases = MOD.part_statements()
    assert len(cases) == 1000
    assert _failed(cases) == []

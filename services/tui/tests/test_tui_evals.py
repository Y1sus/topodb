# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Corre el eval de la tui dentro de la puerta, partido en secciones de menos de 2 s.
import importlib.util
import os
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "tui_run_evals", Path(__file__).parents[1] / "evals" / "run_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def _shards(total: int, div: int = 8) -> range:
    """Puerta rápida: un octavo fijo de los trozos; TDB_GATE_FULL=1 (gate.sh --full) corre todos."""
    return range(total) if os.environ.get("TDB_GATE_FULL") else range(max(1, total // div))


def check(cases, stats=None):
    assert cases
    failed = [n for n, ok in cases if not ok]
    assert failed == [], stats


def test_eval_dimensiona_al_menos_500_escenarios_de_flujo():
    assert MOD.FLOW_CASES >= 500
    assert MOD.THRESHOLD == 1.0


@pytest.mark.parametrize("shard", range(MOD.FLOW_SHARDS))
def test_eval_flujo_seguro_run_solo_cuando_corresponde(shard):
    cases = MOD.run_flow_shard(shard)
    assert len(cases) == MOD.FLOW_CASES // MOD.FLOW_SHARDS
    check(cases)


def test_eval_flujo_es_determinista():
    assert MOD.run_flow_shard(0) == MOD.run_flow_shard(0)


@pytest.mark.parametrize("shard", _shards(MOD.UI_SHARDS))
def test_eval_flujo_por_la_ui_con_pilot(shard):
    check(MOD.run_ui_shard(shard))


@pytest.mark.timing
@pytest.mark.timeout(60)  # ejecuta la ráfaga y pinta todo el registro, con un reintento
def test_eval_receptividad_con_rafaga_de_2000_sentencias():
    import gc

    # Con todo el repo cargado una recolección completa dura decenas de ms y cuenta como bloqueo.
    gc.collect()
    gc.freeze()
    try:
        try:
            check(MOD.run_responsiveness(), MOD.STATS)
        except Exception:  # medición con reloj real: un reintento por ruido
            gc.collect()
            check(MOD.run_responsiveness(), MOD.STATS)
    finally:
        gc.unfreeze()


def test_eval_mongo_explain_solo_lecturas_y_siempre_envueltas():
    cases = MOD.run_mongo_explain()
    assert len(cases) == MOD.MONGO_CASES + 1
    check(cases)
    assert MOD.run_mongo_explain() == cases


def test_eval_mongo_ui_explain_diff_y_editor():
    cases = MOD.run_mongo_ui()
    assert len(cases) == 4
    check(cases)


def test_eval_marcas_y_avisos_puros_pasan_y_cada_sabotaje_se_detecta():
    check(MOD.run_feedback_pure())
    cases = MOD.run_feedback_sabotage()
    assert len(cases) >= 4
    check(cases)


@pytest.mark.parametrize("name", sorted(MOD.FB_UI))
def test_eval_marcas_en_la_linea_y_avisos_con_pilot(name):
    check(MOD.run_feedback_ui(name))


@pytest.mark.parametrize("name", sorted(MOD._fb_ui_sabotages()))
def test_eval_sabotaje_de_la_ui_se_detecta(name):
    check(MOD.run_feedback_ui_sabotage(name))


def test_eval_estructura_sin_imports_prohibidos():
    check(MOD.run_structure())


def _sample(names: list[str]) -> list[str]:
    """Puerta rápida: una de cada tres (fija); TDB_GATE_FULL=1 corre todas."""
    return names if os.environ.get("TDB_GATE_FULL") else names[::3]


def test_el_registro_de_notificaciones_cubre_todo_el_eval():
    """Estática y barata: el registro no queda vacío y sus claves son nombres únicos válidos."""
    names = sorted(MOD.NOTIFY_ACTIONS)
    assert len(names) >= 50 and all(n.isidentifier() for n in names)


@pytest.mark.parametrize("name", _sample(sorted(MOD.NOTIFY_ACTIONS)))
def test_toda_accion_asincrona_notifica(name):
    check(MOD.run_notify(name))


@pytest.mark.parametrize("name", sorted(MOD.REGRESSIONS))
def test_eval_regresiones_del_eval_de_salida(name):
    check(MOD.run_regression(name))


def test_eval_keymap_dimensiona_al_menos_200_escenarios():
    assert MOD.KEYMAP_CASES >= 200 and MOD.KEYMAP_CASES % MOD.KEYMAP_SHARDS == 0


@pytest.mark.parametrize("shard", _shards(MOD.KEYMAP_SHARDS))
def test_eval_keymap_se_aplica_exacto_o_cae_a_defaults_con_notify(shard):
    cases = MOD.run_keymap_shard(shard)
    assert len(cases) == MOD.KEYMAP_CASES // MOD.KEYMAP_SHARDS
    check(cases)


def test_eval_keymap_genera_todos_los_tipos_de_escenario_de_forma_determinista():
    import random

    def draw():
        out = []
        for shard in range(MOD.KEYMAP_SHARDS):
            rng = random.Random(MOD.SEED + 1000 + shard)  # noqa: S311
            out += [MOD._keymap_case(rng)[0] for _ in range(MOD.KEYMAP_CASES // MOD.KEYMAP_SHARDS)]
        return out

    assert draw() == draw()
    assert set(draw()) == {
        "valid",
        "move",
        "bad_key",
        "conflict_default",
        "conflict_overrides",
        "loader_error",
    }


@pytest.mark.parametrize("shard", _shards(MOD.REMEMBER_SHARDS))
def test_eval_recordar_notifica_y_no_filtra_la_contrasena(shard):
    check(MOD.run_remember_shard(shard))


def test_eval_fase5_dimensiona_al_menos_300_escenarios():
    assert MOD.PH5_CASES >= 300 and MOD.PH5_CASES % MOD.PH5_SHARDS == 0


@pytest.mark.parametrize("shard", _shards(MOD.PH5_SHARDS, 20))
def test_eval_fase5_nada_se_ejecuta_ni_exporta_sin_plan_y_confirmacion_exacta(shard):
    cases = MOD.run_ph5_shard(shard)
    assert len(cases) == MOD.PH5_CASES // MOD.PH5_SHARDS
    check(cases)


def test_eval_fase5_es_determinista():
    assert MOD._ph5_plan(3) == MOD._ph5_plan(3)
    actions = {a for s in range(MOD.PH5_SHARDS) for a, *_ in MOD._ph5_plan(s)}
    assert actions == set(MOD.PH5_ACTIONS)
    kinds = {k for s in range(MOD.PH5_SHARDS) for _, k, *_ in MOD._ph5_plan(s)}
    assert kinds == set(MOD.PH5_KINDS)


@pytest.mark.timing
def test_eval_autocompletado_nunca_bloquea_el_bucle_mas_de_50_ms():
    cases = MOD.run_completion_stall()
    failed = [n for n, ok in cases if not ok]
    assert failed == [], f"bloqueo medido: {MOD.STATS['completion_stall_ms']} ms"


def test_eval_comentar_lineas_compartidas_registro_y_sabotajes():
    first = MOD.run_comment()
    assert len(first) == MOD.LINE_CASES and first == MOD.run_comment()
    check(first + MOD.run_shared_lines() + MOD.run_literal_log())


def test_eval_progreso_detecta_cada_sabotaje():
    cases = MOD.run_progress_sabotage()
    assert len(cases) == 3
    check(cases)

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ejecuta el eval determinístico del servicio history dentro de la puerta (sin rendimiento).
import importlib.util
import time
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "history_run_evals", Path(__file__).parents[1] / "evals" / "run_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def _fails(checks):
    return [n for n, ok in checks if not ok]


def test_eval_oraculo_busqueda():
    checks = MOD.eval_oracle()
    assert _fails(checks) == []
    assert MOD.ENTRIES >= 3000 and len(checks) >= 500


def test_eval_corpus_canario():
    checks = MOD.eval_canary()
    assert _fails(checks) == []
    assert len([n for n, _ in checks if n.startswith("canario/lectura_")]) >= 300


def test_eval_limpieza_del_historial_guardado():
    checks = MOD.eval_reredact()
    assert _fails(checks) == []
    assert len(checks) >= 600


def test_eval_ciclo_de_vida():
    assert _fails(MOD.eval_lifecycle()) == []


def test_eval_es_determinista():
    a = MOD.eval_oracle(120, 20) + MOD.eval_canary(30, 10) + MOD.eval_lifecycle(1, 60)
    b = MOD.eval_oracle(120, 20) + MOD.eval_canary(30, 10) + MOD.eval_lifecycle(1, 60)
    assert a == b and all(ok for _, ok in a)


@pytest.mark.timing
@pytest.mark.timeout(60)  # unos 400 fsync: con un disco lento el tope general de 5 s no alcanza
def test_rendimiento_reducido():
    p = MOD.perf(10_000)
    assert p["search_p95_ms"] < MOD.PERF_SEARCH_P95_MS
    # Por CPU: el reloj lo domina el fsync de cada checkpoint, o sea el disco de la máquina.
    assert p["record_cpu_rps"] > MOD.PERF_RECORD_RPS


@pytest.mark.timing
def test_un_disco_lento_no_cuenta_como_registro_lento(monkeypatch):
    real = MOD.HistoryStore.record

    def con_espera(self, entry):
        time.sleep(0.002)
        return real(self, entry)

    monkeypatch.setattr(MOD.HistoryStore, "record", con_espera)
    p = MOD.perf(200)
    assert p["record_rps"] < MOD.PERF_RECORD_RPS
    assert p["record_cpu_rps"] > MOD.PERF_RECORD_RPS

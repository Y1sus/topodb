# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ejecuta el eval determinístico de completion en la puerta; el rendimiento va aparte (timing).
import importlib.util
import sys
from pathlib import Path

import pytest

EVALS = Path(__file__).parents[1] / "evals"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"completion_{name}", EVALS / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


MOD = _load("run_evals")
GEN = _load("make_corpus")


@pytest.mark.timeout(10)
def test_eval_completion_supera_umbral():
    report = MOD.run()
    assert report["failed"] == []
    assert report["rate"] >= report["threshold"]
    assert report["corpus_total"] >= 300
    assert report["ambiguous_rate"] >= 0.95
    assert report["total"] >= 380


def test_eval_es_determinista():
    a, b = MOD.run(60, 10), MOD.run(60, 10)
    assert (a["total"], a["passed"], a["failed"]) == (b["total"], b["passed"], b["failed"])


def test_corpus_coincide_con_el_generador():
    for name, content in GEN.render().items():
        assert (EVALS / "corpus" / name).read_text(encoding="utf-8") == content, name


def test_corpus_tiene_cuatro_modos_y_tres_motores():
    _, cases = MOD.load_corpus()
    assert {c["mode"] for c in cases} == {"top1", "ordered", "top5", "empty"}
    assert {c["engine"] for c in cases} == {"mysql", "mariadb", "postgresql"}
    assert len({c["id"] for c in cases}) == len(cases)


@pytest.mark.timing
def test_rendimiento_p95_bajo_30ms():
    assert MOD.perf()["p95_ms"] < MOD.P95_MS

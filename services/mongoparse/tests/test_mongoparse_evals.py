# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ejecuta el eval determinístico de mongoparse en la puerta (el rendimiento queda solo en main()).
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "mongoparse_run_evals", Path(__file__).parents[1] / "evals" / "run_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)

SECTIONS = MOD.sections()


@pytest.mark.parametrize("name", list(SECTIONS))
def test_eval_seccion_supera_umbral(name):
    fn, arg = SECTIONS[name]
    results = fn(arg)
    failed = [label for label, ok in results if not ok]
    assert results
    assert failed == []


def test_corpus_tiene_al_menos_300_casos_etiquetados():
    total = sum(len(MOD.corpus_runner.load(p)) for p in MOD.corpus_runner.corpus_files())
    assert total >= 300


def test_cada_base_metamorfica_genera_al_menos_40_variantes():
    for base in MOD.V.BASES:
        assert len(MOD.V.variants(base)) >= 40, base.name


def test_variantes_y_generacion_son_deterministas():
    base = MOD.V.BASES[0]
    assert MOD.V.variants(base) == MOD.V.variants(base)
    assert MOD.run_generated(0, 20) == MOD.run_generated(0, 20)


def _sin(risk_name):
    from tdb_contracts import Risk

    real = MOD.parse_script
    target = Risk(risk_name)

    def patched(text):
        return tuple(
            type(s)(
                s.text, s.kind, s.start, s.end, s.tables,
                tuple(r for r in s.risks if r is not target),
            )
            for s in real(text)
        )  # fmt: skip

    return patched


@pytest.mark.parametrize(
    "risk",
    [
        "delete_without_where",
        "update_without_where",
        "select_without_where_or_limit",
        "drop",
        "write",
        "ddl",
        "unclassified",
    ],
)
def test_sabotaje_el_eval_detecta_que_falte_un_riesgo(monkeypatch, risk):
    patched = _sin(risk)
    monkeypatch.setattr(MOD, "parse_script", patched)
    monkeypatch.setattr(MOD.corpus_runner, "parse_script", patched)
    failures = 0
    for name, (fn, arg) in MOD.sections().items():
        if name in ("hostile", "props") or failures:
            continue
        failures += sum(not ok for _, ok in fn(arg))
    assert failures > 0


def test_sabotaje_delete_many_vacio_sin_riesgo_rompe_el_eval(monkeypatch):
    patched = _sin("delete_without_where")
    monkeypatch.setattr(MOD, "parse_script", patched)
    monkeypatch.setattr(MOD.corpus_runner, "parse_script", patched)
    assert any(not ok for _, ok in MOD.run_corpus(MOD.corpus_runner.corpus_files()[-1])) or any(
        not ok for _, ok in MOD.run_metamorphic("dml")
    )
    assert any(not ok for _, ok in MOD.run_metamorphic("dml"))
    assert any(not ok for _, ok in MOD.run_mutations(0, 400))

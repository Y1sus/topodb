# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ejecuta el eval determinístico de sqlparse en la puerta (el rendimiento queda solo en main()).
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "sqlparse_run_evals", Path(__file__).parents[1] / "evals" / "run_evals.py"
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


def test_cada_base_metamorfica_genera_al_menos_20_variantes():
    for base in MOD.V.BASES:
        for engine in base.engines:
            assert len(MOD.V.variants(base, engine)) >= 20, (base.name, engine)


def test_variantes_son_deterministas():
    base = MOD.V.BASES[0]
    engine = base.engines[0]
    assert MOD.V.variants(base, engine) == MOD.V.variants(base, engine)


def test_eval_detecta_una_evasion_inyectada(monkeypatch):
    from tdb_contracts import Risk

    real = MOD.parse_script

    def sin_delete(sql, engine):
        return tuple(
            type(s)(
                s.text, s.kind, s.start, s.end, s.tables,
                tuple(r for r in s.risks if r is not Risk.DELETE_WITHOUT_WHERE),
            )
            for s in real(sql, engine)
        )  # fmt: skip

    monkeypatch.setattr(MOD, "parse_script", sin_delete)
    monkeypatch.setattr(MOD.corpus_runner, "parse_script", sin_delete)
    results = MOD.run_metamorphic("dml")
    assert any(not ok for _, ok in results)
    assert any(not ok for _, ok in MOD.run_corpus(MOD.corpus_runner.corpus_files()[0]))

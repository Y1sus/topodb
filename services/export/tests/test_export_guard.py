# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de formula_guard: anula inyección de fórmulas en celdas CSV de texto.
from decimal import Decimal

import pytest
from export_support import page, read_csv, read_json
from tdb_export import export_pages

DANGEROUS = ["=1+1", "+cmd", "-2+3", "@SUM(A1)", "\tx", "\rx", '=HYPERLINK("http://x")']


def test_por_defecto_no_toca_nada(tmp_path):
    out = tmp_path / "o.csv"
    export_pages([page(["a"], [(v,) for v in DANGEROUS])], out, "csv")
    assert [r[0] for r in read_csv(out)[1:]] == DANGEROUS


def test_guardia_antepone_apostrofe(tmp_path):
    out = tmp_path / "o.csv"
    export_pages([page(["a"], [(v,) for v in DANGEROUS])], out, "csv", formula_guard=True)
    assert [r[0] for r in read_csv(out)[1:]] == ["'" + v for v in DANGEROUS]


def test_guardia_no_toca_numeros_ni_texto_normal(tmp_path):
    out = tmp_path / "o.csv"
    row = (-5, -1.5, Decimal("-0.25"), True, None, "", "hola", "a=b", " =x", "'=x")
    export_pages([page(list("abcdefghij"), [row])], out, "csv", formula_guard=True)
    assert read_csv(out)[1] == ["-5", "-1.5", "-0.25", "true", "", "", "hola", "a=b", " =x", "'=x"]


def test_guardia_protege_la_cabecera(tmp_path):
    out = tmp_path / "o.csv"
    export_pages([page(["=cmd()", "ok"], [(1, 2)])], out, "csv", formula_guard=True)
    assert read_csv(out)[0] == ["'=cmd()", "ok"]


@pytest.mark.parametrize("fmt", ["json", "ndjson"])
def test_guardia_no_afecta_json(tmp_path, fmt):
    out = tmp_path / f"o.{fmt}"
    export_pages([page(["a"], [("=1+1",)])], out, fmt, formula_guard=True)
    assert "'=1+1" not in out.read_text() and "=1+1" in out.read_text()
    if fmt == "json":
        assert read_json(out) == [{"a": "=1+1"}]

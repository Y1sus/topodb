# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de v7: StatementReport.warnings (ida y vuelta, límites y normalización).
import pytest
from tdb_contracts import (
    MAX_WARNING_LEN,
    MAX_WARNINGS,
    SCHEMA_VERSION,
    ContractError,
    Statement,
    StatementReport,
    clean_warnings,
)

BASE = {"statement": {"text": "UPDATE t SET a = 1"}, "elapsed": 0.1}


def test_version_7():
    assert SCHEMA_VERSION == 7


def test_warnings_ida_y_vuelta_y_se_omiten_si_estan_vacias():
    r = StatementReport.from_dict({**BASE, "rows_affected": 0, "warnings": ["a", "b"]})
    assert r.warnings == ("a", "b") and r.rows_affected == 0
    assert StatementReport.from_dict(r.to_dict()) == r
    plain = StatementReport.from_dict(BASE)
    assert plain.warnings == () and "warnings" not in plain.to_dict()
    assert StatementReport(Statement("x"), 0.0).warnings == ()


@pytest.mark.parametrize(
    ("warnings", "path"),
    [
        ("x", "warnings"),
        (["a"] * (MAX_WARNINGS + 1), "warnings"),
        (["ok", ""], "warnings[1]"),
        (["x" * (MAX_WARNING_LEN + 1)], "warnings[0]"),
        (["a\nb"], "warnings[0]"),
        (["a\x00b"], "warnings[0]"),
        ([5], "warnings[0]"),
    ],
)
def test_warnings_invalidas(warnings, path):
    with pytest.raises(ContractError) as exc:
        StatementReport.from_dict({**BASE, "warnings": warnings})
    assert exc.value.path == path


def test_limite_exacto_es_valido():
    ok = ["x" * MAX_WARNING_LEN] * MAX_WARNINGS
    assert StatementReport.from_dict({**BASE, "warnings": ok}).warnings == tuple(ok)


def test_clean_warnings_normaliza_y_acota():
    out = clean_warnings(["a\nb\x00c", "", "  ", 5, None, "x" * 500] + ["w"] * 40)
    assert out[0] == "a b c" and len(out) == MAX_WARNINGS
    assert len(out[1]) == MAX_WARNING_LEN and out[1].endswith("…")
    assert clean_warnings(None) == () and clean_warnings("abc") == ()
    assert StatementReport.from_dict({**BASE, "warnings": list(out)}).warnings == out

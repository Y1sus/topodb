# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de formato de export: csv, json y ndjson con tipos mixtos, unicode y celdas hostiles.
import json
from datetime import UTC, date, datetime, time
from decimal import Decimal

import pytest
from export_support import page, read_csv, read_json, read_ndjson
from tdb_export import ExportError, export_pages

HOSTILE = 'a,b "q" \n línea2 \r\n fin'
MIXED = [
    (1, "ñandú ✓ 日本語 🚀", None, True, 1.5),
    (-2, HOSTILE, Decimal("10.250"), False, float("nan")),
    (0, "", Decimal("-0.5"), None, float("inf")),
]
NAMES = ["id", "txt", "dec", "ok", "f"]


def test_csv_tipos_mixtos_y_ida_vuelta(tmp_path):
    out = tmp_path / "o.csv"
    rep = export_pages([page(NAMES, MIXED)], out, "csv")
    assert rep.rows == 3 and rep.path == out and rep.bytes == out.stat().st_size
    assert read_csv(out) == [
        NAMES,
        ["1", "ñandú ✓ 日本語 🚀", "", "true", "1.5"],
        ["-2", HOSTILE, "10.250", "false", "nan"],
        ["0", "", "-0.5", "", "inf"],
    ]


def test_csv_crlf_estable_y_sin_bom(tmp_path):
    out = tmp_path / "o.csv"
    export_pages([page(["a"], [("x",), ("y",)])], out, "csv")
    raw = out.read_bytes()
    assert raw == b"a\r\nx\r\ny\r\n"


def test_csv_celda_con_comillas_y_saltos_escapada(tmp_path):
    out = tmp_path / "o.csv"
    export_pages([page(["a"], [(HOSTILE,)])], out, "csv")
    assert b'"a,b ""q"" \n' in out.read_bytes()
    assert read_csv(out)[1] == [HOSTILE]


def test_json_tipos_mixtos_y_ida_vuelta(tmp_path):
    out = tmp_path / "o.json"
    export_pages([page(NAMES, MIXED)], out, "json")
    data = read_json(out)
    assert data == [
        {"id": 1, "txt": "ñandú ✓ 日本語 🚀", "dec": None, "ok": True, "f": 1.5},
        {"id": -2, "txt": HOSTILE, "dec": "10.250", "ok": False, "f": None},
        {"id": 0, "txt": "", "dec": "-0.5", "ok": None, "f": None},
    ]
    assert list(data[0]) == NAMES
    assert "ñandú ✓ 日本語 🚀" in out.read_text(encoding="utf-8")


def test_ndjson_una_linea_por_fila(tmp_path):
    out = tmp_path / "o.ndjson"
    export_pages([page(NAMES, MIXED)], out, "ndjson")
    text = out.read_text(encoding="utf-8")
    assert text.count("\n") == 3 and "\r" not in text.replace("\\r", "")
    assert read_ndjson(out)[1]["txt"] == HOSTILE


@pytest.mark.parametrize("fmt", ["json", "ndjson"])
def test_columnas_repetidas_llevan_sufijo(tmp_path, fmt):
    out = tmp_path / f"o.{fmt}"
    export_pages([page(["a", "a", "b", "a", "a_2"], [(1, 2, 3, 4, 5)])], out, fmt)
    row = (read_json(out) if fmt == "json" else read_ndjson(out))[0]
    assert list(row) == ["a", "a_2", "b", "a_3", "a_2_2"]
    assert list(row.values()) == [1, 2, 3, 4, 5]


def test_csv_conserva_nombres_repetidos(tmp_path):
    out = tmp_path / "o.csv"
    export_pages([page(["a", "a"], [(1, 2)])], out, "csv")
    assert read_csv(out) == [["a", "a"], ["1", "2"]]


def test_cero_filas(tmp_path):
    p = page(["a", "b"], [])
    for fmt, expected in (("csv", b"a,b\r\n"), ("json", b"[]\n"), ("ndjson", b"")):
        out = tmp_path / f"o.{fmt}"
        rep = export_pages([p], out, fmt)
        assert rep.rows == 0 and out.read_bytes() == expected


def test_sin_paginas(tmp_path):
    for fmt, expected in (("csv", b""), ("json", b"[]\n"), ("ndjson", b"")):
        out = tmp_path / f"o.{fmt}"
        assert export_pages([], out, fmt).rows == 0
        assert out.read_bytes() == expected


def test_una_sola_fila(tmp_path):
    out = tmp_path / "o.json"
    export_pages([page(["a"], [(1,)])], out, "json")
    assert out.read_text() == '[\n  {"a":1}\n]\n'


@pytest.mark.parametrize("fmt", ["csv", "json", "ndjson"])
def test_paginas_de_tamanos_distintos(tmp_path, fmt):
    sizes = [3, 0, 1, 2500, 0, 1000, 1001]
    pages, n = [], 0
    for s in sizes:
        pages.append(page(["i", "t"], [(n + k, f"v{n + k}") for k in range(s)]))
        n += s
    out = tmp_path / f"o.{fmt}"
    rep = export_pages(iter(pages), out, fmt)
    assert rep.rows == n
    if fmt == "csv":
        assert read_csv(out)[1:] == [[str(i), f"v{i}"] for i in range(n)]
    else:
        rows = read_json(out) if fmt == "json" else read_ndjson(out)
        assert rows == [{"i": i, "t": f"v{i}"} for i in range(n)]


def test_csv_con_columnas_distintas_a_mitad_falla_cerrado(tmp_path):
    out = tmp_path / "o.csv"
    with pytest.raises(ExportError, match="exporta como NDJSON o JSON"):
        export_pages([page(["a"], [(1,)]), page(["zzz"], [(2,)])], out, "csv")
    assert not list(tmp_path.iterdir())


def test_columnas_nuevas_en_csv_nombran_las_claves(tmp_path):
    out = tmp_path / "o.csv"
    pages = [page(["a"], [(1,)]), page(["a", "b", "c"], [(2, 3, 4)])]
    with pytest.raises(
        ExportError, match=r"aparecieron columnas nuevas a mitad del resultado: \['b', 'c'\]"
    ):
        export_pages(pages, out, "csv")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("fmt", ["json", "ndjson"])
def test_columnas_por_pagina_en_json_y_ndjson(tmp_path, fmt):
    out = tmp_path / f"o.{fmt}"
    pages = [page(["a"], [(1,)]), page(["a", "b"], [(2, 3)]), page(["a", "b", "a"], [(4, 5, 6)])]
    rep = export_pages(pages, out, fmt)
    got = read_ndjson(out) if fmt == "ndjson" else read_json(out)
    assert rep.rows == 3
    assert got == [{"a": 1}, {"a": 2, "b": 3}, {"a": 4, "b": 5, "a_2": 6}]


def test_fecha_hora_bytes_en_csv_y_json(tmp_path):
    dt = datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo=UTC)
    row = (dt, date(2026, 1, 2), time(3, 4, 5), b"\x00\xff")
    names = ["dt", "d", "t", "b"]
    c, j = tmp_path / "o.csv", tmp_path / "o.json"
    export_pages([page(names, [row])], c, "csv")
    export_pages([page(names, [row])], j, "json")
    assert read_csv(c)[1] == [dt.isoformat(), "2026-01-02", "03:04:05", "0x00ff"]
    assert read_json(j)[0] == {
        "dt": dt.isoformat(),
        "d": "2026-01-02",
        "t": "03:04:05",
        "b": "base64:AP8=",
    }


def test_json_sin_nan_ni_infinito(tmp_path):
    out = tmp_path / "o.json"
    export_pages([page(["f"], [(float("nan"),), (float("-inf"),), (0.1,)])], out, "json")
    text = out.read_text()
    assert "NaN" not in text and "Infinity" not in text
    assert json.loads(text, parse_constant=lambda c: pytest.fail(c)) == [
        {"f": None},
        {"f": None},
        {"f": 0.1},
    ]


def test_ancho_de_fila_incorrecto_falla_sin_archivo(tmp_path):
    from tdb_export import ExportError

    with pytest.raises(ExportError, match="valores"):
        export_pages([page(["a", "b"], [(1,)])], tmp_path / "o.csv", "csv")
    assert list(tmp_path.iterdir()) == []


def test_formato_desconocido(tmp_path):
    from tdb_export import ExportError

    with pytest.raises(ExportError, match="formato"):
        export_pages([], tmp_path / "o.xml", "xml")
    assert list(tmp_path.iterdir()) == []

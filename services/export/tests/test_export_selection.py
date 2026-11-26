# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de render_selection: copia al portapapeles con valores hostiles.
import csv
import io
import json

import pytest
from tdb_export import COPY_FORMATS, FORMATS, ExportError, render_selection

HOSTILE = [
    "",
    "a,b",
    'di "x"',
    '"',
    "a\nb",
    "a\rb",
    "a\r\nb",
    "fin\n",
    "\r",
    "tab\tx",
    "a|b",
    "a\\|b",
    "x\\",
    "| --- |",
    "u v",
    "nul\x00",
    "ñ 🚀",
    "=1+1",
]
COLUMNS = ["a", "a", 'x|y\n"z"\t']
ROWS = [(v, None, v) for v in HOSTILE]


def parse(text: str, fmt: str) -> list[list[str]]:
    delimiter = "\t" if fmt == "tsv" else ","
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True))


def markdown_cells(line: str) -> list[str]:
    cells, cell, i = [], "", 0
    while i < len(line):
        if line[i] == "\\":
            cell += line[i + 1]
            i += 1
        elif line[i] == "|":
            cells.append(cell)
            cell = ""
        else:
            cell += line[i]
        i += 1
    assert cells[0] == "" and cell == ""
    return [c[1:-1] for c in cells[1:]]


def test_formatos_no_alteran_la_exportacion_a_archivo():
    assert COPY_FORMATS == ("csv", "tsv", "json", "ndjson", "markdown")
    assert FORMATS == ("csv", "json", "ndjson")


@pytest.mark.parametrize("fmt", ["csv", "tsv"])
def test_ida_y_vuelta_delimitado_con_guardia(fmt):
    out = render_selection(COLUMNS, ROWS, fmt, guard=True, null_text="-")
    want = [["'" + v if v[:1] in ("=", "\r") else v, "-", ""] for v in HOSTILE]
    for row in want:
        row[2] = row[0]
    assert parse(out, fmt) == [COLUMNS, *want]
    assert not out.endswith(("\n", "\r"))


@pytest.mark.parametrize("fmt", ["json", "ndjson"])
def test_ida_y_vuelta_json(fmt):
    out = render_selection(COLUMNS, ROWS, fmt, headers=False, null_text="-", guard=True)
    objs = json.loads(out) if fmt == "json" else [json.loads(x) for x in out.split("\n")]
    keys = ["a", "a_2", COLUMNS[2]]
    assert objs == [dict(zip(keys, r, strict=True)) for r in ROWS]
    assert not out.endswith("\n")


def test_markdown_ningun_valor_rompe_la_tabla():
    out = render_selection(COLUMNS, ROWS, "markdown", headers=False, guard=True)
    lines = out.splitlines()
    assert lines == out.split("\n") and len(lines) == len(ROWS) + 2
    assert all(len(markdown_cells(x)) == 3 for x in lines)
    assert lines[1] == "| --- | --- | --- |"
    for value, line in zip(HOSTILE, lines[2:], strict=True):
        for brk in ("\r\n", "\r", "\n", " "):
            value = value.replace(brk, "<br>")
        assert markdown_cells(line) == [value, "NULL", value]


def test_salida_exacta_y_tipos():
    cols, rows = ["n", "b", "d"], [(None, b"\x01", {"k": [True]})]
    assert render_selection(cols, rows, "csv") == 'n,b,d\n,0x01,"{""k"":[true]}"'
    assert render_selection(cols, rows, "tsv", headers=False) == '\t0x01\t"{""k"":[true]}"'
    assert render_selection(cols, rows, "markdown", null_text="a|b") == (
        '| n | b | d |\n| --- | --- | --- |\n| a\\|b | 0x01 | {"k":[true]} |'
    )
    assert render_selection(cols, rows, "json") == (
        '[\n  {"n":null,"b":"base64:AQ==","d":{"k":[true]}}\n]'
    )


@pytest.mark.parametrize("fmt", ["csv", "tsv"])
def test_guardia_no_toca_null_text_ni_numeros(fmt):
    sep = "\t" if fmt == "tsv" else ","
    out = render_selection(["=h", "n"], [(None, -5)], fmt, null_text="-", guard=True)
    assert out == f"'=h{sep}n\n-{sep}-5"


@pytest.mark.parametrize("fmt", ["csv", "tsv", "markdown"])
def test_surrogate_suelto_sale_como_interrogacion(fmt):
    out = render_selection(["a"], [("x\udcff",)], fmt, headers=False)
    out.encode("utf-8")
    assert "x?" in out


def test_sin_filas():
    got = {f: render_selection(["a", "b"], [], f) for f in COPY_FORMATS}
    assert got == {
        "csv": "a,b",
        "tsv": "a\tb",
        "json": "[]",
        "ndjson": "",
        "markdown": "| a | b |\n| --- | --- |",
    }
    assert render_selection(["a"], [], "csv", headers=False) == ""


@pytest.mark.parametrize("fmt", COPY_FORMATS)
def test_entradas_invalidas(fmt):
    with pytest.raises(ExportError, match="columnas"):
        render_selection([], [], fmt)
    with pytest.raises(ExportError, match="se esperaban 2"):
        render_selection(["a", "b"], [(1, 2), (1,)], fmt)
    with pytest.raises(ExportError, match="formato desconocido"):
        render_selection(["a"], [], fmt.upper())

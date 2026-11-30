# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de json, jsonb y arreglos que llegan como texto del servidor (ServerText).
import json
from decimal import Decimal
from enum import StrEnum

import pytest
from export_support import page
from tdb_contracts import ArrayText, JsonText
from tdb_export import export_pages, render_selection
from tdb_export.values import compact_json, csv_cell, to_jsonable

NAMES = ["j", "jb", "jbs", "ta", "ia", "n2", "na", "jba", "d"]
TA = r'{x,NULL,"a,b","q\"q","b\\s","NULL"}'
JBA = r'{"{\"k\": 2}","null"}'
NESTED = [
    {"a": 1},
    {"n": 12345678901234567890.123},
    "abc",
    ["x", None, "a,b", 'q"q', "b\\s", "NULL"],
    [1, 2],
    [[1, 2], [3, 4]],
    ["1.50", None],
    [{"k": 2}, None],
    [1],
]
NEW_LINE = (
    r'{"j":{"a":1},"jb":{"n":12345678901234567890.123},"jbs":"abc",'
    r'"ta":["x",null,"a,b","q\"q","b\\s","NULL"],"ia":[1,2],"n2":[[1,2],[3,4]],'
    r'"na":["1.50",null],"jba":[{"k":2},null],"d":[1]}'
)


def _no_parse(text):
    raise AssertionError(f"un JsonText en la raíz no se relee: {text}")


def _reference_row(parsed: list) -> tuple:
    def array(text, value):
        def parse(got):
            parsed.append(got)
            return value

        return ArrayText(text, parse)

    return (
        JsonText('{"a":\n 1}', _no_parse),
        JsonText('{"n": 12345678901234567890.123}', _no_parse),
        JsonText('"abc"', _no_parse),
        array(TA, NESTED[3]),
        array("{1,2}", NESTED[4]),
        array("{{1,2},{3,4}}", NESTED[5]),
        array("{1.50,NULL}", NESTED[6]),
        array(JBA, NESTED[7]),
        JsonText("[1]", _no_parse),
    )


def _export(tmp_path, fmt, pg, **kw) -> str:
    out = tmp_path / f"o.{fmt}"
    export_pages([pg], out, fmt, **kw)
    return out.read_bytes().decode("utf-8")


def test_referencia_ndjson_solo_cambia_el_decimal_largo(tmp_path):
    parsed: list = []
    new = _export(tmp_path, "ndjson", page(NAMES, [_reference_row(parsed)]))
    assert new == NEW_LINE + "\n"
    assert len(parsed) == 5
    old = render_selection(NAMES, [NESTED], "ndjson")
    assert old != NEW_LINE
    assert old.replace('{"n":1.2345678901234567e+19}', '{"n":12345678901234567890.123}') == NEW_LINE


@pytest.mark.parametrize("fmt", ["json", "ndjson"])
def test_copiar_como_json_sale_anidado(fmt):
    text = render_selection(NAMES, [_reference_row([])], fmt)
    assert text == (NEW_LINE if fmt == "ndjson" else f"[\n  {NEW_LINE}\n]")


def test_filas_mezcladas_columnas_repetidas_y_una_linea_por_fila(tmp_path):
    rows = [
        (1, JsonText('{\r\n\t"k": "a\\nb"\r\n}'), "x\ny"),
        (2, None, JsonText("null")),
        (3, "texto", 4),
    ]
    pg = page(["a", "a", 'q"'], rows)
    lines = [
        r'{"a":1,"a_2":{"k":"a\nb"},"q\"":"x\ny"}',
        r'{"a":2,"a_2":null,"q\"":null}',
        r'{"a":3,"a_2":"texto","q\"":4}',
    ]
    assert _export(tmp_path, "ndjson", pg) == "\n".join(lines) + "\n"
    assert _export(tmp_path, "json", pg) == "[\n  " + ",\n  ".join(lines) + "\n]\n"


def test_csv_tsv_y_markdown_llevan_el_texto_del_servidor(tmp_path):
    names = ["j", "ta"]
    row = (JsonText('{"a":\n 1}', _no_parse), ArrayText(TA, _no_parse))
    quoted_j = '"{""a"":\n 1}"'
    quoted_ta = '"' + TA.replace('"', '""') + '"'
    assert _export(tmp_path, "csv", page(names, [row])) == f"j,ta\r\n{quoted_j},{quoted_ta}\r\n"
    assert render_selection(names, [row], "csv", headers=False) == f"{quoted_j},{quoted_ta}"
    assert render_selection(names, [row], "tsv", headers=False) == f"{quoted_j}\t{quoted_ta}"
    markdown = render_selection(names, [row], "markdown").split("\n")[2]
    escaped_ta = TA.replace("\\", "\\\\")
    assert markdown == f'| {{"a":<br> 1}} | {escaped_ta} |'


def test_la_guarda_de_formulas_trata_el_texto_del_servidor_como_texto():
    value = JsonText("-5", _no_parse)
    assert csv_cell(value) == "-5" and type(csv_cell(value)) is str
    assert csv_cell(value, guard=True) == "-5"  # un número no es una fórmula
    assert csv_cell(JsonText("-1.5e-3"), guard=True) == "-1.5e-3"
    assert csv_cell(JsonText("-1+cmd"), guard=True) == "'-1+cmd"
    assert csv_cell(ArrayText("-5"), guard=True) == "'-5"
    assert csv_cell(ArrayText("{=1}"), guard=True) == "{=1}"
    assert render_selection(["j"], [(value,)], "ndjson", guard=True) == '{"j":-5}'


def test_arreglo_ilegible_y_json_dentro_de_un_contenedor():
    assert to_jsonable(ArrayText("{raro")) == "{raro"
    inner = JsonText('{"a": 1}', json.loads)
    assert render_selection(["v"], [([inner],)], "ndjson") == '{"v":[{"a":1}]}'
    assert csv_cell([inner]) == '[{"a":1}]'


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{ "a" : [ 1 , 2 ] }', '{"a":[1,2]}'),
        ('[\r\n\t"a b",\n"\\t "\r]', '["a b","\\t "]'),
        (r'["a\" b c", "d"]', r'["a\" b c","d"]'),
        (r'["x\\" , 1]', r'["x\\",1]'),
        (r'["x\\\" y" , " "]', r'["x\\\" y"," "]'),
        (r'{"\\" : "\" : "}', r'{"\\":"\" : "}'),
        ('[ "\u2028 \u2029 \u00a0 \x85" , "" ]', '["\u2028 \u2029 \u00a0 \x85",""]'),
        (r'["\u2028 \n" ]', r'["\u2028 \n"]'),
        (" -12.50e+400 ", "-12.50e+400"),
        ('{"d": 1, "d": 2}', '{"d":1,"d":2}'),
    ],
)
def test_quita_el_espacio_solo_fuera_de_las_cadenas(text, expected):
    out = compact_json(JsonText(text))
    assert out == expected and type(out) is str


@pytest.mark.parametrize(
    "text",
    [
        '["' + "a b\\\\ " * 200_000 + '"]',
        "[" + '" ",' * 200_000 + "0]",
        '"' + '\\"' * 500_000,
        '"' * 500_001 + "\\",
    ],
    ids=["cadena-1mb", "muchas-cadenas", "sin-cierre", "comillas"],
)
def test_textos_grandes_o_rotos_no_retroceden(text):
    # Un retroceso catastrófico o cuadrático agota el timeout de la prueba.
    assert compact_json(text) == text


class _MyStr(str):
    pass


class _Kind(StrEnum):
    FORMULA = "=a"


def test_los_demas_valores_salen_como_antes(tmp_path):
    names = ["s", "sub", "enum", "dict", "list", "dec", "null", "f"]
    row = (
        "=x y",
        _MyStr("{a, b}"),
        _Kind.FORMULA,
        {"k": [1, None]},
        ['{"a": 1}', 2],
        Decimal("1.50"),
        None,
        0.5,
    )
    pg = page(names, [row])
    assert _export(tmp_path, "ndjson", pg) == (
        '{"s":"=x y","sub":"{a, b}","enum":"=a","dict":{"k":[1,null]},'
        '"list":["{\\"a\\": 1}",2],"dec":"1.50","null":null,"f":0.5}\n'
    )
    assert _export(tmp_path, "csv", pg, formula_guard=True) == (
        "s,sub,enum,dict,list,dec,null,f\r\n"
        '\'=x y,"{a, b}",\'=a,"{""k"":[1,null]}","[""{\\""a\\"": 1}"",2]",1.50,,0.5\r\n'
    )

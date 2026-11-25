# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de conversión de valores: tipos del driver y tipos raros sin excepciones.
import uuid
from datetime import timedelta
from decimal import Decimal
from enum import Enum

import pytest
from export_support import page, read_csv, read_json
from tdb_export import export_pages
from tdb_export.values import csv_cell, to_jsonable


class Color(Enum):
    ROJO = "rojo"


class MalStr:
    def __str__(self):
        raise RuntimeError("no")

    __repr__ = __str__


class Mal2:
    def __str__(self):
        raise RuntimeError("no")

    def __repr__(self):
        raise RuntimeError("no")


class MiInt(int):
    pass


class MiStr(str):
    pass


def test_tipos_estables():
    assert to_jsonable(Decimal("1E+3")) == "1E+3"
    assert to_jsonable(timedelta(hours=1, seconds=2)) == "1:00:02"
    assert to_jsonable(timedelta(seconds=-1.5)) == "-0:00:01.500000"
    u = uuid.UUID(int=5)
    assert to_jsonable(u) == str(u)
    assert to_jsonable(Color.ROJO) == "rojo"
    assert to_jsonable({1: (1, b"a")}) == {"1": [1, "base64:YQ=="]}
    assert to_jsonable({3, 1, 2}) == [1, 2, 3]
    assert to_jsonable(MiInt(4)) == 4 and to_jsonable(MiStr("x")) == "x"


def test_enteros_gigantes_no_lanzan():
    big = 10**5000
    assert isinstance(to_jsonable(big), str) and isinstance(csv_cell(big), str)
    assert csv_cell(10**30) == str(10**30)


def test_objetos_raros_no_lanzan():
    assert to_jsonable(object()).startswith("<object object")
    assert to_jsonable(MalStr()) == "<MalStr>" or "MalStr" in to_jsonable(MalStr())
    assert to_jsonable(Mal2()) == "<Mal2>"
    assert csv_cell(Mal2()) == "<Mal2>"


def test_anidado_circular_y_profundo():
    a: list = []
    a.append(a)
    assert isinstance(to_jsonable(a), list)
    deep: list = []
    cur = deep
    for _ in range(500):
        nxt: list = []
        cur.append(nxt)
        cur = nxt
    assert to_jsonable(deep) is not None
    assert isinstance(csv_cell(deep), str)


def test_csv_estable_de_nan_inf_bool():
    assert [csv_cell(v) for v in (float("nan"), float("inf"), -0.0, True, None, b"\x01")] == [
        "nan",
        "inf",
        "-0.0",
        "true",
        "",
        "0x01",
    ]


def test_export_con_tipos_raros_no_lanza(tmp_path):
    row = (object(), Mal2(), 10**5000, {"a": {1, 2}}, memoryview(b"ab"), bytearray(b"z"))
    names = list("abcdef")
    c, j = tmp_path / "o.csv", tmp_path / "o.json"
    export_pages([page(names, [row])], c, "csv")
    export_pages([page(names, [row])], j, "json")
    assert len(read_csv(c)[1]) == 6 and len(read_json(j)[0]) == 6


def test_surrogate_suelto_no_rompe_la_escritura(tmp_path):
    out = tmp_path / "o.csv"
    export_pages([page(["a"], [("x\ud800y",)])], out, "csv")
    assert read_csv(out)[1] == ["x?y"]


@pytest.mark.parametrize("fmt", ["json", "ndjson"])
def test_nombres_de_columna_unicode_y_vacios(tmp_path, fmt):
    out = tmp_path / f"o.{fmt}"
    export_pages([page(["", "ñ", ""], [(1, 2, 3)])], out, fmt)
    assert '"":1' in out.read_text(encoding="utf-8") and '"_2":3' in out.read_text(encoding="utf-8")

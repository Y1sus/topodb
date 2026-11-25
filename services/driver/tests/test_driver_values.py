# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de conversión de valores del motor a tipos estables y serializables.
import json
import math
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum, IntEnum

import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, Result, make_conn
from tdb_contracts import Statement
from tdb_driver import open_driver, to_stable


class Color(Enum):
    RED = "red"


class Num(IntEnum):
    ONE = 1


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (True, True),
        (7, 7),
        (1.5, 1.5),
        ("ñ", "ñ"),
        (Decimal("12.50"), "12.50"),
        (Decimal("NaN"), "NaN"),
        (datetime(2026, 1, 2, 3, 4, 5, 123456), "2026-01-02T03:04:05.123456"),
        (datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC), "2026-01-02T03:04:05+00:00"),
        (date(2026, 1, 2), "2026-01-02"),
        (time(3, 4, 5), "03:04:05"),
        (timedelta(hours=26, minutes=3, seconds=4), "26:03:04"),
        (timedelta(hours=-1, minutes=-30), "-1:30:00"),
        (timedelta(seconds=1, microseconds=5), "0:00:01.000005"),
        (b"\x00\xffab", "0x00ff6162"),
        (bytearray(b"\x01"), "0x01"),
        (memoryview(b"\x02"), "0x02"),
        (uuid.UUID(int=1), "00000000-0000-0000-0000-000000000001"),
        (Color.RED, "red"),
        (Num.ONE, 1),
        ({"a": Decimal("1"), 2: [b"x"]}, {"a": "1", "2": ["0x78"]}),
        ((1, Decimal("2")), [1, "2"]),
        ({"b", "a"}, ["a", "b"]),
        (complex(1, 2), "(1+2j)"),
    ],
)
def test_to_stable(value, expected):
    out = to_stable(value)
    assert out == expected
    assert type(out) is type(expected)


def test_subclases_de_primitivos_se_normalizan():
    class MyStr(str): ...

    class MyInt(int): ...

    assert type(to_stable(MyStr("x"))) is str
    assert type(to_stable(MyInt(3))) is int


def test_nan_float_se_conserva():
    assert math.isnan(to_stable(float("nan")))


def test_las_filas_del_cursor_son_serializables():
    srv = FakeMySqlServer()
    row = (Decimal("1.10"), datetime(2026, 1, 1), b"\x01", timedelta(hours=1), None, 3)
    cols = [(f"c{i}", 253, "text") for i in range(len(row))]
    srv.on("SELECT x", Result(cols, [row]))
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    res = drv.execute(Statement("SELECT x")).fetch()
    assert res.rows == (("1.10", "2026-01-01T00:00:00", "0x01", "1:00:00", None, 3),)
    json.dumps(res.to_dict())

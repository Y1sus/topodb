# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de la conversión de documentos BSON a columnas y celdas estables.
import datetime as dt
import json
import re
import uuid
from decimal import Decimal

from bson import Binary, Code, DBRef, Decimal128, Int64, MaxKey, MinKey, ObjectId, Timestamp
from bson.datetime_ms import DatetimeMS
from bson.regex import Regex
from tdb_driver.mongo_rows import cell, columns_for, infer, joined_type, stable, type_name

OID = ObjectId("507f1f77bcf86cd799439011")


def test_stable_convierte_tipos_bson():
    assert stable(OID) == str(OID)
    assert stable(Int64(3)) == 3 and type(stable(Int64(3))) is int
    assert stable(Decimal128("1.5")) == "1.5"
    assert stable(Regex("a", "i")) == "/a/i"
    assert stable(Timestamp(5, 6)) == "Timestamp(5, 6)"
    assert (stable(MinKey()), stable(MaxKey())) == ("MinKey", "MaxKey")
    assert stable(Code("x")) == "x"
    assert stable(DBRef("c", OID)) == {"$ref": "c", "$id": str(OID)}
    assert stable(DatetimeMS(5)) == "5"
    assert stable(Binary(b"\x00\x01")) == "0x0001"
    assert stable(dt.datetime(2024, 1, 1, tzinfo=dt.UTC)) == "2024-01-01T00:00:00+00:00"
    u = uuid.UUID(int=1)
    assert stable(u) == str(u)
    assert stable({"a": [OID, {"b": Decimal("1")}]}) == {"a": [str(OID), {"b": "1"}]}


def test_cell_serializa_contenedores_como_json_y_deja_escalares():
    assert cell(None) is None and cell(5) == 5 and cell("é") == "é"
    text = cell({"k": [1, {"z": OID}], "é": "ñ"})
    assert json.loads(text) == {"k": [1, {"z": str(OID)}], "é": "ñ"}
    assert "ñ" in text
    assert cell([]) == "[]"


def test_type_name_cubre_los_tipos():
    cases = [
        (None, "null"), (True, "bool"), (1, "int"), (2**40, "long"), (Int64(1), "long"),
        (1.5, "double"), ("x", "string"), (OID, "objectId"), (dt.datetime.now(), "date"),
        ({}, "object"), ([], "array"), (Decimal128("1"), "decimal"), (b"x", "binData"),
        (uuid.UUID(int=0), "uuid"), (Regex("a"), "regex"), (re.compile("a"), "regex"),
        (Timestamp(1, 1), "timestamp"), (MinKey(), "minkey"),
    ]  # fmt: skip
    for value, name in cases:
        assert type_name(value) == name


def test_infer_pone_id_primero_y_cuenta_presencia():
    names, types, present = infer([{"b": 1, "_id": 1}, {"a": None, "b": "x"}])
    assert names == ["_id", "b", "a"]
    assert types["b"] == ["int", "string"] and present["b"] == 2 and present.get("a", 0) == 0
    assert present["__total__"] == 2
    assert joined_type(["null"]) == "null" and joined_type(["null", "int"]) == "int"


def test_columns_for_vacio_usa_columnas_por_defecto():
    assert [c.name for c in columns_for([])] == ["_id"]
    assert columns_for([], ()) == ()

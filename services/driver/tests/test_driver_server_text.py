# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de `json`, `jsonb` y arreglos de PostgreSQL: texto del servidor, `nested()` y filtros.
from types import SimpleNamespace

import psycopg
import pytest
from driver_fakes import PASSWORD, FakePgServer, make_conn
from psycopg.adapt import Transformer
from psycopg.pq import Format
from tdb_contracts import ArrayText, Engine, JsonText
from tdb_driver import StatementRejected, open_driver, render_filter, to_stable

JSON, JSONB, JSONB_ARRAY, TEXT_ARRAY, INT4_ARRAY = 114, 3802, 3807, 1009, 1007
LONG = '{"n": 12345678901234567890.123}'


def _load(raw, oid, data, connection=None):
    tx = Transformer(SimpleNamespace(adapters=raw.adapters, connection=connection))
    return to_stable(tx.get_loader(oid, Format.TEXT).load(data))


def test_llegan_como_texto_exacto_en_toda_conexion_y_nested_da_la_forma_de_antes():
    cases = [
        (JSON, JsonText, '{"a":\n 1}', {"a": 1}),
        (JSONB, JsonText, LONG, {"n": 1.2345678901234567e19}),
        (JSONB, JsonText, '"abc"', "abc"),
        (TEXT_ARRAY, ArrayText, '{x,NULL,"a,b","NULL"}', ["x", None, "a,b", "NULL"]),
        (INT4_ARRAY, ArrayText, "[0:1]={7,8}", [7, 8]),
        # Los elementos de `jsonb[]` no deben salir como texto en `nested()`.
        (JSONB_ARRAY, ArrayText, '{"{\\"k\\": 2}","null"}', [{"k": 2}, None]),
    ]
    globals_before = [psycopg.adapters.get_loader(c[0], Format.TEXT) for c in cases]
    srv = FakePgServer()
    drv = open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    drv.use_database("otra")
    assert len(srv.connections) == 2
    for raw in srv.connections:
        for oid, kind, text, nested in cases:
            value = _load(raw, oid, text.encode())
            assert (type(value), str(value), value.nested()) == (kind, text, nested)
    assert [psycopg.adapters.get_loader(c[0], Format.TEXT) for c in cases] == globals_before


def test_bytes_ajenos_a_la_codificacion_no_rompen_la_carga():
    """SQL_ASCII admite cualquier byte: esa celda se ve como binario en vez de fallar."""
    srv = FakePgServer()
    open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    raw = srv.connections[0]
    ascii_conn = SimpleNamespace(info=SimpleNamespace(encoding="ascii"))
    assert _load(raw, JSONB, b'"\xe1"', ascii_conn) == "0x22e122"
    good = _load(raw, JSONB, '"á"'.encode(), ascii_conn)
    assert (type(good), str(good), good.nested()) == (JsonText, '"á"', "á")


def test_nested_devuelve_el_texto_si_psycopg_no_puede_leerlo():
    srv = FakePgServer()
    open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    value = _load(srv.connections[0], JSONB, b"9" * 5000)
    assert value.nested() == "9" * 5000


@pytest.mark.parametrize(
    ("text", "literal"),
    [
        (LONG, f"'{LONG}'"),
        ('"abc"', "'\"abc\"'"),
        ('{"a":\n "o\'k"}', "E'{\"a\":\\n \"o''k\"}'"),
        ('"\\\\"', "E'\"\\\\\\\\\"'"),
    ],
)
def test_el_filtro_json_usa_el_texto_del_servidor_sin_codificarlo_otra_vez(text, literal):
    where = render_filter(Engine.POSTGRESQL, "c", [JsonText(text), None], column_type="jsonb")
    assert where == f'("c"::jsonb = {literal} OR "c" IS NULL)'


@pytest.mark.parametrize(
    ("engine", "value", "kind"),
    [
        (Engine.POSTGRESQL, ArrayText("{a}"), "text[]"),
        (Engine.POSTGRESQL, ArrayText("{a}"), ""),
        (Engine.POSTGRESQL, ArrayText("{1}"), "jsonb"),
        (Engine.POSTGRESQL, ArrayText("{}"), "bytea"),
        (Engine.POSTGRESQL, JsonText('"abc"'), ""),
        (Engine.POSTGRESQL, JsonText("1"), "text"),
    ],
)
def test_el_filtro_rechaza_arreglos_y_json_fuera_de_su_columna(engine, value, kind):
    with pytest.raises(StatementRejected, match="arreglo|documento JSON|binario"):
        render_filter(engine, "c", [value], column_type=kind)

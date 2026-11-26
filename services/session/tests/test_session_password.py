# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de store_password, has_password y forget_password con llavero falso.
# ruff: noqa: S105, S106
import logging

import pytest
from phase5_fakes import DeletingStore
from remember_fakes import WritableStore
from session_fakes import PASSWORD, Rig
from tdb_contracts import SecretRef
from tdb_session import (
    SecretStoreError,
    forget_password,
    has_password,
    store_password,
)
from test_session_proxy_tls import PROXY_PW, conn

SECRET = "pw-ultra-secreta-123"


def test_guardar_leer_y_olvidar():
    store = DeletingStore()
    assert has_password("tdb/dev-db", secret_store=store) is False
    store_password("tdb/dev-db", SECRET, secret_store=store)
    assert store.values == {"tdb/dev-db": SECRET}
    assert has_password(SecretRef("tdb/dev-db"), secret_store=store) is True
    assert forget_password("tdb/dev-db", store_factory=lambda: store) is True
    assert has_password("tdb/dev-db", secret_store=store) is False


def test_forget_acepta_la_referencia_del_proxy_y_de_la_conexion():
    store = DeletingStore({"tdb/dev-db-proxy": PROXY_PW, "tdb/dev-db": PASSWORD})
    c = conn()
    assert forget_password(c.tunnel.proxy.secret_ref, store_factory=lambda: store) is True
    assert forget_password("tdb/dev-db-proxy", store_factory=lambda: store) is False
    assert forget_password(c, store_factory=lambda: store) is True
    assert forget_password("no-valida", store_factory=lambda: store) is False


@pytest.mark.parametrize("value", ["", "ab\x00cd", None, 123])
def test_valor_invalido_se_rechaza_sin_tocar_el_llavero(value):
    store = WritableStore()
    with pytest.raises(SecretStoreError):
        store_password("tdb/dev-db", value, secret_store=store)
    assert store.log == [] and store.values == {}


@pytest.mark.parametrize("ref", ["dev-db", "tdb/", "tdb/Mayus", "", None])
def test_referencia_invalida_se_rechaza(ref):
    store = WritableStore()
    with pytest.raises(SecretStoreError, match="referencia"):
        store_password(ref, SECRET, secret_store=store)
    assert store.log == []


def test_llavero_no_disponible_o_roto_da_error_claro_sin_el_valor(caplog):
    caplog.set_level(logging.DEBUG)
    for store in (
        WritableStore(unavailable=True),
        WritableStore(set_error=RuntimeError(f"fallo con {SECRET}")),
    ):
        with pytest.raises(SecretStoreError) as info:
            store_password("tdb/dev-db", SECRET, secret_store=store)
        assert SECRET not in str(info.value) and SECRET not in repr(info.value.args)
        assert info.value.__cause__ is None and info.value.__context__ is None
        assert store.values == {}
    assert SECRET not in caplog.text
    assert has_password("tdb/dev-db", secret_store=WritableStore(unavailable=True)) is False


def test_guardar_con_store_password_y_abrir_con_el_secret_ref_del_contrato():
    store = WritableStore()
    c = conn()
    store_password(c.secret_ref, PASSWORD, secret_store=store)
    store_password(c.tunnel.proxy.secret_ref, PROXY_PW, secret_store=store)
    rig = Rig()
    session = rig.open(c, store=store)
    assert rig.tunnel_calls == [("dev-db", PROXY_PW)]
    session.close()

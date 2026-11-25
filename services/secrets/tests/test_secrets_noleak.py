# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: el valor nunca aparece en logs DEBUG ni en excepciones.
import logging
import traceback

import pytest
from secrets_fakes import LeakyKeyring, MemoryKeyring
from tdb_contracts import SecretRef
from tdb_secrets import SecretsError, SecretStore, SecretsUnavailable, resolve

REF = SecretRef("tdb/prod-main")
VALUE = "TOP-SECRET-9f3a\"quote'\nnl"


def test_full_cycle_logs_have_no_value(caplog):
    caplog.set_level(logging.DEBUG)
    store = SecretStore(MemoryKeyring())
    store.set(REF, VALUE)
    store.get(REF)
    store.set(REF, VALUE + "2")
    resolve(store, REF)
    store.delete(REF)
    store.delete(REF)
    resolve(store, REF, prompt=lambda: VALUE)
    assert caplog.records
    assert "TOP-SECRET" not in caplog.text
    for rec in caplog.records:
        assert "TOP-SECRET" not in rec.getMessage()
        assert "TOP-SECRET" not in repr(rec.args)


@pytest.mark.parametrize("op", ["set", "get"])
def test_backend_error_does_not_leak(caplog, op):
    caplog.set_level(logging.DEBUG)
    backend = LeakyKeyring()
    backend.data[("tdb", REF.ref)] = VALUE
    store = SecretStore(backend)
    with pytest.raises(SecretsUnavailable) as ei:
        store.set(REF, VALUE) if op == "set" else store.get(REF)
    exc = ei.value
    rendered = "".join(traceback.format_exception(exc))
    assert "TOP-SECRET" not in str(exc)
    assert "TOP-SECRET" not in repr(exc)
    assert "TOP-SECRET" not in rendered
    assert exc.__cause__ is None and exc.__context__ is None
    assert "TOP-SECRET" not in caplog.text


def test_validation_errors_do_not_leak():
    store = SecretStore(MemoryKeyring())
    with pytest.raises(TypeError) as ei:
        store.set(REF, b"TOP-SECRET")
    assert "TOP-SECRET" not in str(ei.value) + repr(ei.value)


def test_prompt_error_does_not_leak():
    store = SecretStore(LeakyKeyring())
    with pytest.raises(SecretsError) as ei:
        resolve(store, REF, prompt=lambda: "")
    assert "TOP-SECRET" not in str(ei.value) + repr(ei.value)

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de resolve(): store, fallback a prompt y que el prompt no guarda.
import pytest
from keyring.backends import fail
from tdb_contracts import SecretRef
from tdb_secrets import SecretNotFound, SecretsError, SecretStore, SecretsUnavailable, resolve

REF = SecretRef("tdb/prod-main")


def _no_prompt():
    raise AssertionError("no debía llamarse al prompt")


def test_store_ok_ignores_prompt(backend):
    store = SecretStore(backend)
    store.set(REF, "delstore")
    assert resolve(store, REF, _no_prompt).reveal() == "delstore"


def test_store_down_with_prompt():
    got = resolve(SecretStore(fail.Keyring()), REF, lambda: "tecleado")
    assert got.reveal() == "tecleado"


def test_store_down_without_prompt():
    with pytest.raises(SecretsUnavailable):
        resolve(SecretStore(fail.Keyring()), REF)


def test_missing_with_prompt_does_not_save(backend):
    store = SecretStore(backend)
    assert resolve(store, REF, lambda: "tecleado").reveal() == "tecleado"
    assert backend.data == {}
    assert store.get(REF) is None


def test_missing_without_prompt(backend):
    with pytest.raises(SecretNotFound):
        resolve(SecretStore(backend), REF)


@pytest.mark.parametrize("bad", ["", None, 5])
def test_prompt_bad_value(backend, bad):
    with pytest.raises(SecretsError):
        resolve(SecretStore(backend), REF, lambda: bad)

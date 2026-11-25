# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de SecretStore: set/get/delete, sobrescritura y backends caídos.
import pytest
from keyring.backends import fail
from secrets_fakes import MemoryKeyring
from tdb_contracts import SecretRef
from tdb_secrets import SERVICE, Secret, SecretStore, SecretsUnavailable

REF = SecretRef("tdb/prod-main")


def test_set_get_roundtrip(backend):
    store = SecretStore(backend)
    store.set(REF, "s3cr3t")
    got = store.get(REF)
    assert isinstance(got, Secret) and got.reveal() == "s3cr3t"
    assert backend.data == {(SERVICE, "tdb/prod-main"): "s3cr3t"}


def test_get_missing_is_none(backend):
    assert SecretStore(backend).get(REF) is None


def test_overwrite(backend):
    store = SecretStore(backend)
    store.set(REF, "uno")
    store.set(REF, "dos")
    assert store.get(REF).reveal() == "dos"


def test_delete_and_idempotent(backend):
    store = SecretStore(backend)
    store.set(REF, "x1")
    store.delete(REF)
    assert store.get(REF) is None
    store.delete(REF)
    store.delete(SecretRef("tdb/otro"))


def test_refs_are_isolated(backend):
    store = SecretStore(backend)
    store.set(REF, "a1")
    store.set(SecretRef("tdb/b"), "b1")
    store.delete(REF)
    assert store.get(SecretRef("tdb/b")).reveal() == "b1"


@pytest.mark.parametrize("bad", [None, 123, b"x"])
def test_set_rejects_non_str(backend, bad):
    with pytest.raises(TypeError):
        SecretStore(backend).set(REF, bad)


def test_set_rejects_empty(backend):
    with pytest.raises(ValueError):
        SecretStore(backend).set(REF, "")


def test_fail_backend_is_unavailable():
    store = SecretStore(fail.Keyring())
    for call in (lambda: store.get(REF), lambda: store.set(REF, "x1"), lambda: store.delete(REF)):
        with pytest.raises(SecretsUnavailable, match="keyring"):
            call()


def test_default_backend_without_keyring(monkeypatch):
    monkeypatch.setattr("keyring.get_keyring", lambda: fail.Keyring())
    with pytest.raises(SecretsUnavailable):
        SecretStore().get(REF)


def test_default_backend_used_when_available(monkeypatch):
    mem = MemoryKeyring()
    monkeypatch.setattr("keyring.get_keyring", lambda: mem)
    store = SecretStore()
    store.set(REF, "viaje1")
    assert mem.data[(SERVICE, REF.ref)] == "viaje1"

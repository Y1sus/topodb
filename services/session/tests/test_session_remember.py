# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de «Recordar la contraseña»: guardado tras READY, eventos y ausencia de secretos en logs.
# ruff: noqa: S105, S106
from __future__ import annotations

import logging

import pytest
from remember_fakes import WritableStore
from session_fakes import PASSWORD, Rig, connect_error, connection
from tdb_contracts import SecretRef
from tdb_secrets import SecretsUnavailable
from tdb_session import (
    ConnectFailed,
    PasswordAnswer,
    SecretNotSaved,
    SecretSaved,
    SessionState,
    StateChanged,
    open_session,
)

NEW = "pw-nueva-del-dialogo"


def _open(rig: Rig, store, answer, conn=None):
    return rig.open(conn or connection("none"), store=store, prompt=lambda: answer)


def _kinds(rig: Rig) -> list[str]:
    return [type(e).__name__ for e in rig.events if isinstance(e, (SecretSaved, SecretNotSaved))]


def test_remember_true_guarda_despues_de_ready_y_emite_secret_saved():
    store, rig = WritableStore({}), Rig()
    _open(rig, store, PasswordAnswer(NEW, remember=True))
    assert store.sets == [("tdb/dev-db", NEW)]
    saved = rig.of(SecretSaved)
    assert [e.ref for e in saved] == ["tdb/dev-db"] and not rig.of(SecretNotSaved)
    ready = rig.events.index(StateChanged(SessionState.READY))
    assert rig.events.index(saved[0]) > ready
    assert rig.driver_calls[0]["password"] == NEW


def test_se_guarda_solo_con_la_conexion_ya_lista():
    store, rig = WritableStore({}), Rig()
    seen: list[int] = []
    orig = store.set

    def spy(ref, value):
        seen.append(len(rig.drivers))
        orig(ref, value)

    store.set = spy  # type: ignore[method-assign]
    _open(rig, store, PasswordAnswer(NEW, remember=True))
    assert seen == [1]


def test_remember_con_fallo_de_conexion_no_guarda_nada():
    store, rig = WritableStore({}), Rig(driver_fail=[connect_error()])
    with pytest.raises(ConnectFailed):
        _open(rig, store, PasswordAnswer(NEW, remember=True))
    assert store.sets == [] and "set" not in store.log and _kinds(rig) == []


def test_remember_con_fallo_del_tunel_no_guarda():
    store, rig = WritableStore({}), Rig(tunnel_fail_open=True)
    with pytest.raises(ConnectFailed):
        rig.open(connection("ssh"), store=store, prompt=lambda: PasswordAnswer(NEW, True))
    assert store.sets == [] and _kinds(rig) == []


def test_remember_false_no_guarda_ni_emite():
    store, rig = WritableStore({}), Rig()
    _open(rig, store, PasswordAnswer(NEW, remember=False))
    assert store.sets == [] and _kinds(rig) == []
    assert rig.driver_calls[0]["password"] == NEW


def test_prompt_que_devuelve_str_no_guarda():
    store, rig = WritableStore({}), Rig()
    _open(rig, store, NEW)
    assert store.sets == [] and _kinds(rig) == []
    assert rig.driver_calls[0]["password"] == NEW


def test_sin_secret_ref_emite_not_saved_y_la_sesion_sigue_abierta():
    store, rig = WritableStore({}), Rig()
    s = _open(rig, store, PasswordAnswer(NEW, True), connection("none", secret=False))
    assert store.sets == [] and s.state is SessionState.READY
    (ev,) = rig.of(SecretNotSaved)
    assert "secret_ref" in ev.reason and NEW not in ev.reason
    assert not rig.of(SecretSaved)


def test_store_caido_emite_not_saved_y_conecta_con_la_contrasena_del_prompt():
    store, rig = WritableStore({}, unavailable=True), Rig()
    s = _open(rig, store, PasswordAnswer(NEW, True))
    assert s.state is SessionState.READY and rig.driver_calls[0]["password"] == NEW
    (ev,) = rig.of(SecretNotSaved)
    assert "no está disponible" in ev.reason and NEW not in ev.reason


@pytest.mark.parametrize(
    "error", [RuntimeError(f"boom {NEW}"), SecretsUnavailable("keyring cayó"), OSError(NEW)]
)
def test_set_que_falla_emite_not_saved_sin_el_secreto(error):
    store, rig = WritableStore({}, set_error=error), Rig()
    s = _open(rig, store, PasswordAnswer(NEW, True))
    assert s.state is SessionState.READY
    (ev,) = rig.of(SecretNotSaved)
    assert NEW not in ev.reason and NEW not in repr(rig.events)
    assert not rig.of(SecretSaved) and store.sets == []


def test_contrasena_vacia_con_remember_no_se_guarda():
    store, rig = WritableStore({}), Rig()
    _open(rig, store, PasswordAnswer("", True))
    assert store.sets == []
    (ev,) = rig.of(SecretNotSaved)
    assert "contraseña" in ev.reason


def test_contrasena_ya_en_el_store_no_invoca_el_prompt_ni_vuelve_a_guardar():
    store, rig = WritableStore({"tdb/dev-db": PASSWORD}), Rig()
    calls: list[int] = []

    def prompt():
        calls.append(1)
        return PasswordAnswer(NEW, True)

    rig.open(connection("none"), store=store, prompt=prompt)
    assert calls == [] and store.sets == [] and _kinds(rig) == []
    assert rig.driver_calls[0]["password"] == PASSWORD


def test_reconnect_reutiliza_el_secreto_sin_volver_a_guardar():
    store, rig = WritableStore({}), Rig()
    s = _open(rig, store, PasswordAnswer(NEW, True))
    s.reconnect()
    assert store.sets == [("tdb/dev-db", NEW)] and len(rig.of(SecretSaved)) == 1
    assert rig.driver_calls[1]["password"] == NEW


def test_secrets_none_crea_el_store_por_defecto_con_la_fabrica():
    store, rig = WritableStore({}), Rig()
    made: list[int] = []

    def factory():
        made.append(1)
        return store

    open_session(
        connection("none"),
        *_env(),
        secrets=None,
        password_prompt=lambda: PasswordAnswer(NEW, True),
        on_event=rig.events.append,
        tunnel_factory=rig.tunnel_factory,
        driver_factory=rig.driver_factory,
        store_factory=factory,
    )
    assert made == [1] and store.sets == [("tdb/dev-db", NEW)]


def _env():
    from session_fakes import ENV, POLICY_OPEN

    return ENV, POLICY_OPEN


def test_secrets_none_con_backend_caido_cae_al_prompt_sin_error():
    rig = Rig()
    store = WritableStore({}, unavailable=True)
    s = open_session(
        connection("none"),
        *_env(),
        secrets=None,
        password_prompt=lambda: PasswordAnswer(NEW, True),
        on_event=rig.events.append,
        tunnel_factory=rig.tunnel_factory,
        driver_factory=rig.driver_factory,
        store_factory=lambda: store,
    )
    assert s.state is SessionState.READY and rig.driver_calls[0]["password"] == NEW
    assert len(rig.of(SecretNotSaved)) == 1


def test_secrets_none_cuya_fabrica_falla_cae_al_prompt():
    def broken():
        raise RuntimeError("sin dbus")

    rig = Rig()
    s = open_session(
        connection("none"),
        *_env(),
        secrets=None,
        password_prompt=lambda: PasswordAnswer(NEW, True),
        on_event=rig.events.append,
        tunnel_factory=rig.tunnel_factory,
        driver_factory=rig.driver_factory,
        store_factory=broken,
    )
    assert s.state is SessionState.READY
    assert len(rig.of(SecretNotSaved)) == 1


def test_store_por_defecto_real_es_secretstore_sin_tocar_el_llavero():
    import inspect

    from tdb_secrets import SecretStore

    assert inspect.signature(open_session).parameters["store_factory"].default is SecretStore


def test_ningun_secreto_en_logs_eventos_ni_excepciones(caplog):
    caplog.set_level(logging.DEBUG)
    for store in (
        WritableStore({}),
        WritableStore({}, unavailable=True),
        WritableStore({}, set_error=RuntimeError(NEW)),
    ):
        rig = Rig()
        s = _open(rig, store, PasswordAnswer(NEW, True))
        s.close()
        assert NEW not in repr(rig.events)
    rig = Rig(driver_fail=[RuntimeError(f"fallo {NEW}")])
    with pytest.raises(ConnectFailed) as info:
        _open(rig, WritableStore({}), PasswordAnswer(NEW, True))
    assert NEW not in str(info.value) and NEW not in repr(info.value)
    assert NEW not in caplog.text


def test_repr_de_password_answer_oculta_el_valor():
    assert NEW not in repr(PasswordAnswer(NEW, True))
    assert SecretRef("tdb/dev-db").ref == "tdb/dev-db"

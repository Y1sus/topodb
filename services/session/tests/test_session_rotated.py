# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de la contraseña guardada que rota y de forget_password, sin tocar el llavero real.
# ruff: noqa: S105, S106
import logging

import pytest
from phase5_fakes import DeletingStore, Rig5
from remember_fakes import WritableStore
from session_fakes import PASSWORD, connection
from tdb_contracts import SecretRef
from tdb_driver import ConnectError
from tdb_session import (
    ConnectCancelled,
    ConnectFailed,
    PasswordAnswer,
    PasswordCancelled,
    SecretNotSaved,
    SecretSaved,
    SessionState,
    StateChanged,
    StoredPasswordRejected,
    forget_password,
)

NEW = "pw-nueva-rotada"
AUTH = [
    ConnectError("Access denied", code=1045, sqlstate="28000"),
    ConnectError("auth plugin", code=1698),
    ConnectError("sin código", sqlstate="28000"),
    ConnectError("password authentication failed", sqlstate="28P01"),
]
NOT_AUTH = [
    ConnectError("host caído"),
    ConnectError("unknown database", code=1049, sqlstate="42000"),
    ConnectError("timeout", code=2003),
    ConnectError("sin permiso", sqlstate="42501"),
    OSError("túnel"),
    RuntimeError("1045 Access denied"),
]


def go(fail, answers, store=None, conn=None, **kw):
    rig = Rig5(driver_fail=list(fail))
    store = WritableStore({"tdb/dev-db": PASSWORD}) if store is None else store
    asked = []

    def prompt():
        asked.append(1)
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    s = rig.open(conn or connection("none"), store=store, prompt=prompt, **kw)
    return rig, store, asked, s


@pytest.mark.parametrize("err", AUTH)
def test_auth_rechazada_con_secreto_del_llavero_pregunta_una_vez_y_conecta(err):
    rig, store, asked, s = go([err], [NEW])
    assert s.state is SessionState.READY and len(asked) == 1
    rejected = rig.of(StoredPasswordRejected)
    assert [e.ref for e in rejected] == ["tdb/dev-db"]
    assert [c["password"] for c in rig.driver_calls] == [PASSWORD, NEW]
    assert store.sets == [] and not rig.of(SecretSaved)
    assert rig.events.index(rejected[0]) < rig.events.index(StateChanged(SessionState.READY))


def test_remember_sobrescribe_el_valor_guardado_tras_ready():
    rig, store, asked, s = go([AUTH[0]], [PasswordAnswer(NEW, remember=True)])
    assert store.sets == [("tdb/dev-db", NEW)] and store.values["tdb/dev-db"] == NEW
    saved = rig.of(SecretSaved)
    assert [e.ref for e in saved] == ["tdb/dev-db"]
    assert rig.events.index(saved[0]) > rig.events.index(StateChanged(SessionState.READY))


def test_segundo_intento_con_remember_pero_fallido_no_sobrescribe():
    rig = Rig5(driver_fail=[AUTH[0], AUTH[0]])
    store = WritableStore({"tdb/dev-db": PASSWORD})
    with pytest.raises(ConnectFailed) as info:
        rig.open(connection("none"), store=store, prompt=lambda: PasswordAnswer(NEW, remember=True))
    assert type(info.value) is ConnectFailed
    assert store.sets == [] and store.values["tdb/dev-db"] == PASSWORD
    assert len(rig.of(StoredPasswordRejected)) == 1 and len(rig.driver_calls) == 2
    assert NEW not in str(info.value)


def test_segundo_intento_fallido_pregunta_solo_una_vez_y_cierra():
    rig, store = (
        Rig5(driver_fail=[AUTH[0], AUTH[0], AUTH[0]]),
        WritableStore({"tdb/dev-db": PASSWORD}),
    )
    asked = []
    with pytest.raises(ConnectFailed):
        rig.open(connection("none"), store=store, prompt=lambda: asked.append(1) or NEW)
    assert len(asked) == 1 and len(rig.driver_calls) == 2 and rig.drivers == []
    assert rig.events[-1] == StateChanged(SessionState.CLOSED, rig.events[-1].message)


def test_prompt_cancelado_en_la_rotacion_es_connect_cancelled():
    rig = Rig5(driver_fail=[AUTH[0]])
    with pytest.raises(ConnectCancelled):
        rig.open(
            connection("none"),
            store=WritableStore({"tdb/dev-db": PASSWORD}),
            prompt=lambda: (_ for _ in ()).throw(PasswordCancelled()),
        )
    assert len(rig.of(StoredPasswordRejected)) == 1 and len(rig.driver_calls) == 1
    assert rig.events[-1].state is SessionState.CLOSED


@pytest.mark.parametrize("err", NOT_AUTH)
def test_fallo_que_no_es_de_autenticacion_no_pregunta(err):
    rig = Rig5(driver_fail=[err])
    asked = []
    with pytest.raises(ConnectFailed):
        rig.open(
            connection("none"),
            store=WritableStore({"tdb/dev-db": PASSWORD}),
            prompt=lambda: asked.append(1) or NEW,
        )
    assert asked == [] and not rig.of(StoredPasswordRejected) and len(rig.driver_calls) == 1


def test_sin_prompt_se_mantiene_el_error_actual():
    rig = Rig5(driver_fail=[AUTH[0]])
    with pytest.raises(ConnectFailed) as info:
        rig.open(connection("none"), store=WritableStore({"tdb/dev-db": PASSWORD}))
    assert type(info.value) is ConnectFailed and "no se pudo conectar" in str(info.value)
    assert not rig.of(StoredPasswordRejected) and len(rig.driver_calls) == 1


def test_contrasena_del_prompt_rechazada_no_se_reintenta():
    rig = Rig5(driver_fail=[AUTH[0]])
    asked = []
    with pytest.raises(ConnectFailed):
        rig.open(
            connection("none"),
            store=WritableStore({}),
            prompt=lambda: asked.append(1) or NEW,
        )
    assert len(asked) == 1 and not rig.of(StoredPasswordRejected)


def test_con_tunel_ssh_el_segundo_intento_reabre_el_tunel():
    rig, store, asked, s = go([AUTH[0]], [NEW], conn=connection("ssh"))
    assert s.state is SessionState.READY and len(rig.tunnels) == 2
    assert rig.tunnels[0].closed and not rig.tunnels[1].closed


def test_el_error_de_auth_con_el_secreto_viejo_no_filtra_nada(caplog):
    caplog.set_level(logging.DEBUG)
    err = ConnectError(f"Access denied {PASSWORD}", code=1045)
    rig, store, asked, s = go([err], [NEW])
    blob = repr(rig.events) + caplog.text
    assert PASSWORD not in blob and NEW not in blob


def test_error_final_tras_rotar_no_contiene_ninguna_contrasena():
    rig = Rig5(driver_fail=[AUTH[0], ConnectError(f"denegado {NEW}", code=1045)])
    with pytest.raises(ConnectFailed) as info:
        rig.open(
            connection("none"), store=WritableStore({"tdb/dev-db": PASSWORD}), prompt=lambda: NEW
        )
    assert NEW not in str(info.value) and PASSWORD not in str(info.value)


def test_remember_sin_ref_o_vacio_emite_not_saved():
    rig, store, asked, s = go([AUTH[0]], [PasswordAnswer("", remember=True)])
    assert [type(e) for e in rig.events if isinstance(e, (SecretSaved, SecretNotSaved))] == [
        SecretNotSaved
    ]


def test_reconnect_no_pide_contrasena():
    rig, store, asked, s = go([], [])
    rig.driver_fail.append(AUTH[0])
    with pytest.raises(ConnectFailed) as info:
        s.reconnect()
    assert type(info.value) is ConnectFailed and asked == []


def test_forget_password_borra_es_idempotente_y_no_lanza():
    conn = connection("none")
    store = DeletingStore({"tdb/dev-db": PASSWORD})
    assert forget_password(conn, store_factory=lambda: store) is True
    assert store.deleted == ["tdb/dev-db"] and "tdb/dev-db" not in store.values
    assert forget_password(conn, store_factory=lambda: store) is False
    assert store.deleted == ["tdb/dev-db"]


def test_forget_password_sin_referencia_sin_llavero_o_con_fallos():
    assert forget_password(connection("none", secret=False), store_factory=lambda: 1 / 0) is False
    conn = connection("none")
    assert forget_password(conn, store_factory=lambda: 1 / 0) is False
    assert forget_password(conn, store_factory=lambda: DeletingStore({}, unavailable=True)) is False
    broken = DeletingStore({"tdb/dev-db": PASSWORD}, delete_error=RuntimeError("x"))
    assert forget_password(conn, store_factory=lambda: broken) is False
    assert SecretRef("tdb/dev-db").ref == conn.secret_ref.ref

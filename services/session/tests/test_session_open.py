# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de apertura de sesión: orden de la cadena, fallos a medias y secretos fuera de mensajes.
# ruff: noqa: S105, S106
import logging
from dataclasses import replace

import pytest
from session_fakes import (
    ENV,
    PASSPHRASE,
    PASSWORD,
    POLICY_OPEN,
    POLICY_RO,
    FakeStore,
    Rig,
    connect_error,
    connection,
)
from tdb_contracts import Policy
from tdb_session import (
    ConnectCancelled,
    ConnectFailed,
    PasswordCancelled,
    SessionState,
    StateChanged,
    TunnelEvent,
    open_session,
)


def test_cadena_tunel_luego_driver_y_estado_ready():
    rig = Rig()
    s = rig.open()
    assert rig.order == ["tunnel.open", "driver.open"]
    assert s.state is SessionState.READY
    call = rig.driver_calls[0]
    assert call["password"] == PASSWORD
    assert call["endpoint"] == ("127.0.0.1", 40001)
    assert call["autocommit"] is True
    assert call["connect_timeout"] == 10.0
    states = [e.state for e in rig.of(StateChanged)]
    assert states == [SessionState.CONNECTING, SessionState.READY]


def test_read_only_de_la_politica_llega_al_driver_factory():
    rig = Rig()
    s = rig.open(policy=POLICY_RO)
    assert rig.driver_calls[0]["read_only"] is True
    assert s.read_only is True
    rig2 = Rig()
    assert rig2.open().read_only is False
    assert rig2.driver_calls[0]["read_only"] is False


def test_connect_timeout_y_fetch_size_configurables():
    rig = Rig()
    rig.open(connect_timeout=3.5)
    assert rig.driver_calls[0]["connect_timeout"] == 3.5
    with pytest.raises(ValueError):
        Rig().open(fetch_size=0)
    with pytest.raises(ValueError):
        Rig().open(connect_timeout=0)


def test_sin_tunel_no_llama_a_la_fabrica_y_endpoint_es_none():
    rig = Rig()
    rig.open(connection(tunnel="none"))
    assert rig.tunnel_calls == []
    assert rig.driver_calls[0]["endpoint"] is None


def test_passphrase_del_almacen_solo_con_ssh():
    store = FakeStore({"tdb/dev-db": PASSWORD, "tdb/dev-db-ssh": PASSPHRASE})
    rig = Rig()
    rig.open(store=store)
    assert rig.tunnel_calls == [("dev-db", PASSPHRASE)]
    rig2 = Rig()
    rig2.open(store=FakeStore({"tdb/dev-db": PASSWORD}))
    assert rig2.tunnel_calls == [("dev-db", None)]
    store3 = FakeStore({"tdb/dev-db": PASSWORD})
    Rig().open(connection(tunnel="none"), store=store3)
    assert "tdb/dev-db-ssh" not in store3.requested


def test_eventos_del_tunel_se_reenvian():
    rig = Rig()
    rig.open()
    events = rig.of(TunnelEvent)
    assert [(e.kind, e.message) for e in events] == [("opened", "túnel abierto")]


def test_fallo_al_abrir_tunel_no_abre_driver_y_cierra_el_tunel():
    rig = Rig(tunnel_fail_open=True)
    store = FakeStore({"tdb/dev-db": PASSWORD, "tdb/dev-db-ssh": PASSPHRASE})
    with pytest.raises(ConnectFailed) as info:
        rig.open(store=store)
    assert "driver.open" not in rig.order
    assert rig.tunnels[0].closed
    assert info.value.__context__ is None and info.value.__cause__ is None
    assert PASSPHRASE not in str(info.value)


def test_fallo_de_la_fabrica_del_tunel():
    rig = Rig(tunnel_fail_make=True)
    store = FakeStore({"tdb/dev-db": PASSWORD, "tdb/dev-db-ssh": PASSPHRASE})
    with pytest.raises(ConnectFailed) as info:
        rig.open(store=store)
    assert PASSPHRASE not in str(info.value)
    assert rig.driver_calls == []


def test_fallo_del_driver_cierra_el_tunel_abierto():
    rig = Rig(driver_fail=[connect_error()])
    with pytest.raises(ConnectFailed) as info:
        rig.open()
    assert rig.order == ["tunnel.open", "driver.open", "tunnel.close"]
    assert "acceso denegado" in str(info.value)
    assert rig.events[-1] == StateChanged(SessionState.CLOSED, str(info.value))


def test_fallo_del_driver_con_secreto_en_el_mensaje_se_redacta(caplog):
    leak = RuntimeError(f"fallo con {PASSWORD} y {PASSPHRASE}")
    store = FakeStore({"tdb/dev-db": PASSWORD, "tdb/dev-db-ssh": PASSPHRASE})
    caplog.set_level(logging.DEBUG)
    rig = Rig(driver_fail=[leak])
    with pytest.raises(ConnectFailed) as info:
        rig.open(store=store)
    exc = info.value
    for text in (str(exc), repr(exc), caplog.text, repr(rig.events)):
        assert PASSWORD not in text and PASSPHRASE not in text
    assert exc.__context__ is None and exc.__cause__ is None


def test_contrasena_ni_passphrase_aparecen_en_logs_ni_eventos_en_el_camino_feliz(caplog):
    caplog.set_level(logging.DEBUG)
    rig = Rig()
    store = FakeStore({"tdb/dev-db": PASSWORD, "tdb/dev-db-ssh": PASSPHRASE})
    s = rig.open(store=store)
    s.close()
    assert PASSWORD not in caplog.text and PASSPHRASE not in caplog.text
    assert PASSWORD not in repr(rig.events) and PASSWORD not in repr(s)


def test_prompt_cuando_no_hay_secreto_guardado_y_no_se_guarda():
    store = FakeStore({})
    rig = Rig()
    rig.open(store=store, prompt=lambda: "del-prompt")
    assert rig.driver_calls[0]["password"] == "del-prompt"
    assert store.values == {}


def test_prompt_cuando_el_keyring_no_esta_disponible():
    rig = Rig()
    rig.open(store=FakeStore(unavailable=True), prompt=lambda: "del-prompt")
    assert rig.driver_calls[0]["password"] == "del-prompt"


def test_sin_secreto_ni_prompt_con_referencia_falla_sin_abrir_nada():
    for store in (FakeStore({}), FakeStore(unavailable=True)):
        rig = Rig()
        with pytest.raises(ConnectFailed):
            rig.open(store=store)
        assert rig.order == []


def test_prompt_que_falla_o_devuelve_basura():
    def boom() -> str:
        raise RuntimeError(f"cancelado {PASSWORD}")

    rig = Rig()
    with pytest.raises(ConnectFailed) as info:
        rig.open(store=FakeStore({}), prompt=boom)
    assert PASSWORD not in str(info.value) and rig.order == []
    with pytest.raises(ConnectFailed):
        Rig().open(store=FakeStore({}), prompt=lambda: None)  # type: ignore[arg-type,return-value]


def test_prompt_vacio_significa_sin_contrasena():
    rig = Rig()
    rig.open(store=FakeStore({}), prompt=lambda: "")
    assert rig.driver_calls[0]["password"] is None


def test_sin_referencia_ni_prompt_conecta_sin_contrasena():
    rig = Rig()
    rig.open(connection(secret=False), store=FakeStore({}))
    assert rig.driver_calls[0]["password"] is None


def test_politica_que_no_es_la_del_ambiente_se_rechaza_antes_de_abrir():
    rig = Rig()
    with pytest.raises(ConnectFailed):
        rig.open(policy=Policy(name="otra"))
    assert rig.order == []


def test_conexion_de_otro_ambiente_se_rechaza():
    rig = Rig()
    with pytest.raises(ConnectFailed):
        rig.open(replace(connection(), environment="production"))
    assert rig.order == []


def test_fabricas_reales_son_los_valores_por_defecto():
    import inspect

    from tdb_driver import open_driver
    from tdb_tunnel import make_tunnel

    params = inspect.signature(open_session).parameters
    assert params["driver_factory"].default is open_driver
    assert params["tunnel_factory"].default is make_tunnel
    assert params["fetch_size"].default == 1000 and params["connect_timeout"].default == 10.0
    assert ENV.policy == POLICY_OPEN.name


def test_context_manager_cierra():
    rig = Rig()
    with rig.open() as s:
        assert s.state is SessionState.READY
    assert s.state is SessionState.CLOSED and rig.driver.closed


def _cancel() -> str:
    raise PasswordCancelled(f"el usuario cerró el diálogo ({PASSWORD})")


def test_prompt_cancelado_lanza_connect_cancelled_con_causa_y_sin_abrir_nada():
    rig = Rig()
    with pytest.raises(ConnectCancelled) as info:
        rig.open(store=FakeStore({}), prompt=_cancel)
    exc = info.value
    assert isinstance(exc, ConnectFailed)
    assert isinstance(exc.__cause__, PasswordCancelled)
    assert "cancelada por el usuario" in str(exc) and "'dev-db'" in str(exc)
    assert PASSWORD not in str(exc) and PASSWORD not in repr(exc)
    assert rig.order == [] and rig.tunnel_calls == [] and rig.driver_calls == []
    assert rig.tunnels == [] and rig.drivers == []


def test_cancelar_emite_estado_final_closed_sin_errores_en_el_log(caplog):
    rig = Rig()
    with caplog.at_level(logging.DEBUG, logger="tdb_session"):
        with pytest.raises(ConnectCancelled):
            rig.open(store=FakeStore({}), prompt=_cancel)
    states = [e.state for e in rig.of(StateChanged)]
    assert states == [SessionState.CONNECTING, SessionState.CLOSED]
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert PASSWORD not in caplog.text
    assert PASSWORD not in repr(rig.events)


def test_cancelar_con_tunel_ssh_no_abre_tunel_ni_driver():
    rig = Rig()
    with pytest.raises(ConnectCancelled):
        rig.open(connection("ssh"), store=FakeStore({}), prompt=_cancel)
    assert rig.tunnel_calls == [] and rig.driver_calls == []


def test_subclase_de_password_cancelled_tambien_cancela():
    class Cerrado(PasswordCancelled):
        pass

    def prompt() -> str:
        raise Cerrado

    with pytest.raises(ConnectCancelled) as info:
        Rig().open(store=FakeStore({}), prompt=prompt)
    assert isinstance(info.value.__cause__, Cerrado)


@pytest.mark.parametrize("exc", [RuntimeError("x"), ValueError(PASSWORD), OSError("tty")])
def test_otras_excepciones_del_prompt_siguen_siendo_connect_failed(exc):
    def prompt() -> str:
        raise exc

    rig = Rig()
    with pytest.raises(ConnectFailed) as info:
        rig.open(store=FakeStore({}), prompt=prompt)
    assert not isinstance(info.value, ConnectCancelled)
    assert PASSWORD not in str(info.value) and type(exc).__name__ in str(info.value)
    assert info.value.__cause__ is None and rig.order == []


def test_prompt_no_se_invoca_si_el_almacen_tiene_la_contrasena():
    rig = Rig()
    rig.open(prompt=_cancel)
    assert rig.driver_calls[0]["password"] == PASSWORD

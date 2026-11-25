# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de test_connection: sonda sin efectos, cierre de recursos, TLS y credenciales de proxy.
# ruff: noqa: S105, S106
import threading
import time

import pytest
from probe_fakes import PROXY_PW, PW, Rig, StrictStore, make
from tdb_session import PasswordCancelled, TestResult, test_connection

CA = "/etc/tdb/ca.pem"
VERIFY = {"mode": "verify_full", "ca_file": CA}


def run(rig: Rig, conn=None, password=None, **kw):
    store = kw.pop(
        "secret_store", StrictStore({"tdb/probe-db": PW, "tdb/probe-db-proxy": PROXY_PW})
    )
    return test_connection(
        conn or make(),
        password,
        secret_store=store,
        tunnel_factory=rig.tunnel_factory,
        driver_factory=rig.driver_factory,
        **kw,
    )


def test_exito_devuelve_version_latencia_y_cierra():
    rig = Rig(tls=None)
    ticks = iter([1.0, 1.0125])
    res = run(rig, clock=lambda: next(ticks))
    assert res == TestResult(True, "8.0.36-fake", 12.5, None, None)
    assert rig.driver_calls[0]["password"] == PW
    assert rig.driver_calls[0]["read_only"] is False
    assert rig.all_closed and rig.drivers[0].probes == 1


def test_read_only_del_formulario_llega_al_driver():
    rig = Rig()
    run(rig, read_only=True)
    assert rig.driver_calls[0]["read_only"] is True


def test_tiempo_agotado_no_espera_a_que_cierre_un_driver_bloqueado():
    rig = Rig(probe_gate=threading.Event(), close_gate=threading.Event())
    start = time.monotonic()
    res = run(rig, make(tunnel="ssh"), timeout=0.3)
    assert not res.ok and "tiempo agotado" in res.error
    assert time.monotonic() - start < 1.5
    rig.driver_kw["probe_gate"].set()
    rig.driver_kw["close_gate"].set()
    assert rig.wait_closed()


def test_con_tls_informa_el_cifrado_negociado():
    rig = Rig(tls="TLSv1.3, verify_full")
    res = run(rig, make(tls=VERIFY))
    assert res.ok and res.tls == "TLSv1.3, verify_full"


def test_con_tls_pedido_y_driver_sin_confirmar_falla_cerrado():
    rig = Rig(tls=None)
    res = run(rig, make(tls=VERIFY))
    assert not res.ok and "no confirmó la conexión cifrada" in res.error
    assert rig.all_closed


def test_con_tls_pedido_y_driver_sin_metodo_falla_cerrado():
    rig = Rig(tls_attr=False)
    res = run(rig, make(tls={"mode": "required"}))
    assert not res.ok and rig.all_closed


def test_contrasena_explicita_gana_y_vacia_es_sin_contrasena():
    rig = Rig()
    run(rig, password="otra-pw")
    run(rig, password="")
    assert [c["password"] for c in rig.driver_calls] == ["otra-pw", None]


def test_nunca_escribe_el_llavero():
    store = StrictStore({"tdb/probe-db": PW})
    run(Rig(), secret_store=store, password="nueva")
    assert store.requested == [] or store.requested == ["tdb/probe-db"]


def test_prompt_cuando_no_hay_secreto_guardado():
    rig = Rig()
    res = run(rig, secret_store=StrictStore({}), prompt=lambda: "desde-prompt")
    assert res.ok and rig.driver_calls[0]["password"] == "desde-prompt"


def test_prompt_cancelado_no_abre_nada():
    def prompt():
        raise PasswordCancelled

    rig = Rig()
    res = run(rig, secret_store=StrictStore({}), prompt=prompt)
    assert not res.ok and "cancelada" in res.error
    assert rig.drivers == [] and rig.tunnels == []


def test_sin_secreto_ni_prompt_error_claro():
    res = run(Rig(), secret_store=StrictStore({}))
    assert not res.ok and "falta la contraseña" in res.error


def test_error_del_driver_se_redacta_y_cierra_el_tunel():
    rig = Rig()
    rig.driver_fail = RuntimeError(f"acceso denegado con {PW}")
    res = run(rig, make(tunnel="ssh"))
    assert not res.ok and PW not in res.error and "RuntimeError" in res.error
    assert rig.all_closed and len(rig.tunnels) == 1


def test_fallo_del_tunel_no_abre_driver():
    rig = Rig()
    rig.tunnel_fail = RuntimeError("ssh caído")
    res = run(rig, make(tunnel="ssh"))
    assert not res.ok and rig.drivers == [] and rig.all_closed


def test_fallo_de_la_sonda_cierra_driver_y_tunel():
    rig = Rig(fail=RuntimeError(f"boom {PW}"))
    res = run(rig, make(tunnel="ssh"))
    assert not res.ok and PW not in res.error
    assert rig.all_closed and rig.drivers[0].closed


def test_proxy_con_credenciales_usa_el_llavero_y_lo_pasa_al_tunel():
    rig = Rig()
    res = run(rig, make(tunnel="proxy"))
    assert res.ok and rig.tunnel_calls == [("probe-db", PROXY_PW)]
    assert rig.driver_calls[0]["endpoint"] == ("127.0.0.1", 40555)


def test_proxy_password_explicita_gana_al_llavero():
    rig = Rig()
    run(rig, make(tunnel="proxy"), proxy_password="del-formulario")
    assert rig.tunnel_calls == [("probe-db", "del-formulario")]


def test_proxy_sin_contrasena_falla_cerrado_sin_conectar():
    rig = Rig()
    res = run(rig, make(tunnel="proxy"), secret_store=StrictStore({"tdb/probe-db": PW}))
    assert not res.ok and "proxy SOCKS5" in res.error
    assert rig.tunnels == [] and rig.drivers == []


def test_proxy_sin_credenciales_no_pide_contrasena():
    rig = Rig()
    res = run(rig, make(tunnel="proxy", proxy_user=False))
    assert res.ok and rig.tunnel_calls == [("probe-db", None)]


def test_la_contrasena_del_proxy_se_redacta():
    rig = Rig()
    rig.driver_fail = RuntimeError(f"fallo {PROXY_PW}")
    res = run(rig, make(tunnel="proxy"))
    assert PROXY_PW not in res.error and PW not in res.error


def test_tiempo_agotado_devuelve_error_y_cierra_al_liberar():
    rig = Rig()
    rig.tunnel_gate = threading.Event()
    start = time.monotonic()
    res = run(rig, make(tunnel="ssh"), timeout=0.15)
    assert not res.ok and "tiempo agotado" in res.error
    assert time.monotonic() - start < 2
    rig.tunnel_gate.set()
    assert rig.wait_closed() and len(rig.drivers) <= 1


def test_cancelacion_en_la_espera_cierra_todo(monkeypatch):
    import tdb_session._probe as probe

    real = threading.Thread.join

    class Cancel(BaseException):
        pass

    class Interrupting(threading.Thread):
        def join(self, timeout=None):
            raise Cancel

    rig = Rig()
    rig.tunnel_gate = threading.Event()
    monkeypatch.setattr(probe.threading, "Thread", Interrupting)
    with pytest.raises(Cancel):
        run(rig, make(tunnel="ssh"))
    rig.tunnel_gate.set()
    for t in [t for t in threading.enumerate() if t.name == "tdb-test-connection"]:
        real(t, 2)
    assert rig.wait_closed()


def test_timeout_invalido():
    with pytest.raises(ValueError, match="timeout"):
        run(Rig(), timeout=0)


def test_no_se_recoge_como_prueba():
    assert test_connection.__test__ is False and TestResult.__test__ is False

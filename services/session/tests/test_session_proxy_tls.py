# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# open_session con proxy SOCKS5 con credenciales y TLS pedido: secreto al túnel y falla cerrado.
# ruff: noqa: S105, S106
import pytest
from session_fakes import PASSWORD, FakeStore, Rig
from tdb_contracts import Connection
from tdb_session import ConnectFailed

PROXY_PW = "proxy-pw-ultra-secreta"


def conn(**extra):
    data = {
        "id": "dev-db",
        "name": "Dev DB",
        "engine": "mysql",
        "host": "db.interno",
        "port": 3306,
        "user": "app",
        "environment": "develop",
        "secret_ref": "tdb/dev-db",
        "tunnel": {
            "kind": "proxy",
            "proxy": {
                "host": "proxy.local",
                "port": 1080,
                "user": "svc",
                "secret_ref": "tdb/dev-db-proxy",
            },
        },
        **extra,
    }
    return Connection.from_dict(data)


def store(proxy=True):
    values = {"tdb/dev-db": PASSWORD}
    if proxy:
        values["tdb/dev-db-proxy"] = PROXY_PW
    return FakeStore(values)


def test_la_contrasena_del_proxy_llega_al_tunel():
    rig = Rig()
    session = rig.open(conn(), store=store())
    assert rig.tunnel_calls == [("dev-db", PROXY_PW)]
    session.close()


def test_sin_contrasena_de_proxy_no_abre_tunel_ni_driver():
    rig = Rig()
    with pytest.raises(ConnectFailed, match="contraseña del proxy SOCKS5") as info:
        rig.open(conn(), store=store(proxy=False))
    assert rig.tunnels == [] and rig.drivers == []
    assert PASSWORD not in str(info.value)


def test_el_secreto_del_proxy_se_redacta_en_errores():
    rig = Rig()
    rig.driver_fail = [RuntimeError(f"fallo {PROXY_PW} y {PASSWORD}")]
    with pytest.raises(ConnectFailed) as info:
        rig.open(conn(), store=store())
    assert PROXY_PW not in str(info.value) and PASSWORD not in str(info.value)
    assert rig.tunnels and rig.tunnels[0].closed


def test_reconectar_reutiliza_el_secreto_del_proxy():
    rig = Rig()
    session = rig.open(conn(), store=store())
    session.reconnect()
    assert rig.tunnel_calls == [("dev-db", PROXY_PW), ("dev-db", PROXY_PW)]
    session.close()


def test_tls_pedido_y_driver_que_no_confirma_cifrado_falla_cerrado():
    rig = Rig()
    with pytest.raises(ConnectFailed, match="no confirmó la conexión cifrada"):
        rig.open(
            conn(tunnel={"kind": "none"}, tls={"mode": "required"}),
            store=store(),
        )
    assert rig.drivers and rig.drivers[0].closed


def test_tls_pedido_y_driver_que_confirma_conecta():
    rig = Rig()
    original = rig.driver_factory

    def factory(c, password, endpoint, **kw):
        driver = original(c, password, endpoint, **kw)
        driver.tls_info = lambda: "TLSv1.3, required"
        return driver

    rig.driver_factory = factory
    session = rig.open(conn(tunnel={"kind": "none"}, tls={"mode": "required"}), store=store())
    session.close()

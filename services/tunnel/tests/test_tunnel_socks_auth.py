# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de SOCKS5 con usuario y contraseña (RFC 1929): handshake, límites y túnel.
# ruff: noqa: S105, S106
import pytest
from socks_server import FakeSocksServer
from tdb_contracts import SCHEMA_VERSION, Connection
from tdb_tunnel import (
    Socks5Error,
    Socks5Tunnel,
    TunnelError,
    make_tunnel,
    parse_auth_reply,
    socks5_auth_request,
    socks5_greeting,
)
from tdb_tunnel.relay import handshake, negotiate
from tunnel_fakes import FakeListener

PW = "Pr0xy-S3cret-Ñ"


def proxy_conn(user: str | None = "svc", ref: str = "tdb/demo-proxy") -> Connection:
    proxy: dict = {"host": "proxy.local", "port": 1080}
    if user is not None:
        proxy.update(user=user, secret_ref=ref)
    return Connection.from_dict(
        {
            "schema_version": SCHEMA_VERSION,
            "id": "demo",
            "name": "Demo",
            "engine": "mysql",
            "host": "db.internal",
            "port": 3306,
            "user": "app",
            "environment": "develop",
            "tunnel": {"kind": "proxy", "proxy": proxy},
        }
    )


def tunnel(server: FakeSocksServer, password: str | None = PW, **conn: str) -> Socks5Tunnel:
    return Socks5Tunnel(
        proxy_conn(**conn),
        connector=lambda h, p: server,
        listener_factory=lambda h, p: FakeListener(),
        proxy_password=password,
    )


def test_saludo_con_credenciales_ofrece_solo_usuario_y_contrasena():
    assert socks5_greeting(True) == b"\x05\x01\x02"
    assert socks5_greeting() == b"\x05\x01\x00"


def test_solicitud_de_autenticacion_codifica_longitudes():
    assert socks5_auth_request("ab", "xyz") == b"\x01\x02ab\x03xyz"


@pytest.mark.parametrize(
    ("user", "pw", "ok"),
    [
        ("u" * 255, "p", True),
        ("u", "p" * 255, True),
        ("u" * 255, "p" * 255, True),
        ("u" * 256, "p", False),
        ("u", "p" * 256, False),
        ("", "p", False),
        ("u", "", False),
        ("u", "ñ" * 128, False),
        ("u", "ñ" * 127, True),
    ],
)
def test_limites_de_usuario_y_contrasena_en_bytes(user, pw, ok):
    if ok:
        data = socks5_auth_request(user, pw)
        assert len(data) == 3 + len(user.encode()) + len(pw.encode())
    else:
        with pytest.raises(Socks5Error) as info:
            socks5_auth_request(user, pw)
        assert pw not in str(info.value) or pw == ""


def test_autenticacion_correcta_llega_al_connect():
    server = FakeSocksServer({"svc": PW})
    handshake(server, "db.internal", 3306, ("svc", PW))
    assert server.offered == (2,)
    assert server.credentials == (b"svc", PW.encode())
    assert server.connect_request is not None


def test_contrasena_incorrecta_se_rechaza_sin_citarla():
    server = FakeSocksServer({"svc": "otra"})
    with pytest.raises(Socks5Error) as info:
        handshake(server, "db.internal", 3306, ("svc", PW))
    assert "rechazó" in str(info.value) and PW not in str(info.value)
    assert server.connect_request is None


def test_servidor_sin_metodo_2_se_rechaza_y_no_envia_credenciales():
    server = FakeSocksServer(noauth=True)
    with pytest.raises(Socks5Error, match="no ofrece autenticación"):
        handshake(server, "db.internal", 3306, ("svc", PW))
    assert server.credentials is None and PW.encode() not in bytes(server.sent)


def test_servidor_que_degrada_a_sin_auth_se_rechaza():
    server = FakeSocksServer(downgrade=True)
    with pytest.raises(Socks5Error, match="inesperado"):
        handshake(server, "db.internal", 3306, ("svc", PW))
    assert server.credentials is None


def test_servidor_que_exige_auth_a_cliente_sin_credenciales():
    server = FakeSocksServer({"svc": PW})
    with pytest.raises(Socks5Error, match="exige autenticación"):
        negotiate(server, None)


def test_version_de_subnegociacion_invalida():
    server = FakeSocksServer({"svc": PW}, auth_ver=5)
    with pytest.raises(Socks5Error, match="versión de subnegociación"):
        handshake(server, "db.internal", 3306, ("svc", PW))


@pytest.mark.parametrize("data", [b"", b"\x01", b"\x01\x00\x00", b"\x02\x00", b"\x01\x01"])
def test_respuesta_de_autenticacion_invalida(data):
    with pytest.raises(Socks5Error):
        parse_auth_reply(data)


def test_tunel_autentica_al_abrir_y_en_cada_conexion():
    server = FakeSocksServer({"svc": PW})
    t = tunnel(server)
    t.open()
    assert server.credentials == (b"svc", PW.encode())
    t.close()


def test_tunel_con_contrasena_incorrecta_falla_al_abrir_sin_filtrar():
    events = []
    t = Socks5Tunnel(
        proxy_conn(),
        connector=lambda h, p: FakeSocksServer({"svc": "otra"}),
        listener_factory=lambda h, p: FakeListener(),
        on_event=events.append,
        proxy_password=PW,
    )
    with pytest.raises(TunnelError) as info:
        t.open()
    assert PW not in str(info.value) and PW not in repr(t)
    assert all(PW not in str(e) for e in events)


def test_tunel_con_usuario_sin_contrasena_falla_cerrado_antes_de_conectar():
    called = []
    with pytest.raises(TunnelError, match="requiere contraseña"):
        Socks5Tunnel(proxy_conn(), connector=lambda h, p: called.append(1), proxy_password=None)
    assert called == []


def test_tunel_con_contrasena_de_256_bytes_falla_cerrado():
    with pytest.raises(Socks5Error):
        tunnel(FakeSocksServer({"svc": "x"}), password="p" * 256)


def test_tunel_sin_credenciales_sigue_usando_metodo_0():
    server = FakeSocksServer(noauth=True)
    t = tunnel(server, password=None, user=None)
    t.open()
    assert server.offered == (0,)
    t.close()


def test_make_tunnel_pasa_la_contrasena_del_proxy():
    t = make_tunnel(
        proxy_conn(),
        PW,
        connector=lambda h, p: FakeSocksServer({"svc": PW}),
        listener_factory=lambda h, p: FakeListener(),
    )
    t.open()
    t.close()


def test_make_tunnel_proxy_con_usuario_sin_contrasena_falla():
    with pytest.raises(TunnelError, match="requiere contraseña"):
        make_tunnel(proxy_conn(), None)

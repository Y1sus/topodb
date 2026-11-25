# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Handshake TLS real en memoria (socketpair y certificados efímeros): nombre con túnel y errores.
import socket
import ssl
import threading

import pytest
from tdb_contracts import TlsMode
from tdb_driver.tls import TlsSpec, explain, mysql_context
from tls_certs import make_pki

HOST = "db.prod.example"

pytestmark = pytest.mark.enable_socket


def handshake(pki, spec, *, server_hostname="127.0.0.1"):
    """Corre el servidor TLS en un hilo y el cliente con el contexto de `mysql_context`."""
    a, b = socket.socketpair()
    for s in (a, b):
        s.settimeout(2)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(pki["cert"], pki["key"])

    def serve():
        try:
            with server.wrap_socket(b, server_side=True) as tls:
                tls.recv(1)
        except OSError:
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        client = mysql_context(spec).wrap_socket(a, server_hostname=server_hostname)
        client.sendall(b"x")
        client.close()
        return None
    except ssl.SSLError as exc:
        return exc
    finally:
        a.close()
        b.close()
        thread.join(2)


def spec(pki, mode, *, tunneled, ca="ca"):
    return TlsSpec(mode, pki[ca], None, None, HOST, tunneled)


def test_verify_full_con_tunel_verifica_el_host_real(tmp_path):
    pki = make_pki(tmp_path, HOST)
    assert handshake(pki, spec(pki, TlsMode.VERIFY_FULL, tunneled=True)) is None


def test_verify_full_sin_pinning_falla_por_nombre(tmp_path):
    pki = make_pki(tmp_path, HOST)
    exc = handshake(pki, spec(pki, TlsMode.VERIFY_FULL, tunneled=False))
    assert exc is not None
    assert "no coincide" in explain(exc, spec(pki, TlsMode.VERIFY_FULL, tunneled=False))


def test_verify_ca_ignora_el_nombre(tmp_path):
    pki = make_pki(tmp_path, HOST)
    assert handshake(pki, spec(pki, TlsMode.VERIFY_CA, tunneled=False)) is None


def test_certificado_vencido(tmp_path):
    pki = make_pki(tmp_path, HOST, expired=True)
    s = spec(pki, TlsMode.VERIFY_FULL, tunneled=True)
    assert "venció" in explain(handshake(pki, s), s)


def test_ca_distinta_es_ca_desconocida(tmp_path):
    pki = make_pki(tmp_path, HOST)
    s = spec(pki, TlsMode.VERIFY_CA, tunneled=True, ca="other_ca")
    assert "CA desconocida" in explain(handshake(pki, s), s)


def test_required_no_verifica_nada(tmp_path):
    pki = make_pki(tmp_path, HOST, expired=True)
    s = TlsSpec(TlsMode.REQUIRED, None, None, None, HOST, False)
    assert handshake(pki, s) is None

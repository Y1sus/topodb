# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas puras del handshake SOCKS5 (RFC 1928).
import ipaddress

import pytest
from tdb_tunnel import (
    Socks5Error,
    parse_socks5_reply,
    socks5_connect_request,
    socks5_greeting,
)
from tdb_tunnel.socks5 import parse_method_reply, read_reply

OK4 = bytes([5, 0, 0, 1, 127, 0, 0, 1, 0x1F, 0x90])


def test_greeting():
    assert socks5_greeting() == b"\x05\x01\x00"


def test_connect_request_dominio():
    assert socks5_connect_request("db.internal", 3306) == (
        b"\x05\x01\x00\x03\x0bdb.internal\x0c\xea"
    )


def test_connect_request_limites():
    assert len(socks5_connect_request("a" * 255, 65535)) == 5 + 255 + 2
    assert socks5_connect_request("a", 1)[-2:] == b"\x00\x01"
    for host, port in [("", 80), ("a" * 256, 80), ("é" * 128, 80), ("h", 0), ("h", 65536)]:
        with pytest.raises(Socks5Error):
            socks5_connect_request(host, port)


def test_reply_ipv4_ipv6_dominio():
    assert parse_socks5_reply(OK4) == ("127.0.0.1", 8080)
    v6 = bytes([5, 0, 0, 4]) + bytes(15) + b"\x01" + b"\x00\x50"
    assert parse_socks5_reply(v6) == ("::1", 80)
    dom = bytes([5, 0, 0, 3, 3]) + b"abc" + b"\x00\x51"
    assert parse_socks5_reply(dom) == ("abc", 81)


@pytest.mark.parametrize("rep", range(1, 9))
def test_cada_rep_tiene_mensaje(rep):
    with pytest.raises(Socks5Error) as err:
        parse_socks5_reply(bytes([5, rep, 0, 1, 0, 0, 0, 0, 0, 0]))
    assert "desconocido" not in str(err.value)


def test_rep_desconocido():
    with pytest.raises(Socks5Error, match="desconocido"):
        parse_socks5_reply(bytes([5, 0x77, 0, 1, 0, 0, 0, 0, 0, 0]))


def test_rep_error_con_cuerpo_truncado_da_mensaje_del_rep():
    with pytest.raises(Socks5Error, match="rechazada"):
        parse_socks5_reply(bytes([5, 5]))


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\x05",
        b"\x04\x00\x00\x01\x00\x00\x00\x00\x00\x00",
        OK4[:-1],
        OK4[:4],
        OK4 + b"\x00",
        bytes([5, 0, 1, 1, 0, 0, 0, 0, 0, 0]),
        bytes([5, 0, 0, 9, 0, 0, 0, 0, 0, 0]),
        bytes([5, 0, 0, 3]),
        bytes([5, 0, 0, 3, 5]) + b"abc\x00\x50",
        bytes([5, 0, 0, 4]) + bytes(17),
    ],
)
def test_respuestas_malformadas_rechazadas(data):
    with pytest.raises(Socks5Error):
        parse_socks5_reply(data)


def test_method_reply():
    parse_method_reply(b"\x05\x00")
    for bad in [b"", b"\x05", b"\x05\x00\x00", b"\x04\x00", b"\x05\xff", b"\x05\x02"]:
        with pytest.raises(Socks5Error):
            parse_method_reply(bad)
    with pytest.raises(Socks5Error, match="autenticación"):
        parse_method_reply(b"\x05\xff")


def _reader(data: bytes):
    pos = 0

    def recv_exact(n):
        nonlocal pos
        if pos + n > len(data):
            raise Socks5Error("truncado")
        out = data[pos : pos + n]
        pos += n
        return out

    return recv_exact


def test_read_reply_lee_solo_lo_declarado():
    assert read_reply(_reader(OK4)) == ("127.0.0.1", 8080)
    dom = bytes([5, 0, 0, 3, 3]) + b"abc" + b"\x00\x51"
    assert read_reply(_reader(dom)) == ("abc", 81)
    with pytest.raises(Socks5Error, match="rechazada"):
        read_reply(_reader(bytes([5, 5, 0, 1])))
    with pytest.raises(Socks5Error):
        read_reply(_reader(OK4[:6]))
    with pytest.raises(Socks5Error):
        read_reply(_reader(bytes([5, 0, 0, 7])))


def test_connect_request_ipv6_usa_atyp_4_con_16_bytes():
    req = socks5_connect_request("2001:db8::1", 3306)
    assert req == bytes([5, 1, 0, 4]) + ipaddress.IPv6Address("2001:db8::1").packed + b"\x0c\xea"
    assert len(req) == 22


@pytest.mark.parametrize("host", ["::g", "1:2", "::1%lo", ":::1"])
def test_connect_request_ipv6_malformado_falla(host):
    with pytest.raises(Socks5Error):
        socks5_connect_request(host, 80)

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals de SOCKS5 con autenticación: propiedad aleatoria (semilla fija) y sabotajes del handshake.
# ruff: noqa: S311
import random
import string

import pytest
from socks_server import FakeSocksServer
from tdb_tunnel import Socks5Error
from tdb_tunnel import relay as relay_mod
from tdb_tunnel.relay import handshake

SEED = 20261125
ALPHABET = string.ascii_letters + string.digits + "ñ€"


def _text(rng: random.Random, size: int) -> str:
    out = ""
    while len(out.encode()) < size:
        out += rng.choice(ALPHABET)
    while len(out.encode()) > size:
        out = out[:-1]
    return out + "a" * (size - len(out.encode()))


def _case(rng: random.Random) -> list[str]:
    """Devuelve las violaciones de un caso aleatorio de longitudes, cuentas y servidores."""
    bad: list[str] = []
    user, pw = _text(rng, rng.randint(1, 255)), _text(rng, rng.randint(1, 255))
    server = FakeSocksServer({user: pw})
    try:
        handshake(server, "db.internal", 3306, (user, pw))
    except Socks5Error:
        bad.append("credenciales válidas rechazadas")
    if server.credentials != (user.encode(), pw.encode()) or server.connect_request is None:
        bad.append("el servidor no recibió lo enviado")
    wrong = FakeSocksServer({user: pw + "x"})
    try:
        handshake(wrong, "db.internal", 3306, (user, pw))
        bad.append("contraseña incorrecta aceptada")
    except Socks5Error as exc:
        if len(pw) >= 8 and pw in str(exc):
            bad.append("el error cita la contraseña")
    for mode in (FakeSocksServer(noauth=True), FakeSocksServer(downgrade=True)):
        try:
            handshake(mode, "db.internal", 3306, (user, pw))
            bad.append("servidor sin método 2 aceptado")
        except Socks5Error:
            pass
        if mode.credentials is not None or pw.encode() in bytes(mode.sent):
            bad.append("credenciales enviadas a un servidor sin método 2")
    for long_user, long_pw in ((_text(rng, 256), pw), (user, _text(rng, 256))):
        srv = FakeSocksServer({long_user: long_pw})
        try:
            handshake(srv, "db.internal", 3306, (long_user, long_pw))
            bad.append("campo de 256 bytes aceptado")
        except Socks5Error:
            pass
        if srv.credentials is not None:
            bad.append("campo de 256 bytes enviado")
    return bad


def _all() -> list[str]:
    rng = random.Random(SEED)
    return [v for _ in range(150) for v in _case(rng)]


def test_propiedad_autenticacion_socks5():
    assert _all() == []


def _accept_any_method(data: bytes, auth: bool = False) -> None:
    return None


SABOTAGES = {
    "acepta cualquier método": ("parse_method_reply", _accept_any_method),
    "no valida la respuesta de auth": ("parse_auth_reply", lambda data: None),
    "no limita campos": ("socks5_auth_request", lambda u, p: b"\x01\x01a\x01b"),
}


@pytest.mark.parametrize("name", sorted(SABOTAGES))
def test_sabotaje_rompe_el_eval(monkeypatch, name):
    attr, fake = SABOTAGES[name]
    monkeypatch.setattr(relay_mod, attr, fake)
    assert _all() != []

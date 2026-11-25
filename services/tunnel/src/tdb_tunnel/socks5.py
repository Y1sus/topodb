# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Handshake SOCKS5 (RFC 1928) puro: saludo, CONNECT por dominio y parseo estricto de respuestas.
from __future__ import annotations

import ipaddress
from collections.abc import Callable

from tdb_tunnel.errors import TunnelError

VER = 5
METHOD_NO_AUTH = 0x00
METHOD_USERPASS = 0x02
AUTH_VER = 0x01
MAX_FIELD = 255
METHOD_NONE_ACCEPTABLE = 0xFF
CMD_CONNECT = 0x01
ATYP_IPV4, ATYP_DOMAIN, ATYP_IPV6 = 0x01, 0x03, 0x04

REP_MESSAGES = {
    1: "fallo general del servidor SOCKS",
    2: "conexión no permitida por las reglas del proxy",
    3: "red inalcanzable desde el proxy",
    4: "host inalcanzable desde el proxy",
    5: "conexión rechazada por el destino",
    6: "TTL expirado",
    7: "comando no soportado por el proxy",
    8: "tipo de dirección no soportado por el proxy",
}


class Socks5Error(TunnelError):
    """Handshake SOCKS5 inválido o rechazado."""


def socks5_greeting(auth: bool = False) -> bytes:
    """Ofrece un solo método: 0x02 (usuario y contraseña) con credenciales, 0x00 sin ellas."""
    return bytes([VER, 1, METHOD_USERPASS if auth else METHOD_NO_AUTH])


def socks5_auth_request(user: str, password: str) -> bytes:
    """Subnegociación RFC 1929. Usuario y contraseña de 1 a 255 bytes UTF-8; nunca se citan."""
    u, p = user.encode("utf-8"), password.encode("utf-8")
    if not 1 <= len(u) <= MAX_FIELD:
        raise Socks5Error("el usuario SOCKS5 debe medir de 1 a 255 bytes")
    if not 1 <= len(p) <= MAX_FIELD:
        raise Socks5Error("la contraseña SOCKS5 debe medir de 1 a 255 bytes")
    return bytes([AUTH_VER, len(u)]) + u + bytes([len(p)]) + p


def parse_auth_reply(data: bytes) -> None:
    if len(data) != 2:
        raise Socks5Error("respuesta de autenticación truncada o con bytes de más")
    if data[0] != AUTH_VER:
        raise Socks5Error(f"versión de subnegociación inesperada: {data[0]:#04x}")
    if data[1] != 0:
        raise Socks5Error("el proxy rechazó el usuario o la contraseña")


def socks5_connect_request(host: str, port: int) -> bytes:
    """CONNECT con ATYP dominio (el DNS lo resuelve el proxy) o ATYP 4 si es IPv6 literal."""
    if ":" in host:
        try:
            if "%" in host:
                raise ValueError(host)
            packed = ipaddress.IPv6Address(host).packed
        except ValueError as exc:
            raise Socks5Error("host IPv6 inválido") from exc
        if not 1 <= port <= 65535:
            raise Socks5Error(f"puerto fuera de rango: {port}")
        return bytes([VER, CMD_CONNECT, 0, ATYP_IPV6]) + packed + port.to_bytes(2, "big")
    raw = host.encode("utf-8")
    if not raw:
        raise Socks5Error("host vacío")
    if len(raw) > 255:
        raise Socks5Error("host de más de 255 bytes")
    if not 1 <= port <= 65535:
        raise Socks5Error(f"puerto fuera de rango: {port}")
    return bytes([VER, CMD_CONNECT, 0, ATYP_DOMAIN, len(raw)]) + raw + port.to_bytes(2, "big")


def parse_method_reply(data: bytes, auth: bool = False) -> None:
    """Con `auth` solo vale 0x02; sin `auth` solo 0x00 (el proxy no puede degradar ni imponer)."""
    if len(data) != 2:
        raise Socks5Error("respuesta de métodos truncada o con bytes de más")
    if data[0] != VER:
        raise Socks5Error(f"el proxy no habla SOCKS5 (versión {data[0]})")
    if data[1] == METHOD_NONE_ACCEPTABLE:
        if auth:
            raise Socks5Error("el proxy no ofrece autenticación usuario/contraseña (método 0x02)")
        raise Socks5Error("el proxy exige autenticación: configura usuario y contraseña")
    wanted = METHOD_USERPASS if auth else METHOD_NO_AUTH
    if data[1] != wanted:
        raise Socks5Error(f"método de autenticación inesperado: {data[1]:#04x}")


def parse_socks5_reply(data: bytes) -> tuple[str, int]:
    """Valida la respuesta a CONNECT y devuelve la dirección enlazada; todo lo raro es error."""
    if len(data) < 2:
        raise Socks5Error("respuesta SOCKS5 truncada")
    if data[0] != VER:
        raise Socks5Error(f"el proxy no habla SOCKS5 (versión {data[0]})")
    if data[1] != 0:
        raise Socks5Error(REP_MESSAGES.get(data[1], f"error SOCKS desconocido ({data[1]:#04x})"))
    if len(data) < 4:
        raise Socks5Error("respuesta SOCKS5 truncada")
    if data[2] != 0:
        raise Socks5Error("campo reservado distinto de cero")
    atyp = data[3]
    if atyp == ATYP_IPV4:
        alen, off = 4, 4
    elif atyp == ATYP_IPV6:
        alen, off = 16, 4
    elif atyp == ATYP_DOMAIN:
        if len(data) < 5:
            raise Socks5Error("respuesta SOCKS5 truncada")
        alen, off = data[4], 5
    else:
        raise Socks5Error(f"tipo de dirección desconocido: {atyp:#04x}")
    end = off + alen + 2
    if len(data) < end:
        raise Socks5Error("respuesta SOCKS5 truncada")
    if len(data) > end:
        raise Socks5Error("respuesta SOCKS5 con bytes de más")
    raw = data[off : off + alen]
    host = str(ipaddress.ip_address(raw)) if atyp != ATYP_DOMAIN else raw.decode("latin-1")
    return host, int.from_bytes(data[end - 2 : end], "big")


def read_reply(recv_exact: Callable[[int], bytes]) -> tuple[str, int]:
    """Lee solo los bytes que la respuesta declara y la valida."""
    head = recv_exact(4)
    if head[1] != 0 or head[0] != VER:
        return parse_socks5_reply(head)
    atyp = head[3]
    if atyp == ATYP_IPV4:
        rest = recv_exact(6)
    elif atyp == ATYP_IPV6:
        rest = recv_exact(18)
    elif atyp == ATYP_DOMAIN:
        n = recv_exact(1)
        rest = n + recv_exact(n[0] + 2)
    else:
        return parse_socks5_reply(head)
    return parse_socks5_reply(head + rest)

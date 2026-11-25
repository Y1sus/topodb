# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals del relay SOCKS5 real (microsocks) y de su exposición: solo 127.0.0.1.
import socket

import pytest

pytestmark = pytest.mark.eval

ENGINES = ["mysql", "mariadb", "postgresql"]


@pytest.mark.parametrize("engine", ENGINES)
def test_socks_relay_reaches_db(engine, make_conn, open_tunnel, sql, record):
    tunnel, events = open_tunnel(make_conn(engine, "proxy"))
    host, port = tunnel.endpoint
    handshake = sql.handshake(engine, host, port)
    one = sql.select1(engine, host, port)
    record.check(
        f"tunnel_socks_{engine}",
        {"handshake": int(handshake), "select1": one},
        {"handshake": ("==", 1), "select1": ("==", 1)},
    )
    assert [e.kind.value for e in events] == ["opened"]


def _refused(ip: str, port: int) -> bool:
    try:
        socket.create_connection((ip, port), timeout=2).close()
    except OSError:
        return True
    return False


@pytest.mark.parametrize("kind", ["proxy", "ssh"])
def test_local_listener_is_loopback_only(
    kind, make_conn, open_tunnel, listeners, host_external_ip, record
):
    tunnel, _ = open_tunnel(make_conn("mysql", kind))
    host, port = tunnel.endpoint
    addrs = listeners(port)
    reachable_externally = not _refused(host_external_ip, port)
    record.check(
        f"tunnel_{kind}_loopback_only",
        {
            "endpoint_is_127_0_0_1": int(host == "127.0.0.1"),
            "non_loopback_binds": sum(not a.is_loopback for a in addrs),
            "listener_seen": int(bool(addrs)),
            "reachable_from_external_ip": int(reachable_externally),
        },
        {
            "endpoint_is_127_0_0_1": ("==", 1),
            "non_loopback_binds": ("==", 0),
            "listener_seen": ("==", 1),
            "reachable_from_external_ip": ("==", 0),
        },
    )

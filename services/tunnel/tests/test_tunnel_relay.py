# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del relay SOCKS5 con sockets en memoria (sin red).
import pytest
from tdb_tunnel import (
    EventKind,
    Socks5Tunnel,
    Supervisor,
    TunnelError,
    TunnelNotNeeded,
    TunnelState,
    backoff,
    make_tunnel,
)
from tunnel_fakes import FakeListener, FakeSock, make_conn, pair, wait_for

METHOD_OK = b"\x05\x00"
REPLY_OK = bytes([5, 0, 0, 1, 0, 0, 0, 0, 0, 0])
CONNECT_REQ = b"\x05\x01\x00\x03\x0bdb.internal\x0c\xea"


class Env:
    def __init__(self, upstream_preload=METHOD_OK + REPLY_OK, **kw):
        self.listener = FakeListener()
        self.upstreams: list[FakeSock] = []
        self.preload = upstream_preload
        self.connects: list[tuple[str, int]] = []
        self.events = []
        self.tunnel = Socks5Tunnel(
            make_conn("proxy"),
            connector=self._connect,
            listener_factory=lambda h, p: self.listener,
            on_event=self.events.append,
            **kw,
        )

    def _connect(self, host, port):
        self.connects.append((host, port))
        if self.preload is None:
            raise ConnectionRefusedError
        sock = FakeSock(self.preload if len(self.connects) > 1 else METHOD_OK)
        self.upstreams.append(sock)
        return sock

    def client(self):
        inside, outside = pair()
        self.listener.push(inside)
        return outside


def test_open_prueba_proxy_y_expone_endpoint():
    env = Env()
    assert env.tunnel.open() == ("127.0.0.1", 40123)
    assert env.connects == [("proxy.local", 1080)]
    assert env.upstreams[0].sent == b"\x05\x01\x00"
    assert env.upstreams[0].closed.is_set()
    assert env.tunnel.is_alive() and env.tunnel.state is TunnelState.OPEN
    env.tunnel.close()


def test_proxy_inalcanzable():
    env = Env(upstream_preload=None)
    with pytest.raises(TunnelError, match="inalcanzable"):
        env.tunnel.open()
    assert [e.kind for e in env.events] == [EventKind.FAILED]
    assert env.tunnel.state is TunnelState.DOWN


def test_proxy_exige_auth():
    t = Socks5Tunnel(
        make_conn("proxy"),
        connector=lambda h, p: FakeSock(b"\x05\xff"),
        listener_factory=lambda h, p: FakeListener(),
    )
    with pytest.raises(TunnelError, match="autenticación"):
        t.open()


def test_relay_hace_connect_y_copia_en_ambos_sentidos():
    env = Env()
    env.tunnel.open()
    c = env.client()
    assert wait_for(lambda: len(env.upstreams) == 2)
    up = env.upstreams[1]
    assert wait_for(lambda: bytes(up.sent) == b"\x05\x01\x00" + CONNECT_REQ)
    c.sendall(b"SELECT 1")
    assert wait_for(lambda: bytes(up.sent).endswith(b"SELECT 1"))
    up.feed(b"RESULT")
    assert c.recv(10) == b"RESULT"
    env.tunnel.close()


def test_connect_rechazado_cierra_cliente_sin_datos():
    env = Env(upstream_preload=METHOD_OK + bytes([5, 5, 0, 1, 0, 0, 0, 0, 0, 0]))
    env.tunnel.open()
    c = env.client()
    assert wait_for(lambda: len(env.upstreams) == 2 and env.upstreams[1].closed.is_set())
    assert c.recv(10) == b""
    env.tunnel.close()


def test_limite_de_conexiones():
    env = Env(max_connections=1)
    env.tunnel.open()
    env.client()
    assert wait_for(lambda: len(env.upstreams) == 2)
    inside2, _ = pair()
    env.listener.push(inside2)
    assert wait_for(inside2.closed.is_set)
    assert len(env.upstreams) == 2
    env.tunnel.close()


def test_close_cierra_todo_e_idempotente():
    env = Env()
    env.tunnel.open()
    env.client()
    assert wait_for(lambda: len(env.upstreams) == 2)
    env.tunnel.close()
    env.tunnel.close()
    assert env.listener.closed.is_set()
    assert env.upstreams[1].closed.is_set()
    assert env.tunnel.state is TunnelState.CLOSED
    assert not env.tunnel.is_alive()
    assert [e.kind for e in env.events] == [EventKind.OPENED, EventKind.CLOSED]


def test_context_manager():
    env = Env()
    with env.tunnel as t:
        assert t.endpoint == ("127.0.0.1", 40123)
    assert env.listener.closed.is_set()


def test_caida_del_listener_emite_down_y_supervisor_reabre():
    env = Env()
    env.tunnel.open()
    first = env.listener
    first.close()
    env.listener = FakeListener(40999)
    assert wait_for(lambda: not env.tunnel._accept_thread.is_alive())
    assert not env.tunnel.is_alive()
    assert env.events[-1].kind is EventKind.DOWN
    sup = Supervisor(env.tunnel, sleep=lambda d: None, delays=lambda: backoff(jitter=0))
    assert sup.ensure_alive() == ("127.0.0.1", 40999)
    env.tunnel.close()


def test_make_tunnel_elige_por_kind():
    assert isinstance(make_tunnel(make_conn("proxy")), Socks5Tunnel)
    with pytest.raises(TunnelNotNeeded):
        make_tunnel(make_conn("none"))
    from tdb_tunnel import SshTunnelProcess

    assert isinstance(make_tunnel(make_conn("ssh")), SshTunnelProcess)


def test_kind_incorrecto():
    with pytest.raises(TunnelNotNeeded):
        Socks5Tunnel(make_conn("none"))
    with pytest.raises(TunnelError):
        Socks5Tunnel(make_conn("ssh"))

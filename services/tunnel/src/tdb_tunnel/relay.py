# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Túnel kind=proxy: relay TCP local que hace CONNECT SOCKS5 por cada conexión entrante.
from __future__ import annotations

import socket
import threading
from collections.abc import Callable
from typing import Any, Protocol, Self

from tdb_contracts import Connection, TunnelKind

from tdb_tunnel.base import Endpoint
from tdb_tunnel.command import LOCAL_ADDR
from tdb_tunnel.errors import TunnelError, TunnelNotNeeded
from tdb_tunnel.events import EventCallback, EventKind, TunnelEvent, TunnelState, emit
from tdb_tunnel.socks5 import (
    Socks5Error,
    parse_auth_reply,
    parse_method_reply,
    read_reply,
    socks5_auth_request,
    socks5_connect_request,
    socks5_greeting,
)

CHUNK = 65536
ACCEPT_TICK = 0.2


class SockLike(Protocol):
    def recv(self, n: int, /) -> bytes: ...
    def sendall(self, data: bytes, /) -> None: ...
    def shutdown(self, how: int, /) -> None: ...
    def close(self) -> None: ...


class ListenerLike(Protocol):
    def accept(self) -> tuple[SockLike, Any]: ...
    def getsockname(self) -> tuple[str, int]: ...
    def close(self) -> None: ...


Connector = Callable[[str, int], SockLike]
ListenerFactory = Callable[[str, int], ListenerLike]


def tcp_connector(timeout: float = 10.0) -> Connector:
    def connect(host: str, port: int) -> SockLike:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(None)
        return sock

    return connect


class TcpListener:
    """Listener real; accept() lanza TimeoutError cada ACCEPT_TICK para revisar el cierre."""

    def __init__(self, host: str, port: int) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self._sock.bind((host, port))
            self._sock.listen(16)
            self._sock.settimeout(ACCEPT_TICK)
        except BaseException:
            self._sock.close()
            raise

    def accept(self) -> tuple[SockLike, Any]:
        return self._sock.accept()

    def getsockname(self) -> tuple[str, int]:
        host, port = self._sock.getsockname()[:2]
        return str(host), int(port)

    def close(self) -> None:
        self._sock.close()


def _drop(sock: SockLike) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def _recv_exact(sock: SockLike, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise Socks5Error("el proxy cerró la conexión durante el handshake")
        buf += chunk
    return buf


def negotiate(sock: SockLike, auth: tuple[str, str] | None) -> None:
    """Saludo y, con credenciales, autenticación RFC 1929. Sin credenciales solo acepta 0x00."""
    sock.sendall(socks5_greeting(auth is not None))
    parse_method_reply(_recv_exact(sock, 2), auth is not None)
    if auth is not None:
        sock.sendall(socks5_auth_request(*auth))
        parse_auth_reply(_recv_exact(sock, 2))


def handshake(sock: SockLike, host: str, port: int, auth: tuple[str, str] | None = None) -> None:
    negotiate(sock, auth)
    sock.sendall(socks5_connect_request(host, port))
    read_reply(lambda n: _recv_exact(sock, n))


class Socks5Tunnel:
    def __init__(
        self,
        conn: Connection,
        *,
        connector: Connector | None = None,
        listener_factory: ListenerFactory = TcpListener,
        thread_factory: Callable[..., threading.Thread] = threading.Thread,
        max_connections: int = 64,
        join_timeout: float = 2.0,
        on_event: EventCallback | None = None,
        proxy_password: str | None = None,
    ) -> None:
        if conn.tunnel.kind is TunnelKind.NONE:
            raise TunnelNotNeeded(f"la conexión {conn.id} no usa túnel")
        if conn.tunnel.kind is not TunnelKind.PROXY or conn.tunnel.proxy is None:
            raise TunnelError("kind=ssh no usa Socks5Tunnel: usa SshTunnelProcess")
        self._conn = conn
        self._proxy = conn.tunnel.proxy
        self._auth = self._credentials(proxy_password)
        self._connector = connector or tcp_connector()
        self._listener_factory = listener_factory
        self._thread_factory = thread_factory
        self._slots = threading.BoundedSemaphore(max_connections)
        self._join_timeout = join_timeout
        self._on_event = on_event
        self._lock = threading.RLock()
        self._reg = threading.Lock()
        self._state = TunnelState.IDLE
        self._listener: ListenerLike | None = None
        self._accept_thread: threading.Thread | None = None
        self._socks: set[SockLike] = set()
        self._threads: set[threading.Thread] = set()
        self._port: int | None = None
        self._closing = False

    def _credentials(self, password: str | None) -> tuple[str, str] | None:
        """Falla cerrado: un proxy con usuario sin contraseña válida no abre nada."""
        user = self._proxy.user
        if user is None:
            return None
        if not password:
            raise TunnelError("el proxy SOCKS5 requiere contraseña y no se proporcionó")
        socks5_auth_request(user, password)
        return user, password

    def __repr__(self) -> str:
        return f"Socks5Tunnel(id={self._conn.id!r}, state={self._state.value})"

    @property
    def connection_id(self) -> str:
        return self._conn.id

    @property
    def state(self) -> TunnelState:
        return self._state

    @property
    def endpoint(self) -> Endpoint:
        if self._port is None or self._state is not TunnelState.OPEN:
            raise TunnelError("el túnel no está abierto")
        return (LOCAL_ADDR, self._port)

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _emit(self, kind: EventKind, message: str = "") -> None:
        emit(self._on_event, TunnelEvent(kind, self._conn.id, message))

    def is_alive(self) -> bool:
        thread = self._accept_thread
        if self._state is not TunnelState.OPEN or thread is None:
            return False
        if thread.is_alive():
            return True
        with self._lock:
            if self._state is not TunnelState.OPEN:
                return False
            self._state = TunnelState.DOWN
        self._emit(EventKind.DOWN, "el relay local dejó de escuchar")
        return False

    def open(self) -> Endpoint:
        with self._lock:
            if self.is_alive():
                return self.endpoint
            self._teardown()
            try:
                self._probe_proxy()
                listener = self._listener_factory(LOCAL_ADDR, 0)
            except TunnelError as exc:
                self._fail(str(exc))
                raise
            except OSError as exc:
                self._fail(f"no se pudo abrir el relay local: {exc.__class__.__name__}")
                raise TunnelError(
                    f"no se pudo abrir el relay local: {exc.__class__.__name__}"
                ) from exc
            self._closing = False
            self._listener = listener
            self._port = listener.getsockname()[1]
            thread = self._thread_factory(target=self._accept_loop, args=(listener,), daemon=True)
            self._accept_thread = thread
            self._state = TunnelState.OPEN
            thread.start()
        self._emit(EventKind.OPENED, f"{LOCAL_ADDR}:{self._port}")
        return self.endpoint

    def _fail(self, message: str) -> None:
        self._state = TunnelState.DOWN
        self._emit(EventKind.FAILED, message)

    def _probe_proxy(self) -> None:
        """Verifica alcance y método del proxy sin tocar el destino."""
        try:
            sock = self._connector(self._proxy.host, self._proxy.port)
        except OSError as exc:
            raise TunnelError(
                f"proxy {self._proxy.host}:{self._proxy.port} inalcanzable "
                f"({exc.__class__.__name__})"
            ) from exc
        try:
            negotiate(sock, self._auth)
        except OSError as exc:
            raise TunnelError(f"fallo al hablar con el proxy: {exc.__class__.__name__}") from exc
        finally:
            _drop(sock)

    def _accept_loop(self, listener: ListenerLike) -> None:
        while not self._closing:
            try:
                client, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            if self._closing or not self._slots.acquire(blocking=False):
                _drop(client)
                continue
            with self._reg:
                self._socks.add(client)
            worker = self._thread_factory(target=self._serve, args=(client,), daemon=True)
            with self._reg:
                self._threads.add(worker)
            worker.start()

    def _serve(self, client: SockLike) -> None:
        upstream: SockLike | None = None
        try:
            upstream = self._connector(self._proxy.host, self._proxy.port)
            with self._reg:
                self._socks.add(upstream)
            handshake(upstream, self._conn.host, self._conn.port, self._auth)
            back = self._thread_factory(target=self._pipe, args=(upstream, client), daemon=True)
            back.start()
            self._pipe(client, upstream)
            back.join(self._join_timeout)
        except (OSError, TunnelError):
            pass
        finally:
            for sock in (client, upstream):
                if sock is not None:
                    _drop(sock)
                    with self._reg:
                        self._socks.discard(sock)
            with self._reg:
                self._threads.discard(threading.current_thread())
            self._slots.release()

    @staticmethod
    def _pipe(src: SockLike, dst: SockLike) -> None:
        try:
            while data := src.recv(CHUNK):
                dst.sendall(data)
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            _drop(src)
            _drop(dst)

    def _teardown(self) -> None:
        self._closing = True
        listener, self._listener = self._listener, None
        if listener is not None:
            try:
                listener.close()
            except OSError:
                pass
        with self._reg:
            socks = list(self._socks)
        for sock in socks:
            _drop(sock)
        with self._reg:
            threads = list(self._threads)
        if self._accept_thread is not None:
            threads.append(self._accept_thread)
        for thread in threads:
            if thread is not threading.current_thread() and thread.is_alive():
                thread.join(self._join_timeout)
        self._accept_thread = None
        self._port = None

    def close(self) -> None:
        with self._lock:
            self._teardown()
            was, self._state = self._state, TunnelState.CLOSED
        if was is not TunnelState.CLOSED:
            self._emit(EventKind.CLOSED, "túnel cerrado")

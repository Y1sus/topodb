# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Dobles de prueba del servicio tunnel: conexiones, procesos, reloj y sockets en memoria.
# ruff: noqa: S105
from __future__ import annotations

import queue
import subprocess
import threading
import time
from typing import Any

from tdb_contracts import SCHEMA_VERSION, Connection

PASSPHRASE = "s3cr3t-pass-XYZ"


def make_conn(kind: str = "ssh", **ssh: Any) -> Connection:
    data: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id": "demo",
        "name": "Demo",
        "engine": "mysql",
        "host": "db.internal",
        "port": 3306,
        "user": "app",
        "environment": "develop",
        "tunnel": {"kind": kind},
    }
    if kind == "ssh":
        data["tunnel"]["ssh"] = {"host": "bastion.example.com", **ssh}
    elif kind == "proxy":
        data["tunnel"]["proxy"] = {"host": "proxy.local", "port": 1080}
    return Connection.from_dict(data)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeProc:
    def __init__(
        self,
        stderr: str = "",
        dies_after_polls: int | None = None,
        ignores_terminate: bool = False,
    ) -> None:
        self.rc: int | None = None
        self.stderr = stderr
        self.polls = 0
        self.dies_after_polls = dies_after_polls
        self.ignores_terminate = ignores_terminate
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        self.polls += 1
        if self.rc is None and self.dies_after_polls is not None:
            if self.polls > self.dies_after_polls:
                self.rc = 255
        return self.rc

    def terminate(self) -> None:
        self.terminated = True
        if not self.ignores_terminate:
            self.rc = -15

    def kill(self) -> None:
        self.killed = True
        self.rc = -9

    def wait(self, timeout: float | None = None) -> int:
        if self.rc is None:
            raise subprocess.TimeoutExpired("ssh", timeout or 0)
        return self.rc

    def stderr_text(self) -> str:
        return self.stderr


class Spawner:
    """spawn falso: entrega procesos en orden y registra argv y env."""

    def __init__(self, *procs: FakeProc) -> None:
        self.procs = list(procs)
        self.calls: list[tuple[list[str], dict[str, str] | None]] = []

    def __call__(self, argv: Any, env: Any) -> FakeProc:
        self.calls.append((list(argv), None if env is None else dict(env)))
        return self.procs.pop(0)


def wait_for(cond: Any, timeout: float = 1.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return cond()


class FakeSock:
    """Socket en memoria: lo enviado se acumula en `sent` y llega al `peer` si existe."""

    def __init__(self, preload: bytes = b"") -> None:
        self._q: queue.Queue[bytes | None] = queue.Queue()
        self._buf = b""
        self._eof = False
        self.closed = threading.Event()
        self.sent = bytearray()
        self.peer: FakeSock | None = None
        self.write_shut = False
        if preload:
            self._q.put(preload)

    def feed(self, data: bytes) -> None:
        self._q.put(data)

    def feed_eof(self) -> None:
        self._q.put(None)

    def recv(self, n: int, /) -> bytes:
        while not self._buf:
            if self.closed.is_set() or self._eof:
                if self.closed.is_set():
                    raise OSError("cerrado")
                return b""
            try:
                item = self._q.get(timeout=0.02)
            except queue.Empty:
                continue
            if item is None:
                self._eof = True
            else:
                self._buf += item
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def sendall(self, data: bytes, /) -> None:
        if self.closed.is_set():
            raise OSError("cerrado")
        self.sent += data
        if self.peer is not None:
            self.peer.feed(data)

    def shutdown(self, how: int, /) -> None:
        if self.closed.is_set():
            raise OSError("cerrado")
        self.write_shut = True
        if self.peer is not None:
            self.peer.feed_eof()

    def close(self) -> None:
        if not self.closed.is_set() and self.peer is not None:
            self.peer.feed_eof()
        self.closed.set()


def pair() -> tuple[FakeSock, FakeSock]:
    a, b = FakeSock(), FakeSock()
    a.peer, b.peer = b, a
    return a, b


class FakeListener:
    def __init__(self, port: int = 40123) -> None:
        self.port = port
        self._q: queue.Queue[FakeSock] = queue.Queue()
        self.closed = threading.Event()

    def push(self, sock: FakeSock) -> None:
        self._q.put(sock)

    def accept(self) -> tuple[FakeSock, Any]:
        while True:
            if self.closed.is_set():
                raise OSError("cerrado")
            try:
                return self._q.get(timeout=0.02), ("127.0.0.1", 1)
            except queue.Empty:
                raise TimeoutError from None

    def getsockname(self) -> tuple[str, int]:
        return ("127.0.0.1", self.port)

    def close(self) -> None:
        self.closed.set()

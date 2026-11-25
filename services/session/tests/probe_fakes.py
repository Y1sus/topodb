# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Dobles de la sonda «Probar conexión»: driver, túnel y almacén que registran cierres y escrituras.
# ruff: noqa: S105, S106
from __future__ import annotations

import threading
import time
from typing import Any

from session_fakes import FakeStore
from tdb_contracts import SCHEMA_VERSION, Connection

PW = "pw-sonda-secreta"
PROXY_PW = "proxy-sonda-secreta"


class StrictStore(FakeStore):
    """Almacén de solo lectura: cualquier escritura rompe la prueba."""

    def set(self, *a: Any, **kw: Any) -> None:
        raise AssertionError("la sonda no debe escribir el llavero")

    def delete(self, *a: Any, **kw: Any) -> None:
        raise AssertionError("la sonda no debe borrar del llavero")


class ProbeDriver:
    def __init__(
        self,
        *,
        tls: str | None = None,
        version: str = "8.0.36-fake",
        fail: Exception | None = None,
        tls_attr: bool = True,
        probe_gate: threading.Event | None = None,
        close_gate: threading.Event | None = None,
    ) -> None:
        self.probe_gate = probe_gate
        self.close_gate = close_gate
        self._tls = tls
        self._version = version
        self._fail = fail
        self.closed = False
        self.probes = 0
        if tls_attr:
            self.tls_info = lambda: self._tls

    def probe_version(self) -> str:
        self.probes += 1
        if self.probe_gate is not None:
            self.probe_gate.wait(5)
        if self._fail is not None:
            raise self._fail
        return self._version

    def close(self) -> None:
        if self.close_gate is not None:
            self.close_gate.wait(5)
        self.closed = True


class ProbeTunnel:
    def __init__(self, gate: threading.Event | None = None, fail: Exception | None = None) -> None:
        self.gate = gate
        self.fail = fail
        self.closed = False
        self.opened = threading.Event()

    def open(self) -> tuple[str, int]:
        self.opened.set()
        if self.gate is not None:
            self.gate.wait(5)
        if self.fail is not None:
            raise self.fail
        return ("127.0.0.1", 40555)

    def close(self) -> None:
        self.closed = True


class Rig:
    def __init__(self, **driver_kw: Any) -> None:
        self.driver_kw = driver_kw
        self.drivers: list[ProbeDriver] = []
        self.tunnels: list[ProbeTunnel] = []
        self.tunnel_calls: list[tuple[str, str | None]] = []
        self.driver_calls: list[dict[str, Any]] = []
        self.tunnel_gate: threading.Event | None = None
        self.tunnel_fail: Exception | None = None
        self.driver_fail: Exception | None = None

    def tunnel_factory(self, conn: Connection, secret: str | None, *, on_event: Any = None):
        self.tunnel_calls.append((conn.id, secret))
        tunnel = ProbeTunnel(self.tunnel_gate, self.tunnel_fail)
        self.tunnels.append(tunnel)
        return tunnel

    def driver_factory(self, conn: Connection, password: str | None, endpoint: Any, **kw: Any):
        self.driver_calls.append({"password": password, "endpoint": endpoint, **kw})
        if self.driver_fail is not None:
            raise self.driver_fail
        driver = ProbeDriver(**self.driver_kw)
        self.drivers.append(driver)
        return driver

    @property
    def all_closed(self) -> bool:
        return all(d.closed for d in self.drivers) and all(t.closed for t in self.tunnels)

    def wait_closed(self, seconds: float = 2.0) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.all_closed:
                return True
            time.sleep(0.005)
        return self.all_closed


def make(
    *,
    tunnel: str = "none",
    secret: bool = True,
    tls: dict[str, Any] | None = None,
    engine: str = "mysql",
    proxy_user: bool = True,
) -> Connection:
    data: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id": "probe-db",
        "name": "Probe",
        "engine": engine,
        "host": "db.interno",
        "port": 3306,
        "user": "app",
        "environment": "develop",
    }
    if secret:
        data["secret_ref"] = "tdb/probe-db"
    if tunnel == "ssh":
        data["tunnel"] = {"kind": "ssh", "ssh": {"host": "bastion.example.com"}}
    elif tunnel == "proxy":
        proxy: dict[str, Any] = {"host": "proxy.local", "port": 1080}
        if proxy_user:
            proxy.update(user="svc", secret_ref="tdb/probe-db-proxy")
        data["tunnel"] = {"kind": "proxy", "proxy": proxy}
    if tls is not None:
        data["tls"] = tls
    return Connection.from_dict(data)

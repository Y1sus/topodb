# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Dobles de prueba de session: driver, túnel y almacén de secretos falsos, y un armador de sesiones.
# ruff: noqa: S105, S106
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from tdb_contracts import (
    Action,
    Column,
    Connection,
    Environment,
    Policy,
    QueryResult,
    Risk,
    SecretRef,
)
from tdb_driver import (
    ConnectError,
    ConnectionLost,
    DriverClosed,
    QueryCancelled,
    QueryError,
)
from tdb_secrets import Secret, SecretsUnavailable
from tdb_session import Session, SessionEvent, open_session
from tdb_tunnel import EventKind
from tdb_tunnel import TunnelEvent as RawTunnelEvent

PASSWORD = "pw-sup3r-secreta"  # noqa: S105
PASSPHRASE = "frase-ssh-secreta"
COLS = (Column("n", "int"),)


class SimClock:
    """Reloj simulado: la latencia del driver falso avanza aquí, sin dormir."""

    def __init__(self) -> None:
        self.now = 0.0

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeCursor:
    def __init__(
        self, columns: tuple[Column, ...], rows: list[tuple], rowcount: int, elapsed: float
    ):
        self.columns = columns
        self._rows = rows
        self.rowcount = rowcount
        self.elapsed = elapsed
        self.warnings: tuple[str, ...] = ()
        self.closed = False

    def fetch(self, n: int | None = None) -> QueryResult:
        if self.closed:
            raise DriverClosed("cursor cerrado")
        take = self._rows if n is None else self._rows[:n]
        self._rows = self._rows[len(take) :]
        return QueryResult(self.columns, tuple(take), None, bool(self._rows))

    def close(self) -> None:
        self.closed = True


class FakeDriver:
    def __init__(
        self,
        *,
        clock: SimClock | None = None,
        latency: float = 0.0,
        fail_on: Iterable[str] = (),
        lost_on: Iterable[str] = (),
        block_on: Iterable[str] = (),
        leak_on: Iterable[str] = (),
        cancel_on: Iterable[str] = (),
        fail_commit: bool = False,
        fail_begin: bool = False,
        on_execute: Callable[[str], None] | None = None,
        slow_on: Iterable[str] = (),
        slow_seconds: float = 0.1,
        fail_use: Iterable[str] = (),
        lost_use: Iterable[str] = (),
        database: str | None = None,
        edit_error: BaseException | None = None,
        warnings_on: dict[str, tuple[str, ...]] | None = None,
    ) -> None:
        self.warnings_on = warnings_on or {}
        self.edit_error = edit_error
        self.edits: list[Any] = []
        self.fail_use = set(fail_use)
        self.lost_use = set(lost_use)
        self.database = database
        self.slow_on = set(slow_on)
        self.slow_seconds = slow_seconds
        self.clock = clock or SimClock()
        self.latency = latency
        self.fail_on = set(fail_on)
        self.lost_on = set(lost_on)
        self.block_on = set(block_on)
        self.leak_on = set(leak_on)
        self.cancel_on = set(cancel_on)
        self.fail_commit = fail_commit
        self.fail_begin = fail_begin
        self.on_execute = on_execute
        self.executed: list[str] = []
        self.calls: list[str] = []
        self.in_transaction = False
        self.closed = False
        self.read_only = False
        self.lost = False
        self.entered = threading.Event()
        self._release = threading.Event()
        self._busy = False
        self._active: FakeCursor | None = None
        self.cancel_calls = 0

    def _check(self) -> None:
        if self.closed:
            raise DriverClosed("el driver está cerrado")
        if self.lost:
            raise ConnectionLost("la conexión se perdió")

    def _release_active(self) -> None:
        if self._active is not None:
            self._active.close()
            self._active = None

    def execute(self, stmt: Any, *, params: Any = None, fetch_size: int = 1000) -> FakeCursor:
        self._check()
        text = stmt.text
        self._release_active()
        self.executed.append(text)
        if self.on_execute is not None:
            self.on_execute(text)
        self._busy = True
        try:
            if text in self.block_on:
                self.entered.set()
                if not self._release.wait(1.5):
                    raise AssertionError("el cancel nunca llegó al driver falso")
                self._release.clear()
                raise QueryCancelled("consulta cancelada")
            if text in self.slow_on:
                time.sleep(self.slow_seconds)
            if text in self.cancel_on:
                raise QueryCancelled("consulta cancelada")
            if text in self.lost_on:
                self.lost = True
                raise ConnectionLost("se perdió la conexión con el servidor (¿túnel caído?)")
            if text in self.leak_on:
                raise QueryError(f"fallo con {PASSWORD} dentro")
            if text in self.fail_on:
                raise QueryError(f"error simulado en: {text[:30]}")
            self.clock.advance(self.latency)
        finally:
            self._busy = False
        if text.lstrip().upper().startswith("SELECT"):
            cur = FakeCursor(COLS, [(i,) for i in range(5)], -1, self.latency)
            self._active = cur
            return cur
        cur = FakeCursor((), [], 1, self.latency)
        cur.warnings = self.warnings_on.get(text, ())
        return cur

    def cancel(self) -> None:
        self.cancel_calls += 1
        self.calls.append("cancel")
        if self._busy:
            self._release.set()

    def begin(self) -> None:
        self._check()
        self.calls.append("begin")
        if self.fail_begin:
            raise QueryError("no se pudo abrir la transacción")
        self._release_active()
        self.in_transaction = True

    def commit(self) -> None:
        self._check()
        self.calls.append("commit")
        self._release_active()
        if self.fail_commit:
            raise QueryError("commit rechazado")
        self.in_transaction = False

    def rollback(self) -> None:
        self._check()
        self.calls.append("rollback")
        self._release_active()
        self.in_transaction = False

    def apply_changes(self, change_set: Any) -> int:
        self._check()
        self.calls.append("apply_changes")
        self.edits.append(change_set)
        if self.edit_error is not None:
            if isinstance(self.edit_error, ConnectionLost):
                self.lost = True
            raise self.edit_error
        return len(change_set.changes)

    def list_databases(self) -> list[str]:
        self._check()
        self.calls.append("list_databases")
        return ["a", "b"]

    def list_schemas(self, database: str | None = None) -> list[str]:
        self._check()
        self.calls.append(f"list_schemas:{database}")
        return ["public", "ventas"]

    def list_tables(self, database: str | None = None) -> list[str]:
        self._check()
        self.calls.append(f"list_tables:{database}")
        return ["t1"]

    def list_views(self, database: str | None = None) -> list[str]:
        self._check()
        self.calls.append(f"list_views:{database}")
        return ["v1"]

    def describe(self, table: str, database: str | None = None) -> list[Column]:
        self._check()
        self.calls.append(f"describe:{table}:{database}")
        return [Column("id", "int")]

    def current_database(self) -> str | None:
        return self.database

    def use_database(self, name: str) -> None:
        self._check()
        self.calls.append(f"use:{name}")
        if name in self.lost_use:
            self.lost = True
            raise ConnectionLost("se perdió la conexión con el servidor (¿túnel caído?)")
        if name in self.fail_use:
            raise QueryError(f"Unknown database {name!r} con {PASSWORD} dentro", code=1049)
        self.database = name

    def close(self) -> None:
        if not self.closed:
            self.calls.append("close")
        self.closed = True
        self._release.set()


class FakeTunnel:
    def __init__(self, order: list[str], on_event: Callable | None, fail_open: bool = False):
        self.order = order
        self.on_event = on_event
        self.fail_open = fail_open
        self.closed = False
        self.endpoint = ("127.0.0.1", 40001)

    def open(self) -> tuple[str, int]:
        self.order.append("tunnel.open")
        if self.on_event:
            self.on_event(RawTunnelEvent(EventKind.OPENED, "dev-db", "túnel abierto"))
        if self.fail_open:
            raise RuntimeError(f"ssh falló usando {PASSPHRASE}")
        return self.endpoint

    def close(self) -> None:
        if not self.closed:
            self.order.append("tunnel.close")
        self.closed = True


class FakeStore:
    def __init__(self, values: dict[str, str] | None = None, unavailable: bool = False) -> None:
        self.values = values or {}
        self.unavailable = unavailable
        self.requested: list[str] = []

    def get(self, ref: SecretRef) -> Secret | None:
        self.requested.append(ref.ref)
        if self.unavailable:
            raise SecretsUnavailable("no hay keyring utilizable en este sistema")
        value = self.values.get(ref.ref)
        return None if value is None else Secret(value)


def connection(tunnel: str = "ssh", secret: bool = True, engine: str = "mysql") -> Connection:
    data: dict[str, Any] = {
        "id": "dev-db",
        "name": "Dev DB",
        "engine": engine,
        "host": "db.interno",
        "port": 3306,
        "user": "app",
        "environment": "develop",
        "database": "app",
    }
    if secret:
        data["secret_ref"] = "tdb/dev-db"
    if tunnel == "ssh":
        data["tunnel"] = {"kind": "ssh", "ssh": {"host": "bastion.example.com"}}
    return Connection.from_dict(data)


ENV = Environment(name="develop", color="green", policy="dev")
POLICY_OPEN = Policy(name="dev")
POLICY_STRICT = Policy(
    name="dev",
    rules=(
        (Risk.DELETE_WITHOUT_WHERE, Action.CONFIRM_TYPING_NAME),
        (Risk.DROP, Action.BLOCK),
        (Risk.TRUNCATE, Action.CONFIRM),
    ),
)
POLICY_RO = Policy(name="dev", read_only=True)


@dataclass
class Rig:
    events: list[SessionEvent] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    drivers: list[FakeDriver] = field(default_factory=list)
    tunnels: list[FakeTunnel] = field(default_factory=list)
    driver_calls: list[dict[str, Any]] = field(default_factory=list)
    tunnel_calls: list[tuple[Any, ...]] = field(default_factory=list)
    driver_kwargs: dict[str, Any] = field(default_factory=dict)
    driver_fail: list[Exception] = field(default_factory=list)
    tunnel_fail_open: bool = False
    tunnel_fail_make: bool = False

    def tunnel_factory(self, conn: Connection, passphrase: str | None, *, on_event=None):
        self.tunnel_calls.append((conn.id, passphrase))
        if self.tunnel_fail_make:
            raise RuntimeError(f"no se pudo crear con {passphrase}")
        tunnel = FakeTunnel(self.order, on_event, self.tunnel_fail_open)
        self.tunnels.append(tunnel)
        return tunnel

    def driver_factory(self, conn, password, endpoint, **kwargs: Any) -> FakeDriver:
        self.order.append("driver.open")
        self.driver_calls.append({"password": password, "endpoint": endpoint, **kwargs})
        if self.driver_fail:
            raise self.driver_fail.pop(0)
        driver = FakeDriver(
            **{"database": kwargs.get("database", conn.database)}, **self.driver_kwargs
        )
        driver.read_only = kwargs.get("read_only", False)
        self.drivers.append(driver)
        return driver

    @property
    def driver(self) -> FakeDriver:
        return self.drivers[-1]

    def open(
        self,
        conn: Connection | None = None,
        policy: Policy = POLICY_OPEN,
        *,
        store: Any = "default",
        prompt: Callable[[], str] | None = None,
        env: Environment = ENV,
        **kwargs: Any,
    ) -> Session:
        conn = conn or replace(connection(), environment=env.name)
        if store == "default":
            store = FakeStore({"tdb/dev-db": PASSWORD})
        return open_session(
            conn,
            env,
            policy,
            secrets=store,
            password_prompt=prompt,
            on_event=self.events.append,
            tunnel_factory=self.tunnel_factory,
            driver_factory=self.driver_factory,
            **kwargs,
        )

    def of(self, kind: type) -> list[Any]:
        return [e for e in self.events if isinstance(e, kind)]


def connect_error() -> ConnectError:
    return ConnectError("acceso denegado para app")

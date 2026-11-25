# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ayudas compartidas de los evals reales de MongoDB: conexiones, sesiones, políticas y llavero.
# ruff: noqa: S106
from __future__ import annotations

import dataclasses
import functools
import os
from collections.abc import Callable
from typing import Any

from keyring.backend import KeyringBackend
from tdb_contracts import Connection, Environment, Policy
from tdb_secrets import SecretStore
from tdb_session import open_session
from tdb_tunnel import make_tunnel

USER, PASSWORD = "tdb_test", "tdb_test_pw"
HOST = "127.0.0.1"

LOCAL_ENV = Environment(name="local", color="green", policy="open")
OPEN = Policy(name="open")
PROD_ENV = Environment(name="production", color="red", policy="production")
PROD = Policy.from_dict(
    {
        "name": "production",
        "delete_without_where": "block",
        "update_without_where": "block",
        "drop": "block",
        "truncate": "block",
        "ddl": "confirm_typing_name",
        "write": "confirm",
        "unclassified": "block",
    }
)
RO_ENV = Environment(name="readonly", color="blue", policy="readonly")
RO = Policy(name="readonly", read_only=True)


class MemoryKeyring(KeyringBackend):
    """Llavero en memoria: los evals nunca tocan el llavero del sistema."""

    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self._data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self._data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self._data.pop((service, username), None)


def direct_conn(port: int, database: str, ref: str) -> Connection:
    """Conexión directa al puerto publicado (sin túnel)."""
    return Connection.from_dict(
        {
            "id": ref.rsplit("/", 1)[-1],
            "name": "eval mongodb",
            "engine": "mongodb",
            "host": HOST,
            "port": port,
            "user": USER,
            "database": database,
            "environment": "local",
            "secret_ref": ref,
        }
    )


def ssh_conn(make_conn: Callable[..., Any], database: str, ref: str) -> Connection:
    """Conexión por el bastión ssh de los evals hacia el contenedor mongodb."""
    conn = make_conn("mongodb", "ssh", secret_ref=ref)
    return dataclasses.replace(conn, database=database, id=ref.rsplit("/", 1)[-1])


def open_mongo_session(
    conn: Connection,
    env: Environment,
    policy: Policy,
    *,
    ssh_bin: str | None = None,
    store: SecretStore | None = None,
    password: str = PASSWORD,
    force_read_only: bool | None = None,
    **kw: Any,
) -> Any:
    """Abre una sesión real. `force_read_only` fuerza la bandera del driver sin tocar el guardia."""
    conn = dataclasses.replace(conn, environment=env.name)
    if store is None:
        store = SecretStore(MemoryKeyring())
        store.set(conn.secret_ref, password)
    if force_read_only is not None:
        from tdb_driver import open_driver

        def factory(*a: Any, **k: Any) -> Any:
            return open_driver(*a, **{**k, "read_only": force_read_only})

        kw["driver_factory"] = factory
    if ssh_bin is not None:
        kw["tunnel_factory"] = functools.partial(make_tunnel, ssh_bin=ssh_bin)
    kw.setdefault("connect_timeout", 15.0)
    return open_session(conn, env, policy, secrets=store, **kw)


def rss_mb() -> float:
    """RSS actual (no el máximo histórico) del proceso, en MB."""
    with open("/proc/self/statm", encoding="ascii") as fh:
        return int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1024 / 1024

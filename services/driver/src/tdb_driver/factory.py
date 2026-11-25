# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Fábrica open_driver: despacha por motor y abre la conexión de sesión.
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tdb_contracts import Connection, Engine

from tdb_driver.base import Driver
from tdb_driver.mongo_driver import MongoDriver
from tdb_driver.mysql_driver import MySqlDriver
from tdb_driver.pg_driver import PgDriver

MAX_PORT = 65535
DRIVERS: dict[Engine, type[Driver]] = {
    Engine.POSTGRESQL: PgDriver,
    Engine.MONGODB: MongoDriver,
}


def open_driver(
    conn: Connection,
    password: str | None = None,
    endpoint: tuple[str, int] | None = None,
    *,
    connect_timeout: float = 10.0,
    autocommit: bool = True,
    database: str | None = None,
    connect_factory: Callable[..., Any] | None = None,
    read_only: bool = False,
) -> Driver:
    if not isinstance(read_only, bool):
        raise TypeError("read_only debe ser bool")
    if endpoint is not None:
        host, port = endpoint
        if not isinstance(host, str) or not host or not 1 <= int(port) <= MAX_PORT:
            raise ValueError("endpoint debe ser (host, puerto) válido")
        endpoint = (host, int(port))
    cls = DRIVERS.get(conn.engine, MySqlDriver)
    driver = cls(
        conn,
        password,
        endpoint,
        connect_timeout=connect_timeout,
        autocommit=autocommit,
        database=database if database is not None else conn.database,
        connect_factory=connect_factory,
        read_only=read_only,
    )
    driver._connect()
    return driver

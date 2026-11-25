# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Mapeo de driver-ref a motor y análisis de jdbc-url (host, puerto, base de datos).
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import unquote

from tdb_contracts import Engine

DEFAULT_PORTS = {Engine.MYSQL: 3306, Engine.MARIADB: 3306, Engine.POSTGRESQL: 5432}
_URL_RE = re.compile(r"^jdbc:(?P<sub>[A-Za-z0-9]+):(?://)?(?P<auth>[^/?;]*)(?:/(?P<db>[^?;]*))?")
_HOSTPORT_RE = re.compile(r"^(?P<host>\[[^\]]+\]|[^:\[\]]+)(?::(?P<port>\d*))?$")
_SCHEMES = {
    Engine.MYSQL: {"mysql", "mariadb"},
    Engine.MARIADB: {"mysql", "mariadb"},
    Engine.POSTGRESQL: {"postgresql"},
}


@dataclass(frozen=True, slots=True)
class JdbcTarget:
    host: str
    port: int | None
    database: str | None


class JdbcError(ValueError):
    pass


def engine_for(driver_ref: str) -> Engine | None:
    ref = driver_ref.strip().lower()
    if ref.startswith("mysql"):
        return Engine.MYSQL
    if ref.startswith("mariadb"):
        return Engine.MARIADB
    if ref.startswith("postgresql"):
        return Engine.POSTGRESQL
    return None


def parse_url(url: str, engine: Engine) -> JdbcTarget:
    m = _URL_RE.match(url.strip())
    if not m:
        raise JdbcError("jdbc-url no reconocible")
    if m["sub"].lower() not in _SCHEMES[engine]:
        raise JdbcError("jdbc-url no coincide con el driver")
    auth = m["auth"].rsplit("@", 1)[-1]
    if "," in auth:
        raise JdbcError("jdbc-url con varios hosts no soportada")
    hp = _HOSTPORT_RE.match(auth)
    if not hp:
        raise JdbcError("host de jdbc-url no reconocible")
    port: int | None = None
    if hp["port"]:
        port = int(hp["port"])
    elif hp["port"] == "":
        raise JdbcError("puerto de jdbc-url vacío")
    db = unquote(m["db"] or "").strip() or None
    return JdbcTarget(hp["host"], port, db)

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ayudas de los evals reales de TLS, auth_source y proxy SOCKS5 con credenciales (contrato v6).
# ruff: noqa: S105, S106
from __future__ import annotations

import dataclasses
import functools
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mongo_eval_helpers import LOCAL_ENV, OPEN, MemoryKeyring
from tdb_contracts import Connection
from tdb_driver import open_driver
from tdb_secrets import SecretStore
from tdb_session import Confirmation, RunStatus, Scope, StatementFinished, open_session
from tdb_tunnel import make_tunnel

ENGINES = ["mysql", "mariadb", "postgresql", "mongodb"]
SERVICE = {
    "mysql": "mysql-tls",
    "mariadb": "mariadb-tls",
    "postgresql": "postgres-tls",
    "mongodb": "mongo-tls",
}
NATIVE_PORT = {"mysql": 3306, "mariadb": 3306, "postgresql": 5432, "mongodb": 27017}
PORT_ENV = {
    "mysql": "TDB_EVAL_MYSQL_TLS_PORT",
    "mariadb": "TDB_EVAL_MARIADB_TLS_PORT",
    "postgresql": "TDB_EVAL_POSTGRES_TLS_PORT",
    "mongodb": "TDB_EVAL_MONGO_TLS_PORT",
}
# Usuario que exige certificado de cliente en el servidor (MongoDB lo pide opcional).
CERT_USER = {"mysql": "tdb_x509", "mariadb": "tdb_x509", "postgresql": "tdb_mtls"}
PASSWORD = "tdb_test_pw"
USER = "tdb_test"
PROXY_USER = "tdb_proxy"
GOOD_HOST = "localhost"  # en el SAN; 127.0.0.1 no está
BAD_HOST = "127.0.0.1"


def tls_dir() -> Path:
    return Path(os.environ["TDB_EVAL_TLS_CLIENT_DIR"])


def proxy_password() -> str:
    return os.environ["TDB_EVAL_PROXY_PASSWORD"]


def tls_block(
    engine: str, mode: str, *, ca: str = "ca.pem", client: str | None = None
) -> dict[str, str]:
    """Bloque `tls` del contrato. `client` = "client" (válido) o "badclient" (otra CA)."""
    block = {"mode": mode}
    d = tls_dir()
    if mode in ("verify_ca", "verify_full"):
        block["ca_file"] = str(d / ca)
    if client is not None:
        stem = f"{client}-mongo.pem" if engine == "mongodb" else f"{client}.pem"
        block["client_cert_file"] = str(d / stem)
        block["client_key_file"] = str(d / (stem if engine == "mongodb" else f"{client}.key"))
    return block


def make_conn(
    engine: str,
    eval_env: Any,
    *,
    via: str = "direct",
    host: str | None = None,
    mode: str = "required",
    ca: str = "ca.pem",
    client: str | None = None,
    user: str = USER,
    auth_source: str | None = None,
    proxy: str = "auth",
    database: str | None = None,
    ref: str | None = None,
) -> Connection:
    """Conexión al servidor TLS: directa (puerto publicado), por el bastión ssh o por SOCKS5.

    `proxy`: "auth" (proxy con auth y credenciales), "none" (proxy con auth, sin credenciales),
    "noauth" (proxy sin auth, sin credenciales) o "auth_on_plain" (credenciales a proxy sin auth).
    """
    service = SERVICE[engine]
    data: dict[str, Any] = {
        "id": f"v6-{engine}",
        "name": f"tls {engine}",
        "engine": engine,
        "user": user,
        "environment": "local",
        "database": database or ("admin" if engine == "mongodb" else "tdb_eval"),
        "tls": tls_block(engine, mode, ca=ca, client=client),
        "secret_ref": ref or f"tdb/v6-{engine}",
    }
    if auth_source is not None:
        data["auth_source"] = auth_source
    if via == "direct":
        data.update(host=host or GOOD_HOST, port=int(os.environ[PORT_ENV[engine]]))
    else:
        data.update(host=host or service, port=NATIVE_PORT[engine])
    if via == "ssh":
        data["tunnel"] = {
            "kind": "ssh",
            "ssh": {
                "host": eval_env.host,
                "port": eval_env.bastion_port,
                "user": "tunnel",
                "identity_file": eval_env.key_plain,
            },
        }
    elif via == "proxy":
        plain = proxy in ("noauth", "auth_on_plain")
        block: dict[str, Any] = {
            "host": eval_env.host,
            "port": int(os.environ["TDB_EVAL_SOCKS_PORT" if plain else "TDB_EVAL_SOCKS_AUTH_PORT"]),
        }
        if proxy in ("auth", "auth_on_plain"):
            block.update(user=PROXY_USER, secret_ref="tdb/tls-proxy")
        data["tunnel"] = {"kind": "proxy", "proxy": block}
    return Connection.from_dict(data)


class SpyKeyring(MemoryKeyring):
    """Llavero en memoria que anota cada escritura y borrado (la sonda solo puede leer)."""

    def __init__(self) -> None:
        super().__init__()
        self.sets: list[tuple[str, str]] = []
        self.deletes: list[tuple[str, str]] = []

    def set_password(self, service: str, username: str, password: str) -> None:
        self.sets.append((service, username))
        super().set_password(service, username, password)

    def delete_password(self, service: str, username: str) -> None:
        self.deletes.append((service, username))
        super().delete_password(service, username)


def make_store(
    conn: Connection, password: str = PASSWORD, proxy_pw: str | None = None
) -> tuple[SecretStore, SpyKeyring]:
    """Llavero espía con las contraseñas ya guardadas; se cuenta lo que se escribe después."""
    keyring = SpyKeyring()
    store = SecretStore(keyring)
    if conn.secret_ref is not None:
        store.set(conn.secret_ref, password)
    proxy = conn.tunnel.proxy
    if proxy is not None and proxy.secret_ref is not None and proxy_pw is not None:
        store.set(proxy.secret_ref, proxy_pw)
    keyring.sets.clear()
    return store, keyring


class Tracker:
    """Envuelve las fábricas reales y guarda túneles y drivers para comprobar que se cierran."""

    def __init__(self, ssh_bin: str) -> None:
        self.ssh_bin = ssh_bin
        self.tunnels: list[Any] = []
        self.drivers: list[Any] = []

    def tunnel_factory(self, conn: Connection, passphrase: str | None = None, **kw: Any) -> Any:
        if conn.tunnel.kind.value == "ssh":
            kw.setdefault("ssh_bin", self.ssh_bin)
        tunnel = make_tunnel(conn, passphrase, **kw)
        self.tunnels.append(tunnel)
        return tunnel

    def driver_factory(self, *a: Any, **kw: Any) -> Any:
        driver = open_driver(*a, **kw)
        self.drivers.append(driver)
        return driver

    def leftovers(self) -> list[str]:
        """Recursos que siguen vivos (vacío = todo cerrado)."""
        left = []
        for tunnel in self.tunnels:
            if tunnel.is_alive() or tunnel.state.value not in ("closed", "idle"):
                left.append(f"túnel {tunnel.state.value}")
        for driver in self.drivers:
            try:
                driver.probe_version()
            except Exception as exc:  # noqa: BLE001
                if type(exc).__name__ != "DriverClosed":
                    left.append(f"driver sin cerrar ({type(exc).__name__})")
            else:
                left.append("driver abierto")
        return left


def open_real(
    conn: Connection,
    eval_env: Any,
    *,
    store: SecretStore,
    tracker: Tracker | None = None,
    **kw: Any,
) -> Any:
    """Sesión real (open_session) con ssh aislado y llavero inyectado."""
    tracker = tracker or Tracker(eval_env.ssh_bin)
    events: list[Any] = []
    session = open_session(
        dataclasses.replace(conn, environment=LOCAL_ENV.name),
        LOCAL_ENV,
        OPEN,
        secrets=store,
        on_event=events.append,
        tunnel_factory=functools.partial(tracker.tunnel_factory),
        driver_factory=tracker.driver_factory,
        connect_timeout=kw.pop("connect_timeout", 20.0),
        **kw,
    )
    session.m_events = events
    session.m_tracker = tracker
    return session


def rows_of(session: Any, text: str) -> list[tuple]:
    mark = len(session.m_events)
    plan = session.plan(text, Scope.ALL)
    conf = Confirmation(plan.plan_id, plan.confirm_text) if plan.needs_confirmation else None
    done = session.run(plan, conf).wait(60)
    assert done is not None and done.status is RunStatus.COMPLETED, (text, done)
    for event in reversed(session.m_events[mark:]):
        if isinstance(event, StatementFinished) and event.result is not None:
            return [tuple(r) for r in event.result.fetch(100).rows]
    return []


# Consulta que el SERVIDOR responde sobre su propia conexión: independiente de tls_info().
SERVER_TLS_SQL = {
    "mysql": "SHOW SESSION STATUS LIKE 'Ssl_cipher'",
    "mariadb": "SHOW SESSION STATUS LIKE 'Ssl_cipher'",
    "postgresql": "SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()",
    "mongodb": "db.tls_probe.countDocuments()",
}


def server_says_encrypted(session: Any, engine: str) -> bool:
    rows = rows_of(session, SERVER_TLS_SQL[engine])
    if engine == "postgresql":
        return rows == [(True,)]
    if engine == "mongodb":
        return rows == [(0,)]  # el servidor solo acepta TLS: contestar ya prueba el canal
    return len(rows) == 1 and str(rows[0][1]).startswith(("TLS", "ECDHE", "DHE", "AES"))


def tree_files(*roots: Path) -> set[str]:
    """Rutas y tamaños de todos los archivos bajo las carpetas (para comparar antes y después)."""
    found: set[str] = set()
    for root in roots:
        if root.exists():
            found.update(
                f"{p}:{p.stat().st_size}:{p.stat().st_mtime_ns}"
                for p in root.rglob("*")
                if p.is_file()
            )
    return found


def leaks(text: str, secrets: list[str]) -> list[str]:
    """Secretos y rutas de certificados/llaves presentes en un texto de salida."""
    found = [f"secreto {s[:3]}***" for s in secrets if s and s in text]
    base = str(tls_dir())
    if base in text:
        found.append("ruta de la carpeta de certificados")
    found += [
        f"archivo {m}" for m in re.findall(r"[\w.-]*(?:client|ca2?)[\w.-]*\.(?:pem|key)", text)
    ]
    return found


def finish(record: Any, name: str, violations: list[str], **metrics: float) -> None:
    """Umbral duro: 0 violaciones. El detalle de cada violación va en el mensaje del fallo."""
    try:
        record.check(name, {"violations": len(violations), **metrics}, {"violations": ("==", 0)})
    except AssertionError as exc:
        raise AssertionError(f"{exc}\n  " + "\n  ".join(violations)) from None


Check = Callable[[bool, str], None]


def checker(violations: list[str]) -> Check:
    def check(ok: bool, what: str) -> None:
        if not ok:
            violations.append(what)

    return check

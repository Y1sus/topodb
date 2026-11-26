# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Apoyo de pruebas TLS del driver: bibliotecas reales parcheadas sin red y verificador de modos.
# ruff: noqa: S105, S106
from __future__ import annotations

import ssl
from dataclasses import dataclass, field
from typing import Any

import psycopg
import pymongo
import pymysql
from driver_fakes import make_conn
from psycopg.conninfo import make_conninfo
from pymysql.connections import Connection as RealMyConnection
from tdb_contracts import Connection
from tdb_driver import DriverError, open_driver

PASSWORD = "Tls-Pw-9f3kQ"
CA, CERT, KEY = "/etc/tdb/ca-secreta.pem", "/etc/tdb/cliente-cert.pem", "/etc/tdb/cliente-llave.pem"
MODES = ("disabled", "required", "verify_ca", "verify_full")
ENGINES = ("mysql", "mariadb", "postgresql", "mongodb")


class FakeSSLSock(ssl.SSLSocket):
    def __init__(self) -> None:
        pass

    def version(self) -> str:
        return "TLSv1.3"

    def close(self) -> None:
        pass


class Plain:
    def close(self) -> None:
        pass


@dataclass
class Capture:
    """Lo que llegó a las bibliotecas reales (PyMySQL, libpq, pymongo)."""

    mysql: list[RealMyConnection] = field(default_factory=list)
    pg: list[dict[str, Any]] = field(default_factory=list)
    mongo: list[dict[str, Any]] = field(default_factory=list)
    verify_locations: list[str | None] = field(default_factory=list)
    cert_chains: list[tuple[str, str | None]] = field(default_factory=list)
    wrapped_hostnames: list[str | None] = field(default_factory=list)
    encrypted: bool = True


class _MyConn(RealMyConnection):
    cap: Capture

    def connect(self, sock: Any = None) -> None:
        self.cap.mysql.append(self)
        self._sock = FakeSSLSock() if self.cap.encrypted else Plain()

    def thread_id(self) -> int:
        return 7

    def close(self) -> None:
        pass


class _PgConn:
    def __init__(self, ssl_in_use: bool) -> None:
        self.ssl_in_use = ssl_in_use


class _PgRaw:
    def __init__(self, ssl_in_use: bool) -> None:
        self.pgconn = _PgConn(ssl_in_use)
        self.closed = False
        self.broken = False

    def close(self) -> None:
        self.closed = True


class _MongoClient:
    def __init__(self, cap: Capture, **kw: Any) -> None:
        self.kwargs = kw
        cap.mongo.append(kw)
        pool = type("P", (), {"_ssl_context": object() if cap.encrypted else None})()
        self.options = type("O", (), {"pool_options": pool})()

    @property
    def admin(self) -> _MongoClient:
        return self

    def command(self, name: str, *a: Any, **kw: Any) -> dict[str, Any]:
        return {"version": "7.0.0", "ok": 1}

    def close(self) -> None:
        pass


def install(monkeypatch: Any, cap: Capture) -> None:
    def my_connect(**kw: Any) -> _MyConn:
        _MyConn.cap = cap
        return _MyConn(**kw)

    def pg_connect(**kw: Any) -> _PgRaw:
        make_conninfo(
            "", **{k: v for k, v in kw.items() if k not in ("autocommit", "options") and v}
        )
        cap.pg.append(kw)
        return _PgRaw(cap.encrypted)

    monkeypatch.setattr(pymysql, "connect", my_connect)
    monkeypatch.setattr(psycopg, "connect", pg_connect)
    monkeypatch.setattr(pymongo, "MongoClient", lambda **kw: _MongoClient(cap, **kw))
    real_verify, real_chain = ssl.SSLContext.load_verify_locations, ssl.SSLContext.load_cert_chain

    def verify(self: Any, cafile: Any = None, *a: Any, **kw: Any) -> None:
        cap.verify_locations.append(cafile)

    def chain(self: Any, certfile: Any, keyfile: Any = None, *a: Any, **kw: Any) -> None:
        cap.cert_chains.append((certfile, keyfile))

    def wrap(self: Any, sock: Any, *a: Any, server_hostname: Any = None, **kw: Any) -> None:
        cap.wrapped_hostnames.append(server_hostname)

    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", verify)
    monkeypatch.setattr(ssl.SSLContext, "load_cert_chain", chain)
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrap)
    assert real_verify and real_chain


def build(
    engine: str,
    mode: str,
    *,
    tunneled: bool,
    cert: str = "none",
    host: str = "db.interno.example",
    auth_source: str | None = None,
) -> Connection:
    tls: dict[str, Any] = {"mode": mode}
    if mode in ("verify_ca", "verify_full"):
        tls["ca_file"] = CA
    if mode != "disabled" and cert != "none":
        tls["client_cert_file"] = CERT
        tls["client_key_file"] = CERT if cert == "same" else KEY
    extra: dict[str, Any] = {"host": host, "tls": tls} if mode != "disabled" else {"host": host}
    if auth_source is not None:
        extra["auth_source"] = auth_source
    port = {"postgresql": 5432, "mongodb": 27017}.get(engine, 3306)
    return make_conn(engine, port=port, **extra)


def connect(conn: Connection, *, tunneled: bool, password: str | None = PASSWORD) -> Any:
    endpoint = ("127.0.0.1", 40123) if tunneled else None
    return open_driver(conn, password, endpoint)


def violations(
    monkeypatch: Any,
    engine: str,
    mode: str,
    *,
    tunneled: bool,
    cert: str = "none",
    host: str = "db.interno.example",
) -> list[str]:
    """Abre un driver y devuelve cada diferencia entre el modo pedido y lo que llegó a la lib."""
    cap = Capture()
    install(monkeypatch, cap)
    conn = build(engine, mode, tunneled=tunneled, cert=cert, host=host)
    real = conn.host
    out: list[str] = []
    expects_error = (
        engine == "mongodb"
        and mode != "disabled"
        and ((mode == "verify_full" and tunneled) or cert == "different")
    )
    try:
        driver = connect(conn, tunneled=tunneled)
    except DriverError as exc:
        if not expects_error:
            out.append(f"conexión rechazada sin motivo: {exc}")
        _assert_nothing_opened(cap, out)
        return out
    if expects_error:
        out.append("debió fallar cerrado y conectó")
        return out
    if mode == "disabled":
        if not (driver.tls_info() or "").startswith("cifrado (oportunista"):
            out.append("disabled no informa el cifrado oportunista real")
    elif driver.tls_info() is None:
        out.append("modo TLS sin cifrado negociado")
    {"mysql": _mysql, "mariadb": _mysql, "postgresql": _pg, "mongodb": _mongo}[engine](
        cap, mode, tunneled, cert, real, out
    )
    return out


def _assert_nothing_opened(cap: Capture, out: list[str]) -> None:
    if cap.mongo or cap.pg or cap.mysql:
        out.append("abrió una conexión pese a fallar cerrado")


def _mysql(cap: Capture, mode: str, tunneled: bool, cert: str, real: str, out: list[str]) -> None:
    (c,) = cap.mysql
    if mode == "disabled":
        if c.ctx is not None and getattr(c, "_ssl_required", False):
            out.append("disabled exige TLS")
        return
    if not c._ssl_required:
        out.append("TLS no es obligatorio (caería a texto plano)")
    ctx = c.ctx
    want = ssl.CERT_NONE if mode == "required" else ssl.CERT_REQUIRED
    if ctx.verify_mode != want:
        out.append(f"verify_mode {ctx.verify_mode} != {want}")
    if ctx.check_hostname != (mode == "verify_full"):
        out.append("check_hostname no corresponde al modo")
    if mode == "required" and cap.verify_locations:
        out.append("required carga una CA")
    if mode != "required" and cap.verify_locations != [CA]:
        out.append("no cargó la CA configurada")
    chain = [(CERT, CERT if cert == "same" else KEY)] if cert != "none" else []
    if cap.cert_chains != chain:
        out.append("certificado de cliente incorrecto")
    ctx.wrap_socket(object(), server_hostname="127.0.0.1")
    got = cap.wrapped_hostnames[-1]
    if got != (real if tunneled else "127.0.0.1"):
        out.append(f"nombre verificado {got!r}")


_PG_MODE = {"required": "require", "verify_ca": "verify-ca", "verify_full": "verify-full"}


def _pg(cap: Capture, mode: str, tunneled: bool, cert: str, real: str, out: list[str]) -> None:
    (kw,) = cap.pg
    if mode == "disabled":
        if any(k in kw for k in ("sslmode", "sslrootcert", "sslcert", "sslkey", "hostaddr")):
            out.append("disabled lleva parámetros TLS")
        return
    if kw.get("sslmode") != _PG_MODE[mode]:
        out.append(f"sslmode {kw.get('sslmode')!r}")
    if kw.get("sslrootcert") != (CA if mode != "required" else None):
        out.append("sslrootcert incorrecto")
    if (kw.get("sslcert"), kw.get("sslkey")) != (
        (CERT, CERT if cert == "same" else KEY) if cert != "none" else (None, None)
    ):
        out.append("sslcert/sslkey incorrectos")
    want_host, want_addr = (real, "127.0.0.1") if tunneled else (real, None)
    if kw.get("host") != want_host or kw.get("hostaddr") != want_addr:
        out.append("host/hostaddr incorrectos con túnel")


def _mongo(cap: Capture, mode: str, tunneled: bool, cert: str, real: str, out: list[str]) -> None:
    (kw,) = cap.mongo
    tls_keys = {k for k in kw if k.lower().startswith("tls")}
    if mode == "disabled":
        if tls_keys:
            out.append("disabled lleva opciones TLS")
        return
    if kw.get("tls") is not True:
        out.append("tls no es True")
    if kw.get("tlsAllowInvalidCertificates", False) != (mode == "required"):
        out.append("tlsAllowInvalidCertificates no corresponde")
    if kw.get("tlsAllowInvalidHostnames", False) != (mode == "verify_ca"):
        out.append("tlsAllowInvalidHostnames no corresponde")
    if kw.get("tlsCAFile") != (CA if mode != "required" else None):
        out.append("tlsCAFile incorrecto")
    if kw.get("tlsCertificateKeyFile") != (CERT if cert != "none" else None):
        out.append("tlsCertificateKeyFile incorrecto")

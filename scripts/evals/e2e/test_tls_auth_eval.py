# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals reales del contrato v6 (TLS, auth_source, SOCKS5 con credenciales) con servidores TLS.
# ruff: noqa: S105, S106
from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("tdb_session")
from tdb_session import ConnectFailed, test_connection  # noqa: E402
from tls_auth_helpers import (  # noqa: E402
    BAD_HOST,
    CERT_USER,
    ENGINES,
    PASSWORD,
    PORT_ENV,
    SERVICE,
    USER,
    Tracker,
    checker,
    finish,
    leaks,
    make_conn,
    make_store,
    open_real,
    proxy_password,
    server_says_encrypted,
    tls_dir,
    tree_files,
)

pytestmark = pytest.mark.eval

ENGINE = pytest.mark.parametrize("engine", ENGINES)
SQL = pytest.mark.parametrize("engine", ["mysql", "mariadb", "postgresql"])
MONGO = pytest.mark.parametrize("engine", ["mongodb"])


class Watch:
    """Acumula toda la salida observable de la prueba y busca secretos y rutas en ella."""

    def __init__(self, caplog: Any, capfd: Any) -> None:
        self._caplog, self._capfd, self._texts = caplog, capfd, []
        self.trackers: list[Tracker] = []

    def closed(self, chk: Any, what: str) -> None:
        """Todo túnel y driver abiertos por las sondas hasta ahora deben estar cerrados."""
        left = [x for t in self.trackers for x in t.leftovers()]
        chk(not left, f"{what}: recursos sin cerrar {left}")

    def add(self, *texts: object) -> None:
        self._texts.extend(str(t) for t in texts if t)

    def leaks(self, *extra: str) -> list[str]:
        out = self._capfd.readouterr()
        blob = "\n".join([self._caplog.text, out.out, out.err, *self._texts])
        return [f"fuga: {x}" for x in leaks(blob, [PASSWORD, proxy_password(), *extra])]


@pytest.fixture
def watch(caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]) -> Watch:
    caplog.set_level(logging.DEBUG)
    return Watch(caplog, capfd)


def probe(
    conn: Any,
    eval_env: Any,
    watch: Watch,
    *,
    password: str | None = PASSWORD,
    proxy_pw: str | None = None,
    tracker: Tracker | None = None,
    store: Any = None,
    fails: bool = False,
) -> Any:
    """`test_connection` real; devuelve el resultado y deja túneles/drivers para revisar."""
    tracker = tracker or Tracker(eval_env.ssh_bin)
    store = store or make_store(conn, PASSWORD, proxy_pw)[0]
    result = test_connection(
        conn,
        password,
        proxy_password=proxy_pw,
        secret_store=store,
        tunnel_factory=tracker.tunnel_factory,
        driver_factory=tracker.driver_factory,
        # pymongo agota el plazo entero ante un fallo TLS: los casos negativos usan uno corto.
        timeout=6.0 if fails else 25.0,
    )
    watch.add(result.error)
    watch.trackers.append(tracker)
    return result


def good_tls(res: Any, mode: str) -> bool:
    return bool(res.ok and res.tls and res.tls.startswith("TLS") and res.tls.endswith(mode))


def fails_closed(res: Any) -> bool:
    timed_out = "tiempo agotado" in (res.error or "")
    return bool(
        not res.ok and res.error and not timed_out and res.tls is None and res.version is None
    )


# ---------------------------------------------------------------------------------- humo


@ENGINE
def test_tls_auth_smoke(engine, eval_env, record, watch):
    """required y verify_full conectan cifrado; un nombre que no está en el certificado falla."""
    v: list[str] = []
    chk = checker(v)
    for mode in ("required", "verify_full"):
        res = probe(make_conn(engine, eval_env, mode=mode), eval_env, watch)
        chk(good_tls(res, mode), f"{mode}: {res}")
        chk(bool(res.version) and (res.latency_ms or 0) > 0, f"{mode}: sin versión o latencia")
        watch.closed(chk, mode)
    res = probe(
        make_conn(engine, eval_env, mode="verify_full", host=BAD_HOST), eval_env, watch, fails=True
    )
    chk(fails_closed(res) and "nombre" in (res.error or ""), f"nombre distinto: {res}")
    watch.closed(chk, "nombre distinto")
    v += watch.leaks()
    finish(record, f"tls_auth_smoke_{engine}", v)


# ------------------------------------------------------------------------ required y cifrado


@ENGINE
@pytest.mark.parametrize("via", ["direct", "ssh"])
def test_tls_auth_required_encrypted_session(engine, via, eval_env, record, watch):
    """Sesión abierta con `required`: tls_info y el propio servidor confirman el cifrado."""
    v: list[str] = []
    chk = checker(v)
    conn = make_conn(engine, eval_env, via=via, mode="required")
    store, keyring = make_store(conn)
    res = probe(conn, eval_env, watch, store=store)
    chk(good_tls(res, "required"), f"probe: {res}")
    session = open_real(conn, eval_env, store=store)
    try:
        chk(server_says_encrypted(session, engine), "el servidor no ve la conexión cifrada")
        info = session._driver.tls_info()
        chk(bool(info) and info.endswith("required"), f"tls_info de la sesión: {info}")
    finally:
        session.close()
    left = session.m_tracker.leftovers()
    chk(not left, f"tras close(): {left}")
    chk(not keyring.deletes, "borró algo del llavero")
    v += watch.leaks()
    finish(record, f"tls_auth_required_{engine}_{via}", v)


# ----------------------------------------------------------------------------- verify_ca


@ENGINE
def test_tls_auth_verify_ca(engine, eval_env, record, watch):
    """verify_ca con la CA correcta pasa; con otra CA falla cerrado sin rutas de llaves."""
    v: list[str] = []
    chk = checker(v)
    ok = probe(make_conn(engine, eval_env, mode="verify_ca"), eval_env, watch)
    chk(good_tls(ok, "verify_ca"), f"CA correcta: {ok}")
    watch.closed(chk, "CA correcta")
    bad_conn = make_conn(engine, eval_env, mode="verify_ca", ca="ca2.pem")
    bad = probe(bad_conn, eval_env, watch, fails=True)
    chk(fails_closed(bad), f"otra CA: {bad}")
    chk("CA" in (bad.error or ""), f"mensaje sin mencionar la CA: {bad.error}")
    watch.closed(chk, "otra CA")
    store, _ = make_store(bad_conn)
    try:
        open_real(bad_conn, eval_env, store=store, connect_timeout=8.0).close()
        v.append("open_session abrió con otra CA")
    except ConnectFailed as exc:
        watch.add(exc)
    v += watch.leaks()
    finish(record, f"tls_auth_verify_ca_{engine}", v)


# -------------------------------------------------------------------------- verify_full


@ENGINE
def test_tls_auth_verify_full(engine, eval_env, record, watch):
    """verify_full: el nombre correcto pasa y un host que no está en el certificado falla."""
    v: list[str] = []
    chk = checker(v)
    ok = probe(make_conn(engine, eval_env, mode="verify_full"), eval_env, watch)
    chk(good_tls(ok, "verify_full"), f"nombre correcto: {ok}")
    bad_conn = make_conn(engine, eval_env, mode="verify_full", host=BAD_HOST)
    bad = probe(bad_conn, eval_env, watch, fails=True)
    chk(fails_closed(bad) and "nombre" in (bad.error or ""), f"host distinto: {bad}")
    watch.closed(chk, "host distinto")
    store, _ = make_store(bad_conn)
    try:
        open_real(bad_conn, eval_env, store=store, connect_timeout=8.0).close()
        v.append("open_session abrió con host distinto")
    except ConnectFailed as exc:
        watch.add(exc)
    v += watch.leaks()
    finish(record, f"tls_auth_verify_full_{engine}", v)


@ENGINE
def test_tls_auth_ssh_verified_name(engine, eval_env, record, watch):
    """Con túnel ssh el nombre verificado es el real, no el extremo local 127.0.0.1."""
    v: list[str] = []
    chk = checker(v)
    if engine == "mongodb":
        # pymongo no puede fijar otro nombre: verify_full con túnel falla cerrado por diseño.
        full = probe(
            make_conn(engine, eval_env, via="ssh", mode="verify_full"), eval_env, watch, fails=True
        )
        chk(fails_closed(full), f"verify_full con túnel debía fallar cerrado: {full}")
        watch.closed(chk, "verify_full con túnel")
        ca = probe(make_conn(engine, eval_env, via="ssh", mode="verify_ca"), eval_env, watch)
        chk(good_tls(ca, "verify_ca"), f"verify_ca con túnel: {ca}")
        watch.closed(chk, "verify_ca con túnel")
        other = probe(
            make_conn(engine, eval_env, via="ssh", mode="verify_ca", ca="ca2.pem"),
            eval_env,
            watch,
            fails=True,
        )
        chk(fails_closed(other), f"verify_ca con túnel y otra CA: {other}")
    else:
        ok = probe(make_conn(engine, eval_env, via="ssh", mode="verify_full"), eval_env, watch)
        chk(good_tls(ok, "verify_full"), f"nombre real por ssh: {ok}")
        watch.closed(chk, "nombre real")
        alias = f"{SERVICE[engine]}-alt"
        bad = probe(
            make_conn(engine, eval_env, via="ssh", mode="verify_full", host=alias),
            eval_env,
            watch,
            fails=True,
        )
        chk(fails_closed(bad) and "nombre" in (bad.error or ""), f"alias fuera del SAN: {bad}")
        watch.closed(chk, "alias fuera del SAN")
        store, _ = make_store(make_conn(engine, eval_env, via="ssh", mode="verify_full"))
        session = open_real(
            make_conn(engine, eval_env, via="ssh", mode="verify_full"), eval_env, store=store
        )
        try:
            chk(server_says_encrypted(session, engine), "sesión por ssh sin cifrado en el servidor")
        finally:
            session.close()
    v += watch.leaks()
    finish(record, f"tls_auth_ssh_name_{engine}", v)


# ------------------------------------------------------------------ certificado de cliente


@ENGINE
def test_tls_auth_client_cert(engine, eval_env, record, watch):
    """Certificado de cliente: exigido (MySQL, MariaDB, PostgreSQL) u opcional pero validado."""
    v: list[str] = []
    chk = checker(v)
    user = CERT_USER.get(engine, USER)
    mode = "verify_ca"
    good = probe(
        make_conn(engine, eval_env, mode=mode, user=user, client="client"), eval_env, watch
    )
    chk(good_tls(good, mode), f"cert válido: {good}")
    bad = probe(
        make_conn(engine, eval_env, mode=mode, user=user, client="badclient"),
        eval_env,
        watch,
        fails=True,
    )
    chk(fails_closed(bad), f"cert de otra CA debía fallar: {bad}")
    watch.closed(chk, "cert de otra CA")
    none = probe(
        make_conn(engine, eval_env, mode=mode, user=user),
        eval_env,
        watch,
        fails=engine != "mongodb",
    )
    if engine == "mongodb":
        chk(good_tls(none, mode), f"MongoDB con cert opcional sin cert: {none}")
    else:
        chk(fails_closed(none), f"el servidor exige cert y conectó sin él: {none}")
    watch.closed(chk, "sin cert")
    for res in (bad, none):
        # el mensaje puede nombrar el campo (client_key_file), nunca la ruta configurada
        chk(str(tls_dir()) not in (res.error or ""), f"ruta de certificado en el error: {res}")
    v += watch.leaks()
    finish(record, f"tls_auth_client_cert_{engine}", v)


# ----------------------------------------------------------------------------- disabled


@ENGINE
def test_tls_auth_disabled_on_tls_only_server(engine, eval_env, record, watch):
    """`disabled` es «no exigir TLS», no «forzar claro»: contra un servidor que exige TLS,
    PyMySQL (PREFERRED) y libpq (`prefer`) conectan cifrados y `tls` lo declara como
    oportunista (nunca como un modo verificado); MongoDB falla y el mensaje nombra TLS.
    """
    v: list[str] = []
    chk = checker(v)
    conn = make_conn(engine, eval_env, mode="disabled")
    res = probe(conn, eval_env, watch, fails=engine == "mongodb")
    watch.closed(chk, "disabled")
    encrypted = 0
    msg = (res.error or "").lower()
    clear = int(not res.ok and ("tls" in msg or "ssl" in msg or "cifr" in msg))
    if engine == "mongodb":
        chk(not res.ok and res.tls is None, f"MongoDB sin TLS debía fallar: {res}")
        chk(bool(clear), f"el error no dice que falta TLS: {res.error}")
    else:
        chk(res.ok, f"el modo disabled debía conectar cifrado: {res}")
        chk(
            (res.tls or "").startswith("cifrado (oportunista"),
            f"declaración TLS con disabled: {res.tls}",
        )
    if res.ok:
        store, _ = make_store(conn)
        session = open_real(conn, eval_env, store=store)
        try:
            encrypted = int(server_says_encrypted(session, engine))
            info = session._driver.tls_info()
            chk(info == res.tls, f"tls_info de la sesión distinto: {info}")
        finally:
            session.close()
        chk(bool(encrypted), "conectó en claro a un servidor que exige TLS")
    v += watch.leaks()
    finish(
        record,
        f"tls_auth_disabled_{engine}",
        v,
        connected=int(res.ok),
        encrypted_by_server=encrypted,
        clear_message=clear,
    )


# ------------------------------------------------------------------- MongoDB auth_source


@MONGO
def test_tls_auth_source_mongodb(engine, eval_env, record, watch):
    """auth_source: el usuario vive en otra base; solo con esa base autentica."""
    pymongo = pytest.importorskip("pymongo")
    v: list[str] = []
    chk = checker(v)
    admin = pymongo.MongoClient(
        host="localhost",
        port=int(os.environ[PORT_ENV[engine]]),
        username=USER,
        password=PASSWORD,
        authSource="admin",
        tls=True,
        tlsCAFile=str(tls_dir() / "ca.pem"),
        serverSelectionTimeoutMS=10000,
    )
    dbname = f"tdb_as_{secrets.token_hex(4)}"
    user, pw = "as_user", "as_" + secrets.token_hex(8)
    admin[dbname].command("createUser", user, pwd=pw, roles=[{"role": "read", "db": dbname}])
    try:
        mk = lambda **kw: make_conn(  # noqa: E731
            engine, eval_env, mode="verify_full", database=dbname, **kw
        )
        store_for = lambda c: make_store(c, pw)[0]  # noqa: E731
        right = mk(user=user, auth_source=dbname)
        res = probe(right, eval_env, watch, password=pw)
        chk(good_tls(res, "verify_full"), f"auth_source correcto: {res}")
        session = open_real(right, eval_env, store=store_for(right))
        try:
            chk(server_says_encrypted(session, engine), "sesión con auth_source correcto")
        finally:
            session.close()
        for label, conn in (
            ("auth_source admin", mk(user=user, auth_source="admin")),
            ("sin auth_source (admin por defecto)", mk(user=user)),
            ("auth_source $external", mk(user=user, auth_source="$external")),
            ("root con auth_source de otra base", mk(user=USER, auth_source=dbname)),
        ):
            pw_used = PASSWORD if conn.user == USER else pw
            bad = probe(conn, eval_env, watch, password=pw_used, fails=True)
            chk(fails_closed(bad), f"{label} debía fallar: {bad}")
            watch.closed(chk, label)
        root = probe(mk(user=USER, auth_source="admin"), eval_env, watch)
        chk(good_tls(root, "verify_full"), f"root con auth_source admin explícito: {root}")
    finally:
        admin[dbname].command("dropUser", user)
        admin.drop_database(dbname)
        admin.close()
    v += watch.leaks(pw)
    finish(record, "tls_auth_source_mongodb", v)


# ------------------------------------------------------------------------ proxy SOCKS5


@ENGINE
def test_tls_auth_socks_credentials(engine, eval_env, record, watch):
    """SOCKS5 con usuario y contraseña: acierta, falla con credenciales malas o sin ellas."""
    v: list[str] = []
    chk = checker(v)
    mode = "verify_ca" if engine == "mongodb" else "verify_full"
    pw_ok = proxy_password()
    wrong = "px" + secrets.token_hex(10)

    def go(proxy: str, proxy_pw: str | None, expect_ok: bool = False) -> Any:
        conn = make_conn(engine, eval_env, via="proxy", mode=mode, proxy=proxy)
        res = probe(conn, eval_env, watch, proxy_pw=proxy_pw, fails=not expect_ok)
        watch.closed(chk, f"proxy {proxy}")
        return res

    ok = go("auth", pw_ok, True)
    chk(good_tls(ok, mode), f"credenciales correctas: {ok}")
    bad = go("auth", wrong)
    chk(fails_closed(bad), f"contraseña incorrecta debía fallar: {bad}")
    chk("proxy" in (bad.error or "").lower(), f"mensaje sin mencionar el proxy: {bad.error}")
    none = go("none", None)
    chk(fails_closed(none), f"proxy que exige auth y método sin auth: {none}")
    chk("autenticaci" in (none.error or ""), f"mensaje sin la causa: {none.error}")
    plain = go("auth_on_plain", pw_ok)
    chk(fails_closed(plain), f"credenciales contra un proxy sin auth: {plain}")
    noauth = go("noauth", None, True)
    chk(good_tls(noauth, mode), f"proxy sin auth y sin credenciales: {noauth}")
    v += watch.leaks(wrong)
    finish(record, f"tls_auth_socks_{engine}", v)


# ------------------------------------------------------------- test_connection sin efectos


@ENGINE
def test_tls_auth_test_connection_no_side_effects(engine, eval_env, record, watch):
    """La sonda da versión, latencia y tls; sin historial, llavero ni config; cierra todo."""
    v: list[str] = []
    chk = checker(v)
    home = Path(os.environ["HOME"])
    data = Path(os.environ["TDB_DATA_DIR"])
    config = Path(os.environ["TDB_CONFIG_DIR"])
    config.mkdir(parents=True, exist_ok=True)
    (config / "connections.toml").write_text("schema_version = 6\n", encoding="utf-8")
    watched = (home, data, config)
    before = tree_files(*watched)
    mode = "verify_ca" if engine == "mongodb" else "verify_full"
    cases = [
        ("ssh", make_conn(engine, eval_env, via="ssh", mode=mode), True),
        (
            "ssh_bad_ca",
            make_conn(engine, eval_env, via="ssh", mode="verify_ca", ca="ca2.pem"),
            False,
        ),
        ("direct", make_conn(engine, eval_env, mode="required"), True),
    ]
    for label, conn, should_work in cases:
        store, keyring = make_store(conn)
        res = probe(
            conn, eval_env, watch, password=None, store=store, fails=not should_work
        )  # contraseña del llavero
        chk(res.ok is should_work, f"{label}: ok={res.ok} {res.error}")
        if should_work:
            chk(bool(res.version), f"{label}: sin versión")
            chk(res.latency_ms is not None and res.latency_ms > 0, f"{label}: sin latencia")
            chk(bool(res.tls) and res.tls.startswith("TLS"), f"{label}: tls={res.tls}")
        chk(not keyring.sets and not keyring.deletes, f"{label}: tocó el llavero")
        watch.closed(chk, label)
        chk(tree_files(*watched) == before, f"{label}: cambió HOME, historial o config")
    v += watch.leaks()
    finish(record, f"tls_auth_probe_clean_{engine}", v)

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de TLS y auth_source en el driver: modos por motor, falla cerrado y errores sin secretos.
# ruff: noqa: S105, S106
import ssl

import pymongo
import pytest
from driver_fakes import make_conn
from tdb_driver import ConnectError, open_driver
from tls_support import (
    CA,
    CERT,
    ENGINES,
    KEY,
    MODES,
    PASSWORD,
    Capture,
    build,
    connect,
    install,
    violations,
)


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("tunneled", [False, True])
@pytest.mark.parametrize("cert", ["none", "same", "different"])
def test_cada_combinacion_aplica_exactamente_el_modo(monkeypatch, engine, mode, tunneled, cert):
    assert violations(monkeypatch, engine, mode, tunneled=tunneled, cert=cert) == []


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("mode", ["required", "verify_ca", "verify_full"])
def test_conexion_sin_cifrar_se_rechaza_y_se_cierra(monkeypatch, engine, mode):
    cap = Capture(encrypted=False)
    install(monkeypatch, cap)
    conn = build(engine, mode, tunneled=False)
    with pytest.raises(ConnectError, match="no quedó cifrada"):
        connect(conn, tunneled=False)


def test_mysql_required_no_cae_a_texto_plano(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    connect(build("mysql", "required", tunneled=False), tunneled=False)
    (c,) = cap.mysql
    assert c._ssl_required is True
    assert c.ctx.verify_mode == ssl.CERT_NONE


def test_mysql_verify_full_con_tunel_verifica_el_host_real(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    connect(build("mysql", "verify_full", tunneled=True, host="db.prod.example"), tunneled=True)
    (c,) = cap.mysql
    assert c.host == "127.0.0.1"
    c.ctx.wrap_socket(object(), server_hostname=c.host)
    assert cap.wrapped_hostnames == ["db.prod.example"]


def test_pg_con_tunel_conecta_al_extremo_y_verifica_el_host_real(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    connect(build("postgresql", "verify_full", tunneled=True, host="pg.example"), tunneled=True)
    (kw,) = cap.pg
    assert (kw["host"], kw["hostaddr"], kw["port"]) == ("pg.example", "127.0.0.1", 40123)
    assert kw["sslmode"] == "verify-full" and kw["sslrootcert"] == CA


def test_pg_sin_tls_no_cambia_el_host(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    connect(build("postgresql", "disabled", tunneled=True), tunneled=True)
    (kw,) = cap.pg
    assert kw["host"] == "127.0.0.1" and "hostaddr" not in kw


def test_pg_extremo_no_ip_falla_cerrado(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    conn = build("postgresql", "required", tunneled=True)
    with pytest.raises(ConnectError, match="IP literal"):
        open_driver(conn, PASSWORD, ("localhost", 5000))
    assert cap.pg == []


def test_mongo_verify_full_con_tunel_falla_cerrado_sin_conectar(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    with pytest.raises(ConnectError, match="verify_full no es posible con túnel"):
        connect(build("mongodb", "verify_full", tunneled=True), tunneled=True)
    assert cap.mongo == []


def test_mongo_cert_y_llave_distintos_fallan_cerrado(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    conn = build("mongodb", "verify_ca", tunneled=False, cert="different")
    with pytest.raises(ConnectError, match="mismo archivo PEM"):
        connect(conn, tunneled=False)
    assert cap.mongo == []


def test_mongo_verify_ca_con_tunel_acepta_nombre_distinto(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    connect(build("mongodb", "verify_ca", tunneled=True), tunneled=True)
    (kw,) = cap.mongo
    assert kw["tlsAllowInvalidHostnames"] is True and kw["tlsCAFile"] == CA
    assert "tlsAllowInvalidCertificates" not in kw


def test_mongo_auth_source_llega_al_cliente(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    connect(build("mongodb", "disabled", tunneled=False, auth_source="appdb"), tunneled=False)
    assert cap.mongo[0]["authSource"] == "appdb"


def test_mongo_sin_auth_source_usa_admin(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    connect(build("mongodb", "disabled", tunneled=False), tunneled=False)
    assert cap.mongo[0]["authSource"] == "admin"


def test_mongo_auth_source_sin_contrasena_falla_cerrado(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    conn = build("mongodb", "disabled", tunneled=False, auth_source="appdb")
    with pytest.raises(ConnectError, match="auth_source necesita contraseña"):
        connect(conn, tunneled=False, password=None)
    assert cap.mongo == []


@pytest.mark.parametrize("engine", ["mysql", "mariadb", "postgresql"])
def test_auth_source_con_otro_motor_falla_cerrado(monkeypatch, engine):
    cap = Capture()
    install(monkeypatch, cap)
    conn = make_conn(engine)
    object.__setattr__(conn, "auth_source", "admin")
    with pytest.raises(ConnectError, match="solo es válido con MongoDB"):
        open_driver(conn, PASSWORD)
    assert not (cap.mysql or cap.pg or cap.mongo)


def test_mongo_real_acepta_las_opciones_de_cada_modo(tmp_path):
    from tls_certs import write_ca

    ca = write_ca(tmp_path)
    for kw in (
        {"tls": True, "tlsAllowInvalidCertificates": True},
        {"tls": True, "tlsCAFile": ca, "tlsAllowInvalidHostnames": True},
        {"tls": True, "tlsCAFile": ca},
    ):
        client = pymongo.MongoClient(host="127.0.0.1", port=1, connect=False, **kw)
        assert client.options.pool_options._ssl_context is not None
        client.close()


def test_mysql_contexto_real_con_ca_valida(tmp_path):
    from tdb_contracts import TlsMode
    from tdb_driver.tls import TlsSpec, mysql_context
    from tls_certs import write_ca

    ca = write_ca(tmp_path)
    spec = TlsSpec(TlsMode.VERIFY_FULL, ca, None, None, "db.example", True)
    ctx = mysql_context(spec)
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2


# ---- errores legibles y sin secretos ----------------------------------------------------


def _cert_error(code: int, text: str) -> ssl.SSLCertVerificationError:
    err = ssl.SSLCertVerificationError(1, text)
    err.verify_code = code
    return err


@pytest.mark.parametrize(
    ("exc", "legible"),
    [
        (_cert_error(10, f"certificate has expired {KEY}"), "venció"),
        (_cert_error(18, f"self-signed {KEY}"), "CA desconocida"),
        (_cert_error(20, "unable to get local issuer certificate"), "CA desconocida"),
        (_cert_error(62, f"Hostname mismatch {PASSWORD}"), "no coincide"),
        (FileNotFoundError(2, "No such file", KEY), "archivo de certificado"),
        (ssl.SSLError(1, f"[SSL] bad decrypt {PASSWORD}"), "llave privada"),
        (OSError(f"boom {CERT} {PASSWORD}"), None),
    ],
)
@pytest.mark.parametrize("engine", ["mysql", "postgresql", "mongodb"])
def test_errores_tls_son_legibles_y_sin_secretos(exc, legible, engine):
    def boom(**kw):
        raise exc

    conn = build(engine, "verify_ca", tunneled=False, cert="same")
    with pytest.raises(ConnectError) as info:
        open_driver(conn, PASSWORD, connect_factory=boom)
    text = str(info.value)
    for secret in (PASSWORD, KEY, CERT, CA):
        assert secret not in text
    if legible:
        assert legible in text and "con TLS (verify_ca)" in text


def test_error_libpq_con_ruta_no_se_filtra():
    import psycopg

    def boom(**kw):
        raise psycopg.OperationalError(
            f'connection failed: could not read root certificate file "{CA}": No such file'
        )

    conn = build("postgresql", "verify_full", tunneled=False)
    with pytest.raises(ConnectError) as info:
        open_driver(conn, PASSWORD, connect_factory=boom)
    assert CA not in str(info.value) and "archivo de certificado" in str(info.value)


def test_error_no_tls_conserva_el_mensaje_normal():
    import pymysql

    def boom(**kw):
        raise pymysql.err.OperationalError(1045, "Access denied for user")

    conn = build("mysql", "required", tunneled=False)
    with pytest.raises(ConnectError) as info:
        open_driver(conn, PASSWORD, connect_factory=boom)
    assert info.value.code == 1045


def test_sin_tls_el_driver_no_agrega_claves_nuevas(monkeypatch):
    cap = Capture()
    install(monkeypatch, cap)
    d = connect(build("postgresql", "disabled", tunneled=False), tunneled=False)
    assert {"tls", "auth_source"}.isdisjoint(d._connect_kwargs(None))


@pytest.mark.parametrize("engine", ENGINES)
def test_disabled_informa_el_cifrado_real(monkeypatch, engine):
    for encrypted, want in ((True, "cifrado (oportunista"), (False, "sin cifrar")):
        cap = Capture(encrypted=encrypted)
        install(monkeypatch, cap)
        d = connect(build(engine, "disabled", tunneled=False), tunneled=False)
        assert d.tls_info().startswith(want)


@pytest.mark.parametrize(
    "text",
    [
        "[SSL: TLSV1_ALERT_UNKNOWN_CA] tlsv1 alert unknown ca (_ssl.c:2559)",
        "connection failed: SSL error: sslv3 alert bad certificate",
        "SSL error: tlsv13 alert certificate required",
    ],
)
def test_alerta_del_servidor_sobre_el_certificado_de_cliente(text):
    from tdb_contracts import TlsMode
    from tdb_driver.tls import TlsSpec, explain

    spec = TlsSpec(TlsMode.VERIFY_FULL, CA, CERT, KEY, "db.example", False)
    msg = explain(ssl.SSLError(text), spec)
    assert "certificado de cliente" in msg and "CA desconocida" not in msg
    assert "CA desconocida" in explain(ssl.SSLError("certificate verify failed"), spec)


def test_mongo_connection_closed_se_traduce():
    from tdb_contracts import TlsMode
    from tdb_driver.tls import TlsSpec, explain_mongo_closed

    exc = pymongo.errors.ServerSelectionTimeoutError(
        f"h:27017: connection closed (configured timeouts: {CERT}), Topology Description: <...>"
    )
    assert "exija TLS" in explain_mongo_closed(exc, None)
    spec = TlsSpec(TlsMode.VERIFY_CA, CA, CERT, CERT, "h", False)
    msg = explain_mongo_closed(exc, spec)
    assert "certificado de cliente" in msg and CERT not in msg
    assert (
        explain_mongo_closed(exc, TlsSpec(TlsMode.REQUIRED, None, None, None, "h", False)) is None
    )

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals de TLS: propiedad aleatoria de errores sin secretos y sabotajes del verificador.
# ruff: noqa: S311
import random
import ssl
import string

import psycopg
import pymysql
import pytest
from driver_fakes import make_conn
from pymongo import errors as mongo_errors
from tdb_driver import ConnectError, open_driver
from tls_support import ENGINES, MODES, violations

SEED = 20261125
ALPHABET = string.ascii_letters + string.digits


def _word(rng: random.Random, n: int = 12) -> str:
    return "".join(rng.choice(ALPHABET) for _ in range(n))


def _failures(rng: random.Random, pw: str, ca: str, cert: str, key: str):
    def verr(code: int) -> ssl.SSLCertVerificationError:
        err = ssl.SSLCertVerificationError(1, f"fallo {key} {pw}")
        err.verify_code = code
        return err

    wrapped = pymysql.err.OperationalError(2003, f"Can't connect ({key} {pw} {ca})")
    wrapped.original_exception = verr(rng.choice([10, 18, 20, 62]))
    return [
        verr(rng.choice([9, 10, 18, 19, 20, 21, 62, 64, 99])),
        wrapped,
        FileNotFoundError(2, f"No such file {key}", key),
        PermissionError(13, f"denied {cert} {pw}", cert),
        ssl.SSLError(1, f"[SSL] bad decrypt {pw} {key}"),
        psycopg.OperationalError(f'could not open certificate file "{cert}": {pw}'),
        mongo_errors.ServerSelectionTimeoutError(f"[SSL: CERTIFICATE_VERIFY_FAILED] {ca} {pw}"),
        OSError(f"{key} {cert} {ca} {pw}"),
        RuntimeError(f"{pw}"),
    ]


def test_propiedad_los_errores_nunca_traen_contrasenas_ni_rutas():
    rng = random.Random(SEED)
    checked = 0
    for _ in range(40):
        pw, d = _word(rng), "/" + _word(rng, 6)
        ca, cert, key0 = f"{d}/ca-{_word(rng, 5)}.pem", f"{d}/c-{_word(rng, 5)}.pem", f"{d}/k.pem"
        for engine in ("mysql", "postgresql", "mongodb"):
            key = cert if engine == "mongodb" else key0
            conn = make_conn(
                engine,
                port=27017 if engine == "mongodb" else 3306,
                tls={
                    "mode": "verify_ca",
                    "ca_file": ca,
                    "client_cert_file": cert,
                    "client_key_file": key,
                },
            )
            for exc in _failures(rng, pw, ca, cert, key):

                def boom(exc=exc, **kw):
                    raise exc

                try:
                    open_driver(conn, pw, connect_factory=boom)
                except ConnectError as err:
                    text = str(err)
                except RuntimeError:
                    continue
                else:
                    raise AssertionError("debió fallar")
                for secret in (pw, ca, cert, key):
                    assert secret not in text
                checked += 1
    assert checked > 900


def _host(rng: random.Random) -> str:
    kind = rng.choice(("name", "v4", "v6"))
    if kind == "v4":
        return ".".join(str(rng.randint(1, 254)) for _ in range(4))
    if kind == "v6":
        return "2001:db8::" + f"{rng.randint(1, 0xFFFF):x}"
    return f"{_word(rng, 6).lower()}.{_word(rng, 5).lower()}.example"


def _check_all(monkeypatch) -> list[str]:
    rng = random.Random(SEED)
    found: list[str] = []
    for engine in ENGINES:
        for mode in MODES:
            for tunneled in (False, True):
                for cert in ("none", "same"):
                    for host in ("db.interno.example", _host(rng), _host(rng)):
                        found += violations(
                            monkeypatch, engine, mode, tunneled=tunneled, cert=cert, host=host
                        )
    return found


def test_eval_base_sin_violaciones(monkeypatch):
    assert _check_all(monkeypatch) == []


def _ignore_mysql_mode(spec):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


SABOTAGES = {
    "mysql ignora el modo": ("tdb_driver.mysql_driver.mysql_context", _ignore_mysql_mode),
    "pg sin sslmode": ("tdb_driver.pg_driver.pg_params", lambda spec, host: {}),
    "pg sin hostaddr": (
        "tdb_driver.pg_driver.pg_params",
        lambda spec, host: {"sslmode": "require"},
    ),
    "mongo sin tls": ("tdb_driver.mongo_driver.mongo_options", lambda spec: {}),
    "mongo siempre permisivo": (
        "tdb_driver.mongo_driver.mongo_options",
        lambda spec: {"tls": True, "tlsAllowInvalidCertificates": True},
    ),
    "spec ignorado": ("tdb_driver.base.spec_for", lambda conn, tunneled: None),
    "sin comprobar cifrado": ("tdb_driver.base.Driver._confirm_tls", lambda self, raw: None),
}


@pytest.mark.parametrize("name", sorted(SABOTAGES))
def test_sabotaje_rompe_el_eval(monkeypatch, name):
    target, fake = SABOTAGES[name]
    monkeypatch.setattr(target, fake)
    assert _check_all(monkeypatch) != []

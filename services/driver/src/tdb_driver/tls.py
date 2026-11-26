# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# TLS del driver: especificación normalizada, traducción por motor y mensajes de error sin secretos.
from __future__ import annotations

import ipaddress
import ssl
from dataclasses import dataclass
from typing import Any

from tdb_contracts import Connection, TlsMode

from tdb_driver.errors import ConnectError

# Códigos X509_V_ERR_* de OpenSSL que distinguimos para dar un mensaje legible.
_EXPIRED = 10
_NOT_YET_VALID = 9
_UNTRUSTED = frozenset({2, 18, 19, 20, 21})
_NAME_MISMATCH = frozenset({62, 63, 64})

_LABELS = {
    "ca_file": "<ca_file>",
    "client_cert_file": "<client_cert_file>",
    "client_key_file": "<client_key_file>",
}


@dataclass(frozen=True)
class TlsSpec:
    """TLS pedido por el contrato, ya normalizado. `real_host` es el nombre a verificar."""

    mode: TlsMode
    ca_file: str | None
    client_cert_file: str | None
    client_key_file: str | None
    real_host: str
    tunneled: bool

    @property
    def verifies_chain(self) -> bool:
        return self.mode in (TlsMode.VERIFY_CA, TlsMode.VERIFY_FULL)

    @property
    def paths(self) -> dict[str, str]:
        found = {
            "ca_file": self.ca_file,
            "client_cert_file": self.client_cert_file,
            "client_key_file": self.client_key_file,
        }
        return {k: v for k, v in found.items() if v}


def spec_for(conn: Connection, *, tunneled: bool) -> TlsSpec | None:
    tls = conn.tls
    if tls.mode is TlsMode.DISABLED:
        return None
    return TlsSpec(
        tls.mode, tls.ca_file, tls.client_cert_file, tls.client_key_file, conn.host, tunneled
    )


def scrub_paths(text: str, spec: TlsSpec | None) -> str:
    """Sustituye las rutas de certificados y llaves por una etiqueta."""
    if spec is None:
        return text
    for key, path in sorted(spec.paths.items(), key=lambda kv: -len(kv[1])):
        text = text.replace(path, _LABELS[key])
    return text


# ---- MySQL / MariaDB ---------------------------------------------------------------------


class _PinnedContext(ssl.SSLContext):
    """Contexto que verifica contra el host real aunque PyMySQL conecte al extremo del túnel."""

    pinned_host: str | None = None

    def wrap_socket(self, sock: Any, *args: Any, server_hostname: str | None = None, **kw: Any):  # type: ignore[override]
        return super().wrap_socket(
            sock, *args, server_hostname=self.pinned_host or server_hostname, **kw
        )


def mysql_context(spec: TlsSpec) -> ssl.SSLContext:
    ctx = _PinnedContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if spec.mode is TlsMode.REQUIRED:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    elif spec.mode in (TlsMode.VERIFY_CA, TlsMode.VERIFY_FULL):
        # Igual que PyMySQL: los certificados autogenerados de MySQL no pasan el modo estricto.
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.check_hostname = spec.mode is TlsMode.VERIFY_FULL
        ctx.load_verify_locations(cafile=spec.ca_file)
    else:
        raise ConnectError(f"modo TLS no soportado: {spec.mode}")
    if spec.client_cert_file:
        ctx.load_cert_chain(spec.client_cert_file, keyfile=spec.client_key_file)
    if spec.tunneled:
        ctx.pinned_host = spec.real_host
    return ctx


# ---- PostgreSQL ----------------------------------------------------------------------------

_PG_SSLMODE = {
    TlsMode.REQUIRED: "require",
    TlsMode.VERIFY_CA: "verify-ca",
    TlsMode.VERIFY_FULL: "verify-full",
}


def pg_params(spec: TlsSpec, endpoint_host: str) -> dict[str, Any]:
    """Parámetros de libpq. Con túnel: `host` real (nombre a verificar) y `hostaddr` el extremo."""
    mode = _PG_SSLMODE.get(spec.mode)
    if mode is None:
        raise ConnectError(f"modo TLS no soportado: {spec.mode}")
    out: dict[str, Any] = {"sslmode": mode}
    if spec.ca_file:
        out["sslrootcert"] = spec.ca_file
    if spec.client_cert_file:
        out["sslcert"] = spec.client_cert_file
        out["sslkey"] = spec.client_key_file
    if spec.tunneled:
        try:
            ipaddress.ip_address(endpoint_host)
        except ValueError:
            raise ConnectError(
                "TLS con túnel necesita que el extremo local sea una IP literal"
            ) from None
        out["host"] = spec.real_host
        out["hostaddr"] = endpoint_host
    return out


# ---- MongoDB -------------------------------------------------------------------------------


def mongo_options(spec: TlsSpec) -> dict[str, Any]:
    """Opciones de pymongo. verify_full con túnel y certificado cliente en dos archivos fallan."""
    out: dict[str, Any] = {"tls": True}
    if spec.mode is TlsMode.REQUIRED:
        out["tlsAllowInvalidCertificates"] = True
    elif spec.mode is TlsMode.VERIFY_CA:
        out["tlsCAFile"] = spec.ca_file
        out["tlsAllowInvalidHostnames"] = True
    elif spec.mode is TlsMode.VERIFY_FULL:
        if spec.tunneled:
            raise ConnectError(
                "verify_full no es posible con túnel en MongoDB: pymongo verifica el nombre "
                "contra el extremo local (127.0.0.1) y no permite fijar otro; usa verify_ca"
            )
        out["tlsCAFile"] = spec.ca_file
    else:
        raise ConnectError(f"modo TLS no soportado: {spec.mode}")
    if spec.client_cert_file:
        if spec.client_cert_file != spec.client_key_file:
            raise ConnectError(
                "MongoDB necesita certificado y llave del cliente en un mismo archivo PEM: "
                "pon la misma ruta en client_cert_file y client_key_file"
            )
        out["tlsCertificateKeyFile"] = spec.client_cert_file
    return out


# ---- Mensajes ------------------------------------------------------------------------------

_CLIENT_CERT_REJECTED = (
    "el servidor rechazó el certificado de cliente (otra CA, vencido o ausente): "
    "revisa client_cert_file y client_key_file"
)

_TEXT_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        (
            "alert unknown ca",
            "alert bad certificate",
            "alert certificate unknown",
            "alert certificate required",
            "alert certificate revoked",
            "alert certificate expired",
            "alert unsupported certificate",
            "alert_unknown_ca",
            "alert_bad_certificate",
            "alert_certificate_unknown",
            "alert_certificate_required",
            "alert_certificate_revoked",
            "alert_certificate_expired",
        ),
        _CLIENT_CERT_REJECTED,
    ),
    (("certificate has expired", "certificate is expired"), "el certificado del servidor venció"),
    (("not yet valid",), "el certificado del servidor aún no es válido"),
    (
        (
            "does not match host name",
            "hostname mismatch",
            "ip address mismatch",
        ),
        "el nombre del servidor no coincide con el certificado",
    ),
    (
        (
            "self-signed",
            "self signed",
            "unable to get local issuer",
            "unable to get issuer",
            "unknown ca",
            "certificate verify failed",
            "certificate_verify_failed",
            "unable to verify the first certificate",
        ),
        "CA desconocida: el certificado del servidor no lo firma la CA configurada",
    ),
    (
        ("does not support ssl", "doesn't support it", "ssl is required", "tls is required"),
        "el servidor no ofrece TLS",
    ),
    (
        (
            "could not read root certificate",
            "could not open certificate file",
            "could not load private key",
            "has group or world access",
        ),
        "no se pudo leer un archivo de certificado o llave (revisa las rutas de TLS)",
    ),
    (
        ("bad decrypt", "key values mismatch", "pem lib", "bad password", "private key"),
        "la llave privada del cliente no se pudo leer (¿cifrada o no coincide con el certificado?)",
    ),
)


def _chain(exc: BaseException) -> list[BaseException]:
    seen: list[BaseException] = []
    cur: BaseException | None = exc
    while cur is not None and cur not in seen and len(seen) < 8:
        seen.append(cur)
        nxt = getattr(cur, "original_exception", None)
        cur = nxt if isinstance(nxt, BaseException) else (cur.__cause__ or cur.__context__)
    return seen


def explain(exc: BaseException, spec: TlsSpec | None) -> str | None:
    """Motivo legible de un fallo TLS, o None si no parece de TLS. Nunca cita el texto original."""
    if spec is None:
        return None
    chain = _chain(exc)
    for err in chain:
        if isinstance(err, ssl.SSLCertVerificationError):
            code = getattr(err, "verify_code", None)
            if code == _EXPIRED:
                return "el certificado del servidor venció"
            if code == _NOT_YET_VALID:
                return "el certificado del servidor aún no es válido"
            if code in _NAME_MISMATCH:
                return f"el nombre del servidor no coincide con el certificado ({spec.real_host})"
            if code in _UNTRUSTED:
                return "CA desconocida: el certificado del servidor no lo firma la CA configurada"
    text = " ".join(str(e) for e in chain).lower()
    for needles, message in _TEXT_RULES:
        if any(n in text for n in needles):
            return message
    if any(isinstance(e, ssl.SSLError) for e in chain):
        return "falló el handshake TLS"
    if any(isinstance(e, (FileNotFoundError, PermissionError, IsADirectoryError)) for e in chain):
        return "no se pudo leer un archivo de certificado o llave (revisa las rutas de TLS)"
    return None


def explain_mongo_closed(exc: BaseException, spec: TlsSpec | None) -> str | None:
    """pymongo reporta «connection closed» cuando el servidor corta el handshake TLS."""
    text = " ".join(str(e) for e in _chain(exc)).lower()
    if "connection closed" not in text:
        return None
    if spec is None:
        return (
            "el servidor cerró la conexión: lo más probable es que exija TLS; "
            "usa required, verify_ca o verify_full"
        )
    if spec.client_cert_file:
        return _CLIENT_CERT_REJECTED
    return None

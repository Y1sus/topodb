# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Apertura de recursos: resuelve secretos, abre el túnel y el driver; limpia todo si algo falla.
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from tdb_contracts import Connection, SecretRef, TlsMode, TunnelKind
from tdb_driver import ConnectError
from tdb_secrets import Secret, SecretStore, SecretsUnavailable, redact

from tdb_session.api import (
    ConnectCancelled,
    ConnectFailed,
    PasswordAnswer,
    PasswordCancelled,
    PasswordPrompt,
    SecretNotSaved,
    SecretSaved,
)

log = logging.getLogger("tdb_session")


AUTH_CODES = frozenset({1045, 1698})
AUTH_SQLSTATES = frozenset({"28000", "28P01"})


class AuthRejected(ConnectFailed):
    """El servidor rechazó las credenciales (uso interno: dispara la contraseña que rota)."""


def plain(exc: ConnectFailed) -> ConnectFailed:
    return ConnectFailed(str(exc)) if type(exc) is AuthRejected else exc


def is_auth_failure(exc: BaseException) -> bool:
    if not isinstance(exc, ConnectError):
        return False
    return exc.code in AUTH_CODES or exc.sqlstate in AUTH_SQLSTATES


@dataclass(frozen=True)
class Resolved:
    secret: Secret | None
    remember: bool = False
    stored: bool = False


@dataclass
class Resources:
    driver: Any
    tunnel: Any | None


def scrub(text: object, secrets: tuple[Secret | None, ...]) -> str:
    return redact(str(text), [s.reveal() for s in secrets if s is not None])


def describe(exc: BaseException, secrets: tuple[Secret | None, ...]) -> str:
    detail = scrub(exc, secrets).strip()
    name = type(exc).__name__
    return f"{name}: {detail}" if detail else name


def _lookup(store: SecretStore | None, ref: SecretRef) -> Secret | None:
    if store is None:
        return None
    try:
        return store.get(ref)
    except Exception:  # noqa: BLE001
        return None


def resolve_password(
    connection: Connection, store: SecretStore | None, prompt: PasswordPrompt | None
) -> Resolved:
    found = None
    if connection.secret_ref is not None:
        found = _lookup(store, connection.secret_ref)
    if found is not None:
        return Resolved(found, stored=True)
    if prompt is None:
        if connection.secret_ref is not None:
            raise ConnectFailed(
                f"falta la contraseña de '{connection.id}': no hay secreto guardado ni prompt"
            )
        return Resolved(None)
    failure: str | None = None
    cancelled: PasswordCancelled | None = None
    value: object = None
    try:
        value = prompt()
    except PasswordCancelled as exc:
        cancelled = exc
    except Exception as exc:  # noqa: BLE001
        failure = type(exc).__name__
    if cancelled is not None:
        raise ConnectCancelled(
            f"conexión '{connection.id}' cancelada por el usuario"
        ) from cancelled
    if failure is not None:
        raise ConnectFailed(f"no se obtuvo la contraseña de '{connection.id}' ({failure})")
    remember = False
    if isinstance(value, PasswordAnswer):
        remember = value.remember is True
        value = value.value
    if not isinstance(value, str):
        raise ConnectFailed(f"el prompt de contraseña de '{connection.id}' no devolvió texto")
    return Resolved(Secret(value) if value else None, remember)


def persist_password(
    connection: Connection, store: SecretStore | None, password: Secret | None
) -> SecretSaved | SecretNotSaved:
    ref = connection.secret_ref
    if ref is None:
        return SecretNotSaved("la conexión no tiene referencia de secreto (secret_ref)")
    if password is None:
        return SecretNotSaved("no hay contraseña que guardar")
    if store is None:
        return SecretNotSaved("el llavero no está disponible")
    failure: str | None = None
    try:
        store.set(ref, password.reveal())
    except SecretsUnavailable:
        failure = "el llavero no está disponible"
    except Exception as exc:  # noqa: BLE001
        failure = f"falló el llavero al guardar ({type(exc).__name__})"
    if failure is not None:
        return SecretNotSaved(failure)
    return SecretSaved(ref.ref)


def resolve_passphrase(connection: Connection, store: SecretStore | None) -> Secret | None:
    """Secreto del túnel: contraseña del proxy SOCKS5 (obligatoria) o passphrase ssh (opcional)."""
    kind = connection.tunnel.kind
    if kind is TunnelKind.PROXY:
        proxy = connection.tunnel.proxy
        if proxy is None or proxy.secret_ref is None:
            return None
        found = _lookup(store, proxy.secret_ref)
        if found is None:
            raise ConnectFailed(
                f"falta la contraseña del proxy SOCKS5 de '{connection.id}' "
                f"({proxy.secret_ref.ref}) en el llavero"
            )
        return found
    if kind is not TunnelKind.SSH:
        return None
    return _lookup(store, SecretRef(f"tdb/{connection.id}-ssh"))


def check_enforced(connection: Connection, passphrase: Secret | None) -> None:
    """Falla cerrado antes de conectar: credenciales de proxy que nadie va a aplicar."""
    proxy = connection.tunnel.proxy if connection.tunnel.kind is TunnelKind.PROXY else None
    if proxy is not None and proxy.user is not None and passphrase is None:
        raise ConnectFailed(f"falta la contraseña del proxy SOCKS5 de '{connection.id}'")


def check_tls_applied(connection: Connection, driver: Any) -> None:
    """Falla cerrado: con TLS pedido, el driver debe confirmar el cifrado negociado."""
    if connection.tls.mode is TlsMode.DISABLED:
        return
    info = getattr(driver, "tls_info", None)
    if not callable(info) or info() is None:
        raise ConnectFailed(
            f"TLS ({connection.tls.mode.value}) pedido en '{connection.id}' pero el driver "
            "no confirmó la conexión cifrada"
        )


def establish(
    connection: Connection,
    read_only: bool,
    password: Secret | None,
    passphrase: Secret | None,
    *,
    tunnel_factory: Callable[..., Any],
    driver_factory: Callable[..., Any],
    connect_timeout: float,
    on_tunnel_event: Callable[[Any], None],
    database: str | None = None,
) -> Resources:
    secrets = (password, passphrase)
    check_enforced(connection, passphrase)
    tunnel: Any | None = None
    endpoint: tuple[str, int] | None = None
    driver: Any | None = None
    failure: str | None = None
    auth = False
    try:
        if connection.tunnel.kind is not TunnelKind.NONE:
            failure = "no se pudo abrir el túnel"
            tunnel = tunnel_factory(
                connection,
                passphrase.reveal() if passphrase is not None else None,
                on_event=on_tunnel_event,
            )
            endpoint = tunnel.open()
        failure = "no se pudo conectar al servidor"
        extra = {} if database is None else {"database": database}
        driver = driver_factory(
            connection,
            password.reveal() if password is not None else None,
            endpoint,
            read_only=read_only,
            connect_timeout=connect_timeout,
            autocommit=True,
            **extra,
        )
        failure = "TLS no confirmado"
        check_tls_applied(connection, driver)
        failure = None
    except Exception as exc:  # noqa: BLE001
        auth = failure == "no se pudo conectar al servidor" and is_auth_failure(exc)
        failure = f"{failure} ({describe(exc, secrets)})"
    if failure is not None:
        close_quietly(driver, tunnel)
        raise (AuthRejected if auth else ConnectFailed)(f"{failure} en '{connection.id}'")
    return Resources(driver=driver, tunnel=tunnel)


def close_quietly(driver: Any | None, tunnel: Any | None) -> None:
    for resource in (driver, tunnel):
        if resource is None:
            continue
        try:
            resource.close()
        except Exception:  # noqa: BLE001
            log.debug("fallo al cerrar %s", type(resource).__name__)


def as_ref(target: Connection | SecretRef | str) -> SecretRef | None:
    """Referencia de una conexión (su `secret_ref`), de un `SecretRef` o de un `str` válido."""
    if isinstance(target, Connection):
        return target.secret_ref
    if isinstance(target, SecretRef):
        return SecretRef.parse(target.ref, "secret_ref")
    return SecretRef.parse(target, "secret_ref")


def forget_password(
    connection: Connection | SecretRef | str,
    *,
    store_factory: Callable[[], Any] = SecretStore,
) -> bool:
    """Borra la contraseña guardada (de la conexión, o de una referencia como `tdb/<id>-proxy`);
    True si había una, False si no, sin referencia, referencia inválida o sin llavero."""
    try:
        ref = as_ref(connection)
        if ref is None:
            return False
        store = store_factory()
        if store.get(ref) is None:
            return False
        store.delete(ref)
    except Exception:  # noqa: BLE001
        return False
    return True

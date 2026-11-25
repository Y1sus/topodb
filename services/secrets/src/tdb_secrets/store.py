# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# SecretStore sobre keyring y resolve() con fallback a prompt por conexión.
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import keyring
from keyring.backend import KeyringBackend
from keyring.backends import fail, null
from keyring.errors import PasswordDeleteError
from tdb_contracts import SecretRef

from .errors import SecretNotFound, SecretsError, SecretsUnavailable
from .secret import Secret

SERVICE = "tdb"
_log = logging.getLogger(__name__)


class SecretStore:
    def __init__(self, backend: KeyringBackend | None = None) -> None:
        self._backend = backend

    def _resolve_backend(self) -> KeyringBackend:
        backend = self._backend if self._backend is not None else keyring.get_keyring()
        if isinstance(backend, (fail.Keyring, null.Keyring)):
            raise SecretsUnavailable("no hay keyring utilizable en este sistema")
        return backend

    def _call(self, op: str, ref: SecretRef, fn: Callable[[KeyringBackend], Any]) -> Any:
        backend = self._resolve_backend()
        _log.debug("secrets.%s ref=%s", op, ref.ref)
        failed: str | None = None
        try:
            return fn(backend)
        except Exception as exc:  # noqa: BLE001 - el backend puede incluir el valor en el mensaje
            failed = type(exc).__name__
        # Se lanza fuera del except para no encadenar __context__ con el original.
        raise SecretsUnavailable(f"falló el keyring en {op} ({failed})")

    def get(self, ref: SecretRef) -> Secret | None:
        value = self._call("get", ref, lambda b: b.get_password(SERVICE, ref.ref))
        return None if value is None else Secret(value)

    def set(self, ref: SecretRef, value: str) -> None:
        if not isinstance(value, str):
            raise TypeError("el secreto debe ser str")
        if not value:
            raise ValueError("el secreto no puede estar vacío")
        self._call("set", ref, lambda b: b.set_password(SERVICE, ref.ref, value))

    def delete(self, ref: SecretRef) -> None:
        def _delete(backend: KeyringBackend) -> None:
            try:
                backend.delete_password(SERVICE, ref.ref)
            except PasswordDeleteError:
                if backend.get_password(SERVICE, ref.ref) is not None:
                    raise

        self._call("delete", ref, _delete)


def resolve(store: SecretStore, ref: SecretRef, prompt: Callable[[], str] | None = None) -> Secret:
    """Valor del store; si no está disponible o no existe, usa `prompt` sin guardar."""
    try:
        secret = store.get(ref)
        if secret is not None:
            return secret
        reason: SecretsError = SecretNotFound(f"sin valor para {ref.ref}")
    except SecretsUnavailable as exc:
        reason = exc
    if prompt is None:
        raise reason
    value = prompt()
    if not isinstance(value, str) or not value:
        raise SecretsError("el prompt no devolvió un valor")
    _log.debug("secrets.resolve ref=%s fuente=prompt", ref.ref)
    return Secret(value)

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Guardar y consultar contraseñas en el llavero del sistema (gestor de conexiones de la tui).
from __future__ import annotations

from typing import Any

from tdb_contracts import SecretRef
from tdb_secrets import Secret, SecretStore

from tdb_session._open import as_ref, scrub
from tdb_session.api import SecretStoreError


def store_password(ref: str | SecretRef, value: str, *, secret_store: Any | None = None) -> None:
    """Guarda `value` bajo `ref` en el llavero; lanza `SecretStoreError` sin incluir el valor."""
    secret = Secret(value) if isinstance(value, str) else None
    problem: str | None = None
    try:
        target = as_ref(ref)
    except Exception:  # noqa: BLE001
        target = None
    if target is None:
        problem = "referencia de secreto inválida (formato tdb/<id>)"
    elif secret is None:
        problem = "la contraseña debe ser texto"
    elif not value:
        problem = "la contraseña no puede estar vacía"
    elif "\x00" in value:
        problem = "la contraseña no puede contener NUL"
    else:
        try:
            (secret_store if secret_store is not None else SecretStore()).set(target, value)
        except Exception as exc:  # noqa: BLE001
            problem = (
                f"no se pudo guardar en el llavero ({type(exc).__name__}: {scrub(exc, (secret,))})"
            )
    if problem is not None:
        raise SecretStoreError(problem)


def has_password(ref: str | SecretRef, *, secret_store: Any | None = None) -> bool:
    """True si hay contraseña bajo `ref`; False si no, referencia inválida o sin llavero."""
    try:
        target = as_ref(ref)
        if target is None:
            return False
        store = secret_store if secret_store is not None else SecretStore()
        return store.get(target) is not None
    except Exception:  # noqa: BLE001
        return False

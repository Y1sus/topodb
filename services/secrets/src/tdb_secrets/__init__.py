# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Servicio secrets: almacén en keyring, fallback a prompt y redacción de secretos.
from .errors import SecretNotFound, SecretsError, SecretsUnavailable
from .redact import find_secrets_in_text, redact
from .secret import Secret
from .store import SERVICE, SecretStore, resolve

__all__ = [
    "SERVICE",
    "Secret",
    "SecretNotFound",
    "SecretStore",
    "SecretsError",
    "SecretsUnavailable",
    "find_secrets_in_text",
    "redact",
    "resolve",
]

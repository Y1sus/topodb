# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Excepciones del servicio secrets; nunca incluyen el valor del secreto.


class SecretsError(Exception):
    """Error base del servicio."""


class SecretsUnavailable(SecretsError):
    """No hay keyring utilizable o el backend falló."""


class SecretNotFound(SecretsError):
    """No existe valor para la referencia y no hay fallback."""

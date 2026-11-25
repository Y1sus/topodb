# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Backends de keyring en memoria para las pruebas de secrets.
from __future__ import annotations

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.data.get((service, username))

    def set_password(self, service, username, password):
        self.data[(service, username)] = password

    def delete_password(self, service, username):
        try:
            del self.data[(service, username)]
        except KeyError:
            raise PasswordDeleteError("no existe") from None


class LeakyKeyring(MemoryKeyring):
    """Backend cuyo error incluye el valor, para verificar que no se propaga."""

    def set_password(self, service, username, password):
        raise RuntimeError(f"fallo escribiendo {password}")

    def get_password(self, service, username):
        raise RuntimeError(f"fallo leyendo {self.data.get((service, username))}")

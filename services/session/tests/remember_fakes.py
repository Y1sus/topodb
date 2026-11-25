# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Almacén falso con escritura para probar «Recordar la contraseña» sin tocar el llavero real.
# ruff: noqa: S105, S106
from __future__ import annotations

from typing import Any

from session_fakes import FakeStore
from tdb_contracts import SecretRef
from tdb_secrets import SecretsUnavailable


class WritableStore(FakeStore):
    def __init__(
        self,
        values: dict[str, str] | None = None,
        unavailable: bool = False,
        set_error: Exception | None = None,
    ) -> None:
        super().__init__(values, unavailable)
        self.set_error = set_error
        self.sets: list[tuple[str, str]] = []
        self.log: list[str] = []

    def get(self, ref: SecretRef) -> Any:
        self.log.append("get")
        return super().get(ref)

    def set(self, ref: SecretRef, value: str) -> None:
        self.log.append("set")
        if self.unavailable:
            raise SecretsUnavailable("no hay keyring utilizable en este sistema")
        if self.set_error is not None:
            raise self.set_error
        self.sets.append((ref.ref, value))
        self.values[ref.ref] = value

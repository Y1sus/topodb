# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Envoltorio de un secreto que no se filtra por repr, str, format ni pickle.
from __future__ import annotations

import hmac
from typing import NoReturn

MASK = "Secret(***)"


class Secret:
    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        object.__setattr__(self, "_value", value)

    def reveal(self) -> str:
        return self._value

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("Secret es inmutable")

    def __repr__(self) -> str:
        return MASK

    def __str__(self) -> str:
        return MASK

    def __format__(self, format_spec: str) -> str:
        return MASK

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Secret):
            return NotImplemented
        return hmac.compare_digest(self._value.encode(), other._value.encode())

    __hash__ = None  # type: ignore[assignment]

    def __reduce__(self) -> NoReturn:
        raise TypeError("Secret no es serializable")

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        raise TypeError("Secret no es serializable")

    def __copy__(self) -> NoReturn:
        raise TypeError("Secret no es copiable")

    def __deepcopy__(self, memo: object) -> NoReturn:
        raise TypeError("Secret no es copiable")

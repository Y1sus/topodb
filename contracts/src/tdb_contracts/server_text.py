# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Texto de un valor compuesto tal como lo escribe el servidor, con su forma anidada bajo demanda.
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Self


class ServerText(str):
    """Se comporta como `str` (el texto exacto del servidor); `nested()` da la estructura.

    `parse` recibe ese texto y puede compartirse entre todas las celdas de una columna.
    Cualquier conversión (`str(v)`, cortes, concatenaciones) devuelve un `str` normal.
    """

    __slots__ = ("_parse",)
    _parse: Callable[[str], Any] | None

    def __new__(cls, text: str, parse: Callable[[str], Any] | None = None) -> Self:
        self = super().__new__(cls, text)
        self._parse = parse
        return self

    def nested(self) -> Any:
        """Valor estructurado (dict, list, str, números, bool, None); el texto si no se puede."""
        text = str.__str__(self)
        if self._parse is None:
            return text
        try:
            return self._parse(text)
        except Exception:  # noqa: BLE001
            return text

    def __reduce__(self) -> tuple[type[Self], tuple[str]]:
        return type(self), (str.__str__(self),)  # el lector no viaja al serializar

    def __copy__(self) -> Self:
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> Self:
        return self


class JsonText(ServerText):
    """Valor `json` o `jsonb`: el texto ya es JSON válido."""

    __slots__ = ()


class ArrayText(ServerText):
    """Arreglo con la sintaxis del motor (`{a,NULL}`)."""

    __slots__ = ()

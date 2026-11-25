# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Catálogo en memoria (dict) para pruebas, evals y como caché simple de la tui.
from __future__ import annotations

from collections.abc import Mapping, Sequence


class MemoryCatalog:
    """`data` = {base: {tabla: [columnas]}}; `default` es la base de `database=None`."""

    def __init__(self, data: Mapping[str, Mapping[str, Sequence[str]]], default: str | None = None):
        self._data = data
        self._default = default if default is not None else next(iter(data), None)

    def databases(self) -> list[str]:
        return list(self._data)

    def tables(self, database: str | None = None) -> list[str]:
        return list(self._data.get(database or self._default or "", {}))

    def columns(self, table: str, database: str | None = None) -> list[str]:
        return list(self._data.get(database or self._default or "", {}).get(table, ()))

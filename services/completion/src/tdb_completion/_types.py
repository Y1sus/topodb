# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Tipos públicos del autocompletado: Catalog, CompletionKind y Completion.
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class Catalog(Protocol):
    """Metadatos en caché que consume el motor. Nunca se hace E/S desde aquí."""

    def databases(self) -> Sequence[str]: ...

    def tables(self, database: str | None = None) -> Sequence[str]: ...

    def columns(self, table: str, database: str | None = None) -> Sequence[str]: ...


class CompletionKind(StrEnum):
    KEYWORD = "keyword"
    DATABASE = "database"
    TABLE = "table"
    COLUMN = "column"
    FUNCTION = "function"


@dataclass(frozen=True, slots=True)
class Completion:
    label: str
    insert: str
    kind: CompletionKind
    detail: str = ""
    replace_start: int = 0

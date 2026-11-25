# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Resultados de la importación y del apply: dataclasses inmutables sin secretos.
from __future__ import annotations

from dataclasses import dataclass

from tdb_contracts import Connection, Environment


@dataclass(frozen=True, slots=True)
class ImportedItem:
    id: str
    name: str
    engine: str
    group: str
    has_tunnel: bool


@dataclass(frozen=True, slots=True)
class SkippedItem:
    name: str
    reason: str


@dataclass(frozen=True, slots=True)
class ImportReport:
    imported: tuple[ImportedItem, ...] = ()
    skipped: tuple[SkippedItem, ...] = ()
    warnings: tuple[str, ...] = ()
    remarks_count: int = 0


@dataclass(frozen=True, slots=True)
class ImportResult:
    connections: tuple[Connection, ...]
    environments: tuple[Environment, ...]
    report: ImportReport


@dataclass(frozen=True, slots=True)
class ApplyReport:
    written: tuple[str, ...] = ()
    backups: tuple[str, ...] = ()
    added: tuple[str, ...] = ()
    duplicates: tuple[str, ...] = ()
    environments_added: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

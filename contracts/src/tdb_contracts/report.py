# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contrato StatementReport: resultado de una sentencia (filas, tiempo, error, advertencias).
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from tdb_contracts._validate import at, check_keys, expect_mapping, get_int, get_str, join
from tdb_contracts.errors import ContractError
from tdb_contracts.statement import Statement
from tdb_contracts.version import SCHEMA_VERSION

MAX_WARNINGS = 20
MAX_WARNING_LEN = 200
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def clean_warnings(items: Any) -> tuple[str, ...]:
    """Normaliza advertencias del servidor al límite del contrato (sin lanzar).

    Descarta lo que no sea texto o quede vacío, cambia los caracteres de control por un
    espacio, recorta cada texto a MAX_WARNING_LEN y deja como máximo MAX_WARNINGS.
    """
    if not isinstance(items, (list, tuple)):
        return ()
    out: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        text = _CONTROL.sub(" ", item).strip()
        if not text:
            continue
        if len(text) > MAX_WARNING_LEN:
            text = text[: MAX_WARNING_LEN - 1] + "…"
        out.append(text)
        if len(out) == MAX_WARNINGS:
            break
    return tuple(out)


@dataclass(frozen=True, slots=True)
class StatementReport:
    """`rows_affected` es el recuento de filas afectadas (None si no aplica o se desconoce).

    `warnings` son las advertencias del servidor (máx. 20 textos de <= 200 caracteres).
    """

    statement: Statement
    elapsed: float
    rows_affected: int | None = None
    error: str | None = None
    warnings: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> StatementReport:
        d = expect_mapping(data, path)
        check_keys(
            d,
            path,
            ["statement", "elapsed"],
            ["rows_affected", "error", "warnings"],
            versioned=True,
        )
        elapsed = d["elapsed"]
        if (
            isinstance(elapsed, bool)
            or not isinstance(elapsed, (int, float))
            or not math.isfinite(elapsed)
            or elapsed < 0
        ):
            raise ContractError(join(path, "elapsed"), "se esperaba un número finito >= 0")
        return cls(
            statement=Statement.from_dict(d["statement"], join(path, "statement")),
            elapsed=float(elapsed),
            rows_affected=get_int(d, "rows_affected", path, 0, 2**63 - 1, default=None),
            error=get_str(d, "error", path, multiline=True, default=None),
            warnings=_get_warnings(d, path),
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "statement": self.statement.to_dict(),
            "elapsed": self.elapsed,
        }
        if self.rows_affected is not None:
            out["rows_affected"] = self.rows_affected
        if self.error is not None:
            out["error"] = self.error
        if self.warnings:
            out["warnings"] = list(self.warnings)
        return out


def _get_warnings(d: Any, path: str) -> tuple[str, ...]:
    if "warnings" not in d:
        return ()
    where = join(path, "warnings")
    raw = d["warnings"]
    if not isinstance(raw, (list, tuple)):
        raise ContractError(where, "se esperaba una lista")
    if len(raw) > MAX_WARNINGS:
        raise ContractError(where, f"máximo {MAX_WARNINGS} advertencias")
    out = []
    for i, item in enumerate(raw):
        out.append(_one_warning(item, at(where, i)))
    return tuple(out)


def _one_warning(item: Any, where: str) -> str:
    if not isinstance(item, str):
        raise ContractError(where, "se esperaba texto")
    if not item or len(item) > MAX_WARNING_LEN:
        raise ContractError(where, f"debe tener entre 1 y {MAX_WARNING_LEN} caracteres")
    if _CONTROL.search(item):
        raise ContractError(where, "caracteres de control no permitidos")
    return item

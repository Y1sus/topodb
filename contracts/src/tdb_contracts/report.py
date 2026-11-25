# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contrato StatementReport: resultado de ejecutar una sentencia (filas, tiempo, error).
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from tdb_contracts._validate import check_keys, expect_mapping, get_int, get_str, join
from tdb_contracts.errors import ContractError
from tdb_contracts.statement import Statement
from tdb_contracts.version import SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class StatementReport:
    statement: Statement
    elapsed: float
    rows_affected: int | None = None
    error: str | None = None

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> StatementReport:
        d = expect_mapping(data, path)
        check_keys(d, path, ["statement", "elapsed"], ["rows_affected", "error"], versioned=True)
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
        return out

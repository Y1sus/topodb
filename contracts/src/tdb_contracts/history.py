# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contrato HistoryEntry: una ejecución (o intento) registrada en el historial y la auditoría.
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from tdb_contracts._validate import (
    SLUG_RE,
    check_keys,
    expect_mapping,
    get_bool,
    get_enum,
    get_int,
    get_str,
    join,
)
from tdb_contracts.errors import ContractError
from tdb_contracts.risk import Action, Risk
from tdb_contracts.statement import StatementKind, _risk_list, _str_list
from tdb_contracts.version import SCHEMA_VERSION

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")


class HistoryOutcome(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    BLOCKED = "blocked"
    DECLINED = "declined"


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    ts: str
    connection_id: str
    environment: str
    text: str
    kind: StatementKind = StatementKind.OTHER
    outcome: HistoryOutcome = HistoryOutcome.COMPLETED
    action: Action = Action.ALLOW
    risks: tuple[Risk, ...] = ()
    tables: tuple[str, ...] = ()
    confirmed: bool = False
    redacted: bool = False
    rows_affected: int | None = None
    elapsed: float | None = None
    error: str | None = None
    id: int | None = None

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> HistoryEntry:
        d = expect_mapping(data, path)
        check_keys(
            d,
            path,
            ["ts", "connection_id", "environment", "text"],
            [
                "kind",
                "outcome",
                "action",
                "risks",
                "tables",
                "confirmed",
                "redacted",
                "rows_affected",
                "elapsed",
                "error",
                "id",
            ],
            versioned=True,
        )
        elapsed = d["elapsed"] if "elapsed" in d else None
        if "elapsed" in d and (
            isinstance(elapsed, bool)
            or not isinstance(elapsed, (int, float))
            or not math.isfinite(elapsed)
            or elapsed < 0
        ):
            raise ContractError(join(path, "elapsed"), "se esperaba un número finito >= 0")
        return cls(
            ts=get_str(d, "ts", path, pattern=TS_RE),
            connection_id=get_str(d, "connection_id", path, pattern=SLUG_RE),
            environment=get_str(d, "environment", path, pattern=SLUG_RE),
            text=get_str(d, "text", path, multiline=True),
            kind=get_enum(d, "kind", path, StatementKind) if "kind" in d else StatementKind.OTHER,
            outcome=(
                get_enum(d, "outcome", path, HistoryOutcome)
                if "outcome" in d
                else HistoryOutcome.COMPLETED
            ),
            action=get_enum(d, "action", path, Action) if "action" in d else Action.ALLOW,
            risks=_risk_list(d, path),
            tables=_str_list(d, "tables", path),
            confirmed=get_bool(d, "confirmed", path, default=False),
            redacted=get_bool(d, "redacted", path, default=False),
            rows_affected=get_int(d, "rows_affected", path, 0, 2**63 - 1, default=None),
            elapsed=None if elapsed is None else float(elapsed),
            error=get_str(d, "error", path, multiline=True, default=None),
            id=get_int(d, "id", path, 1, 2**63 - 1, default=None),
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "ts": self.ts,
            "connection_id": self.connection_id,
            "environment": self.environment,
            "text": self.text,
            "kind": self.kind.value,
            "outcome": self.outcome.value,
            "action": self.action.value,
            "risks": [r.value for r in self.risks],
            "tables": list(self.tables),
            "confirmed": self.confirmed,
            "redacted": self.redacted,
        }
        for key in ("rows_affected", "elapsed", "error", "id"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        return out

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contrato Policy: acción por riesgo y bandera read_only de un ambiente.
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tdb_contracts._validate import (
    SLUG_RE,
    check_keys,
    expect_mapping,
    get_bool,
    get_enum,
    get_str,
)
from tdb_contracts.risk import Action, Risk
from tdb_contracts.version import SCHEMA_VERSION

RULE_KEYS = tuple(r.value for r in Risk)


@dataclass(frozen=True, slots=True)
class Policy:
    name: str
    read_only: bool = False
    rules: tuple[tuple[Risk, Action], ...] = ()

    def action_for(self, risk: Risk) -> Action | None:
        for rule_risk, action in self.rules:
            if rule_risk is risk:
                return action
        return None

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> Policy:
        d = expect_mapping(data, path)
        check_keys(d, path, ["name"], ["read_only", *RULE_KEYS], versioned=True)
        rules = tuple(
            (risk, get_enum(d, risk.value, path, Action)) for risk in Risk if risk.value in d
        )
        return cls(
            name=get_str(d, "name", path, pattern=SLUG_RE),
            read_only=get_bool(d, "read_only", path, default=False),
            rules=rules,
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "name": self.name,
            "read_only": self.read_only,
        }
        for risk, action in self.rules:
            out[risk.value] = action.value
        return out

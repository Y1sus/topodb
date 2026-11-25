# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contratos Decision y ScriptDecision: resultado del guard por sentencia y por script.
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tdb_contracts._validate import (
    at,
    check_keys,
    expect_mapping,
    get_enum,
    get_str,
    join,
)
from tdb_contracts.errors import ContractError
from tdb_contracts.risk import Action, Risk, stricter
from tdb_contracts.version import SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class Decision:
    action: Action
    risks: tuple[Risk, ...] = ()
    reason: str = ""
    confirm_text: str | None = None

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> Decision:
        d = expect_mapping(data, path)
        check_keys(d, path, ["action"], ["risks", "reason", "confirm_text"])
        action = get_enum(d, "action", path, Action)
        raw = d.get("risks", [])
        if not isinstance(raw, (list, tuple)):
            raise ContractError(join(path, "risks"), "se esperaba una lista")
        risks: list[Risk] = []
        for i, item in enumerate(raw):
            try:
                risks.append(Risk(item))
            except ValueError:
                raise ContractError(at(join(path, "risks"), i), "riesgo inválido") from None
        confirm_text = get_str(d, "confirm_text", path, default=None)
        if (confirm_text is None) == (action is Action.CONFIRM_TYPING_NAME):
            raise ContractError(
                join(path, "confirm_text"),
                "requerido solo con la acción confirm_typing_name",
            )
        return cls(
            action=action,
            risks=tuple(risks),
            reason=get_str(d, "reason", path, allow_empty=True, multiline=True, default=""),
            confirm_text=confirm_text,
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "action": self.action.value,
            "risks": [r.value for r in self.risks],
            "reason": self.reason,
        }
        if self.confirm_text is not None:
            out["confirm_text"] = self.confirm_text
        return out


@dataclass(frozen=True, slots=True)
class ScriptDecision:
    action: Action
    decisions: tuple[Decision, ...]

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> ScriptDecision:
        d = expect_mapping(data, path)
        check_keys(d, path, ["action", "decisions"], versioned=True)
        action = get_enum(d, "action", path, Action)
        raw = d["decisions"]
        if not isinstance(raw, (list, tuple)):
            raise ContractError(join(path, "decisions"), "se esperaba una lista")
        decisions = tuple(
            Decision.from_dict(item, at(join(path, "decisions"), i)) for i, item in enumerate(raw)
        )
        if action is not stricter(*(x.action for x in decisions)):
            raise ContractError(
                join(path, "action"), "debe ser la acción más severa de las decisiones"
            )
        return cls(action=action, decisions=decisions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "action": self.action.value,
            "decisions": [x.to_dict() for x in self.decisions],
        }

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Decide la acción de una sentencia o script según ambiente y política. Falla cerrado.
from __future__ import annotations

from collections.abc import Sequence

from tdb_contracts import (
    Action,
    Decision,
    Environment,
    Policy,
    Risk,
    ScriptDecision,
    Statement,
    StatementKind,
    stricter,
)

from tdb_guard.errors import PolicyMismatch

DESTRUCTIVE = frozenset(
    {Risk.DELETE_WITHOUT_WHERE, Risk.UPDATE_WITHOUT_WHERE, Risk.DROP, Risk.TRUNCATE}
)
DESTRUCTIVE_FLOOR = Action.CONFIRM
UNCLASSIFIED_FLOOR = Action.CONFIRM
READ_ONLY_RISKS = frozenset({Risk.SELECT_WITHOUT_WHERE_OR_LIMIT})


def _check_inputs(environment: object, policy: object) -> None:
    if not isinstance(environment, Environment):
        raise TypeError("environment debe ser Environment")
    if not isinstance(policy, Policy):
        raise TypeError("policy debe ser Policy")
    if not isinstance(policy.read_only, bool):
        raise TypeError("policy.read_only debe ser bool")
    if not isinstance(policy.rules, tuple):
        raise TypeError("policy.rules debe ser tuple")
    for rule in policy.rules:
        if (
            not isinstance(rule, tuple)
            or len(rule) != 2
            or not isinstance(rule[0], Risk)
            or not isinstance(rule[1], Action)
        ):
            raise TypeError("policy.rules debe contener pares (Risk, Action)")
    if not isinstance(environment.name, str) or not isinstance(environment.policy, str):
        raise TypeError("environment.name y environment.policy deben ser str")
    if not isinstance(policy.name, str):
        raise TypeError("policy.name debe ser str")
    if policy.name != environment.policy:
        raise PolicyMismatch(environment.name, environment.policy, policy.name)


def _check_statement(statement: object) -> Statement:
    if not isinstance(statement, Statement):
        raise TypeError("se esperaba un Statement")
    if not isinstance(statement.kind, StatementKind):
        raise TypeError("statement.kind debe ser StatementKind")
    if not isinstance(statement.risks, tuple) or not all(
        isinstance(r, Risk) for r in statement.risks
    ):
        raise TypeError("statement.risks debe ser tuple de Risk")
    return statement


def _risk_action(risk: Risk, policy: Policy) -> tuple[Action, str]:
    rule = policy.action_for(risk)
    if risk is Risk.UNCLASSIFIED:
        configured = [action for _, action in policy.rules]
        base = stricter(UNCLASSIFIED_FLOOR, *configured)
        why = "no se pudo clasificar: se aplica la acción más severa de la política"
        if policy.read_only:
            base, why = Action.BLOCK, "no se pudo clasificar en un ambiente de solo lectura"
        if rule is not None:
            base = stricter(base, rule)
        return base, why
    if rule is not None:
        return rule, f"regla '{risk.value}' = {rule.value}"
    if risk in DESTRUCTIVE:
        return DESTRUCTIVE_FLOOR, (
            f"'{risk.value}' sin regla: piso {DESTRUCTIVE_FLOOR.value} para riesgos destructivos"
        )
    return Action.ALLOW, f"'{risk.value}' sin regla: se permite"


def _read_only_violation(statement: Statement) -> bool:
    if statement.kind is not StatementKind.SELECT:
        return True
    return not set(statement.risks) <= READ_ONLY_RISKS


def _decide(statement: Statement, environment: Environment, policy: Policy) -> Decision:
    risks = tuple(r for r in Risk if r in statement.risks)
    action = Action.ALLOW
    reason = "sin riesgos: se permite"
    if risks:
        pairs = [_risk_action(r, policy) for r in risks]
        action = stricter(*(a for a, _ in pairs))
        reason = next(why for a, why in pairs if a is action)
    if policy.read_only and _read_only_violation(statement):
        action = Action.BLOCK
        reason = (
            f"ambiente de solo lectura: se bloquea una sentencia '{statement.kind.value}'"
            " que no es una lectura pura"
        )
    confirm_text = None
    if action is Action.CONFIRM_TYPING_NAME:
        if environment.name.strip():
            confirm_text = environment.name
        else:
            action = Action.BLOCK
            reason = "el ambiente no tiene nombre para confirmar: se bloquea"
    return Decision(action=action, risks=risks, reason=reason, confirm_text=confirm_text)


def evaluate(statement: Statement, environment: Environment, policy: Policy) -> Decision:
    _check_inputs(environment, policy)
    return _decide(_check_statement(statement), environment, policy)


def evaluate_script(
    statements: Sequence[Statement], environment: Environment, policy: Policy
) -> ScriptDecision:
    _check_inputs(environment, policy)
    if isinstance(statements, (str, bytes)) or not isinstance(statements, Sequence):
        raise TypeError("statements debe ser una secuencia de Statement")
    checked = [_check_statement(s) for s in statements]
    decisions = tuple(_decide(s, environment, policy) for s in checked)
    return ScriptDecision(action=stricter(*(d.action for d in decisions)), decisions=decisions)

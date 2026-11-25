# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Núcleo puro del flujo de ejecución: plan -> guardia -> confirmación -> run. Falla cerrado.
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from tdb_contracts import Action
from tdb_session.api import (
    Confirmation,
    OnFailure,
    PlanRejected,
    RunHandle,
    RunPlan,
    Scope,
    Session,
    SessionBusy,
)


class GateKind(StrEnum):
    EMPTY = "empty"
    BLOCK = "block"
    ALLOW = "allow"
    CONFIRM = "confirm"
    TYPING = "typing"


class Outcome(StrEnum):
    EMPTY = "empty"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    BUSY = "busy"
    FAILED = "failed"
    STARTED = "started"


@dataclass(frozen=True)
class Request:
    script: str
    scope: Scope
    start: int = 0
    end: int | None = None
    cursor: int = 0
    on_failure: OnFailure = OnFailure.STOP


@dataclass(frozen=True)
class Gate:
    kind: GateKind
    text: str | None = None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class FlowResult:
    outcome: Outcome
    plan: RunPlan | None = None
    handle: RunHandle | None = None
    reasons: tuple[str, ...] = ()
    error: str = ""


Confirm = Callable[[RunPlan, Gate], "str | None"]
Launch = Callable[[RunPlan, "Confirmation | None"], RunHandle]


def reasons_of(plan: RunPlan) -> tuple[str, ...]:
    return tuple(d.reason for d in plan.decision.decisions if d.reason)


def classify(plan: RunPlan) -> Gate:
    """Cualquier cosa que no sea una acción conocida y consistente se trata como BLOCK."""
    if plan.empty:
        return Gate(GateKind.EMPTY)
    reasons = reasons_of(plan)
    action = plan.action
    text = plan.confirm_text
    if action is Action.ALLOW and text is None:
        return Gate(GateKind.ALLOW, None, reasons)
    if action is Action.CONFIRM and text is None:
        return Gate(GateKind.CONFIRM, None, reasons)
    if action is Action.CONFIRM_TYPING_NAME and text:
        return Gate(GateKind.TYPING, text, reasons)
    if action is Action.BLOCK:
        return Gate(GateKind.BLOCK, None, reasons)
    return Gate(GateKind.BLOCK, None, (*reasons, "decisión del guardia inconsistente"))


def accepts(gate: Gate, typed: str | None) -> bool:
    """TYPING exige igualdad exacta (sin strip ni cambio de mayúsculas)."""
    if gate.kind is GateKind.ALLOW or gate.kind is GateKind.CONFIRM:
        return True
    if gate.kind is GateKind.TYPING:
        return typed is not None and typed == gate.text
    return False


def confirmation_for(plan: RunPlan, gate: Gate, typed: str | None) -> Confirmation | None:
    if gate.kind is GateKind.ALLOW:
        return None
    if gate.kind is GateKind.CONFIRM:
        return Confirmation(plan.plan_id, None)
    return Confirmation(plan.plan_id, typed)


def decline(session: Session, plan: RunPlan) -> None:
    """Deja constancia en el historial de que el usuario no confirmó; nunca interrumpe el flujo."""
    try:
        session.record_declined(plan)
    except Exception:  # noqa: BLE001, S110
        pass


def run_flow(
    session: Session, request: Request, confirm: Confirm, launch: Launch | None = None
) -> FlowResult:
    """Bloqueante: llamar desde un worker. `confirm` devuelve lo tecleado o None si se cancela.

    `launch` sustituye a `session.run` (p. ej. `session.export`) sin saltarse plan ni confirmación.
    """
    try:
        plan = session.plan(
            request.script,
            request.scope,
            start=request.start,
            end=request.end,
            cursor=request.cursor,
        )
    except Exception as exc:  # noqa: BLE001
        return FlowResult(Outcome.FAILED, error=describe_error(exc))
    gate = classify(plan)
    if gate.kind is GateKind.EMPTY:
        return FlowResult(Outcome.EMPTY, plan)
    if gate.kind is GateKind.BLOCK:
        return FlowResult(Outcome.BLOCKED, plan, reasons=gate.reasons)
    typed: str | None = None
    if gate.kind is not GateKind.ALLOW:
        typed = confirm(plan, gate)
        if typed is None:
            decline(session, plan)
            return FlowResult(Outcome.CANCELLED, plan)
        if not accepts(gate, typed):
            decline(session, plan)
            return FlowResult(Outcome.CANCELLED, plan, error="confirmación incorrecta")
    confirmation = confirmation_for(plan, gate, typed)
    try:
        if launch is not None:
            handle = launch(plan, confirmation)
        else:
            handle = session.run(plan, confirmation, on_failure=request.on_failure)
    except PlanRejected as exc:
        return FlowResult(Outcome.REJECTED, plan, error=str(exc))
    except SessionBusy as exc:
        return FlowResult(Outcome.BUSY, plan, error=str(exc))
    except Exception as exc:  # noqa: BLE001
        return FlowResult(Outcome.FAILED, plan, error=describe_error(exc))
    return FlowResult(Outcome.STARTED, plan, handle)


def describe_error(exc: BaseException) -> str:
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__

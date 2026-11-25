# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eventos y estados observables del túnel para que la TUI notifique.
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum


class EventKind(StrEnum):
    OPENED = "opened"
    DOWN = "down"
    RETRYING = "retrying"
    CLOSED = "closed"
    FAILED = "failed"


class TunnelState(StrEnum):
    IDLE = "idle"
    OPEN = "open"
    DOWN = "down"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class TunnelEvent:
    kind: EventKind
    connection_id: str
    message: str = ""
    attempt: int = 0
    delay: float = 0.0


EventCallback = Callable[[TunnelEvent], None]


def emit(callback: EventCallback | None, event: TunnelEvent) -> None:
    """Un callback roto de la UI nunca debe tumbar el túnel."""
    if callback is None:
        return
    try:
        callback(event)
    except Exception:  # noqa: BLE001, S110
        pass

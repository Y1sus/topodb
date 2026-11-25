# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Política pura de avisos emergentes: tiempos por severidad, fusión de repetidos y tope visible.
"""Sin Textual: decide qué aviso se funde con otro y cuál se retira al pasar el tope."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

MAX_VISIBLE = 3
MERGE_WINDOW = 1.0
TIMEOUTS = {"information": 2.5, "warning": 6.0, "error": 10.0}
RANK = {"information": 0, "warning": 1, "error": 2}


def timeout_for(severity: str, explicit: float | None = None) -> float:
    return explicit if explicit is not None else TIMEOUTS.get(severity, TIMEOUTS["information"])


def mergeable(severity: str) -> bool:
    """Los errores (y los bloqueos, que son errores) nunca se fusionan."""
    return severity != "error"


def merged_text(base: str, count: int) -> str:
    return f"{base} ×{count}"


def pick_victim(live: Sequence[Any]) -> Any:
    """El más antiguo de los que no son error; si todos lo son, el más antiguo."""
    pool = [n for n in live if n.severity != "error"] or list(live)
    return min(pool, key=lambda n: n.raised_at)

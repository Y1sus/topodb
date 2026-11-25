# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Núcleo puro de la barra de actividad: tareas en curso, texto de la barra y avisos por tiempo.
"""Sin Textual: la app deriva la lista de tareas de su estado y aquí se compone el texto."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from rich.text import Text

from tdb_tui.marks import fmt_clock, one_line

SLOW_AFTER = 3.0
SQL_MAX = 40
KIND_ORDER = ("query", "count", "data", "export", "connect", "tree")


@dataclass(frozen=True)
class Activity:
    """Una tarea en curso: `kind` ordena la principal; `cancel` dice si `esc` la detiene."""

    key: str
    kind: str
    label: str
    t0: float
    cancel: bool = False
    extra: str = ""


def abbreviate(sql: str, limit: int = SQL_MAX) -> str:
    return one_line(sql, limit)


def export_speed(rows: int, seconds: float) -> str:
    """Filas y velocidad de una exportación (`12 400 filas · 3 100 filas/s`)."""
    text = f"{rows:,} filas".replace(",", " ")
    if seconds >= 0.5 and rows:
        text += f" · {int(rows / seconds):,} filas/s".replace(",", " ")
    return text


def primary(items: Sequence[Activity]) -> Activity | None:
    if not items:
        return None
    rank = {k: i for i, k in enumerate(KIND_ORDER)}
    return min(items, key=lambda a: (rank.get(a.kind, len(rank)), a.t0))


def slow(item: Activity, now: float) -> bool:
    return now - item.t0 >= SLOW_AFTER


def activity_text(
    items: Sequence[Activity],
    now: float,
    glyph: str,
    *,
    info: str,
    warn: str,
    muted: str,
    cancel_hint: str = "esc",
    max_cells: int | None = None,
) -> Text:
    """Segmento de la barra de estado; vacío sin tareas. Pasa a `warn` tras 3 s.

    Con `max_cells` se acorta lo menos importante (el rótulo, luego el extra y la pista) para que
    el resto de la barra (ambiente, SOLO LECTURA) no quede recortado.
    """
    lead = primary(items)
    if lead is None:
        return Text(no_wrap=True, overflow="ellipsis")
    is_slow = slow(lead, now)
    style = f"bold {warn}" if is_slow else f"bold {info}"
    count = f"{len(items)} en curso · " if len(items) > 1 else ""
    clock = fmt_clock(now - lead.t0)
    cancellable = any(a.cancel for a in items)

    def build(label: str, extra: str, hint: str) -> Text:
        out = Text(no_wrap=True, overflow="ellipsis")
        out.append(f"{glyph} {count}", style=style)
        parts = [
            (label, style if is_slow else ""),
            (extra, muted),
            (clock, style),
            (hint, f"bold {warn}" if is_slow else muted),
        ]
        first = True
        for text, st in parts:
            if not text:
                continue
            out.append(text if first else f" · {text}", style=st)
            first = False
        return out

    full_hint = ""
    if cancellable:
        full_hint = f"{cancel_hint} para cancelar" if is_slow else f"{cancel_hint} cancela"
    short_hint = cancel_hint if cancellable else ""
    whole = build(lead.label, lead.extra, full_hint)
    if max_cells is None or whole.cell_len <= max_cells:
        return whole
    for extra, hint in (
        (lead.extra, full_hint),
        ("", full_hint),
        ("", short_hint),
        ("", ""),
    ):
        room = max_cells - build("", extra, hint).cell_len - 3
        if room >= len(lead.label):
            return build(lead.label, extra, hint)
        if room >= 8:
            return build(one_line(lead.label, room), extra, hint)
    return build("", "", "")

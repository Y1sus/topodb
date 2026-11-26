# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ayudas puras del eval de marcas y actividad: lectura de líneas renderizadas y guiones de resalte.
from __future__ import annotations

import re
from dataclasses import dataclass

SPIN = frozenset("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏")
OK, ERR, WARN, CANCEL, BLOCK = "✓", "✗", "⚠", "⊘", "🛡"
WAIT_TEXT = "esperando confirmación"
TIME = re.compile(r"^(\d+) ms$|^(\d+) s$|^(\d+):(\d{2})$")
BAR_CLOCK = re.compile(r" · (\d+):(\d{2})(?: · |\s*\|)")
TARGET = re.compile(r"Ejecutará: líneas? (\d+)(?:-(\d+))?")
BADGE = re.compile(r"^\s*(?:☰|N) \d+ \| ")


def margin_glyph(line: str, gutter: int, *, before_number: bool = False) -> str:
    """Celda donde la tui pinta el spinner o la marca.

    Diseño actual: antes del número de línea (columna 1, `MARK_COLUMNS` en `tdb_tui.widgets`).
    Diseño anterior: penúltima celda del número de línea.
    """
    col = 1 if before_number else gutter - 2
    return line[col] if gutter >= 3 and 0 <= col < len(line) else ""


@dataclass(frozen=True)
class Tail:
    body: str
    time: str | None
    detail: str

    @property
    def seconds(self) -> float | None:
        return seconds_of(self.time) if self.time else None


def split_tail(line: str, gutter: int) -> Tail:
    """Texto de la sentencia y lo atenuado que la tui añade tras tres espacios: tiempo y detalle."""
    text = line[gutter:].rstrip()
    found = re.match(r"^(.*?\S) {3}(\S.*)$", text)
    if found is None:
        return Tail(text, None, "")
    body, rest = found.groups()
    parts = rest.split(" · ")
    if TIME.match(parts[0]) or parts[0] == WAIT_TEXT:
        return Tail(body, parts[0], " · ".join(parts[1:]))
    return Tail(body, None, rest)


def seconds_of(text: str) -> float | None:
    """`415 ms`, `5 s` y `1:07` a segundos (la tui trunca: 5 s es de 5.0 a 5.99)."""
    found = TIME.match(text)
    if found is None:
        return None
    ms, s, m, ss = found.groups()
    if ms is not None:
        return int(ms) / 1000
    if s is not None:
        return float(s)
    return int(m) * 60 + int(ss)


def bar_clock(bar: str) -> int | None:
    """Reloj `m:ss` de la barra de actividad en segundos (None si no hay actividad)."""
    found = BAR_CLOCK.search(bar)
    return None if found is None else int(found.group(1)) * 60 + int(found.group(2))


def strip_badge(bar: str) -> str:
    """La barra sin la insignia `☰ N |` del centro de notificaciones (va antes de la actividad)."""
    return BADGE.sub("", bar)


def bar_glyph(bar: str) -> str:
    text = bar.strip()
    return text[0] if text else ""


def target_lines(bar: str) -> tuple[int, int] | None:
    """`Ejecutará: líneas 4-6` o `línea 7` a filas 1-based (primera, última)."""
    found = TARGET.search(bar)
    if found is None:
        return None
    first = int(found.group(1))
    return first, int(found.group(2) or first)


def span_rows(rows: set[int]) -> tuple[int, int] | None:
    return (min(rows) + 1, max(rows) + 1) if rows else None


# ---- guion del resalte (resalte = ejecución)

HL_SQL = "\n".join(
    [
        "SELECT 101 AS hl;",
        "",
        "-- comentario",
        "SELECT",
        "  102 AS hl,",
        "  'a;b' AS txt;",
        "SELECT 103 AS hl; SELECT 104 AS hl;",
        "",
        "/* bloque */ SELECT 105 AS hl",
        "-- cola",
    ]
)
HL_MONGO = "\n".join(
    [
        "db.fb_hl.find({_id: 101});",
        "",
        "// comentario",
        "db.fb_hl.find({",
        "  $or: [{tag: 'a;b'}, {_id: 102}]",
        "});",
        "db.fb_hl.find({_id: 103}); db.fb_hl.find({_id: 104});",
        "",
        "/* bloque */ db.fb_hl.find({_id: 105})",
        "// cola",
    ]
)
# (fila, columna) del cursor -> literales aceptables. Calculado a mano, no con el parser:
# la sentencia 102 ocupa las filas 3-5, 103 y 104 comparten la fila 6, 105 la fila 8.
HL_CORE = {101: (0, 0), 102: (3, 5), 103: (6, 6), 104: (6, 6), 105: (8, 8)}
HL_POSITIONS: tuple[tuple[tuple[int, int], frozenset[int]], ...] = (
    ((0, 0), frozenset({101})),
    ((0, 8), frozenset({101})),
    ((0, 17), frozenset({101})),
    ((1, 0), frozenset({101})),
    ((2, 4), frozenset({101, 102})),
    ((3, 2), frozenset({102})),
    ((4, 4), frozenset({102})),
    ((5, 4), frozenset({102})),
    ((5, 10), frozenset({102})),
    ((6, 3), frozenset({103})),
    ((6, 24), frozenset({104})),
    ((7, 0), frozenset({104})),
    ((8, 20), frozenset({105})),
    ((9, 3), frozenset({105})),
)
HL_POSITIONS_MONGO = (
    ((0, 0), frozenset({101})),
    ((0, 8), frozenset({101})),
    ((1, 0), frozenset({101})),
    ((2, 4), frozenset({101, 102})),
    ((3, 2), frozenset({102})),
    ((4, 4), frozenset({102})),
    ((5, 1), frozenset({102})),
    ((6, 3), frozenset({103})),
    ((6, 40), frozenset({104})),
    ((7, 0), frozenset({104})),
    ((8, 20), frozenset({105})),
    ((9, 3), frozenset({105})),
)

# Nombres de los sabotajes del meta-eval: el test de puerta exige al menos 5 y que cada uno exista.
SABOTAGES = (
    "frozen_spinner",
    "error_marked_ok",
    "timer_never_stops",
    "declined_stays_warning",
    "no_warning_before_modal",
    "toast_cap_removed",
    "target_off_by_one",
    "edit_keeps_marks",
    "activity_hides_clock",
)

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Núcleo puro de las marcas de ejecución del editor: estados, huella, ajuste por edición y tiempos.
"""Sin Textual ni sesión: se prueba con texto plano.

Cada sentencia ejecutada lleva una `Mark` con su rango en el texto del editor y la huella de ese
texto. Al editar, el rango se corrige por la diferencia (prefijo y sufijo comunes) y la marca se
descarta si la edición toca su texto. `RunMarks` traduce los eventos de una ejecución a estados.
Varias sentencias pueden empezar en la misma línea: el margen muestra la de mayor atención y tras
el texto van los tiempos de todas.
"""

from __future__ import annotations

import hashlib
from bisect import bisect_left
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from tdb_contracts import Action, StatementKind


class MarkState(StrEnum):
    QUEUED = "queued"
    WAITING = "waiting"
    RUNNING = "running"
    OK = "ok"
    ERROR = "error"
    WARN = "warn"
    CANCELLED = "cancelled"
    BLOCKED = "blocked"


IN_FLIGHT = frozenset({MarkState.QUEUED, MarkState.WAITING, MarkState.RUNNING})
# estado: (nombre de icono, variable de color del tema); RUNNING usa el spinner
LOOK: dict[MarkState, tuple[str, str]] = {
    MarkState.QUEUED: ("mark-queue", "tdb-muted"),
    MarkState.WAITING: ("mark-warn", "tdb-warn"),
    MarkState.RUNNING: ("", "tdb-info"),
    MarkState.OK: ("mark-ok", "tdb-ok"),
    MarkState.ERROR: ("mark-err", "tdb-bad"),
    MarkState.WARN: ("mark-warn", "tdb-warn"),
    MarkState.CANCELLED: ("mark-cancel", "tdb-muted"),
    MarkState.BLOCKED: ("mark-block", "tdb-orange"),
}
WAIT_TEXT = "esperando confirmación"
LABEL = {
    MarkState.QUEUED: "en cola",
    MarkState.WAITING: "esperando confirmación",
    MarkState.RUNNING: "ejecutando",
    MarkState.OK: "correcta",
    MarkState.ERROR: "con error",
    MarkState.WARN: "requiere atención",
    MarkState.CANCELLED: "cancelada",
    MarkState.BLOCKED: "bloqueada por el guard",
}
DETAIL_MAX = 200
# de mayor a menor atención: decide el glifo de una línea con varias sentencias
ATTENTION = (
    MarkState.ERROR,
    MarkState.BLOCKED,
    MarkState.WARN,
    MarkState.WAITING,
    MarkState.RUNNING,
    MarkState.QUEUED,
    MarkState.CANCELLED,
    MarkState.OK,
)
HOT = frozenset({MarkState.ERROR, MarkState.BLOCKED, MarkState.WARN})
TIP_MAX = 12
PREVIEW_MAX = 60


def fingerprint(text: str, start: int, end: int) -> str:
    return hashlib.blake2s(text[start:end].encode(), digest_size=8).hexdigest()


def fmt_elapsed(seconds: float) -> str:
    """`415 ms`, `3 s`, `1:07` (menos de 1 s en ms, menos de 1 min en s, después m:ss)."""
    seconds = max(seconds, 0.0)
    if seconds < 1:
        return f"{int(seconds * 1000)} ms"
    whole = int(seconds)
    if whole < 60:
        return f"{whole} s"
    return f"{whole // 60}:{whole % 60:02d}"


def fmt_clock(seconds: float) -> str:
    """Reloj `m:ss` de la barra de actividad (`0:07`)."""
    whole = int(max(seconds, 0.0))
    return f"{whole // 60}:{whole % 60:02d}"


def one_line(text: str, limit: int = DETAIL_MAX) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


@dataclass(frozen=True)
class EditSpan:
    """Tramo cambiado entre dos textos: [start, old_end) pasó a [start, new_end)."""

    start: int
    old_end: int
    new_end: int

    @property
    def delta(self) -> int:
        return self.new_end - self.old_end


def edit_span(old: str, new: str) -> EditSpan:
    if old == new:
        return EditSpan(len(new), len(new), len(new))
    limit = min(len(old), len(new))
    p = 0
    while p < limit and old[p] == new[p]:
        p += 1
    s = 0
    while s < limit - p and old[len(old) - 1 - s] == new[len(new) - 1 - s]:
        s += 1
    return EditSpan(p, len(old) - s, len(new) - s)


def translate(start: int, end: int, span: EditSpan) -> tuple[int, int] | None:
    """Rango tras la edición, o None si la edición toca el texto del rango."""
    if span.start == span.old_end == span.new_end:
        return start, end
    if end <= span.start:
        return start, end
    if start >= span.old_end:
        return start + span.delta, end + span.delta
    return None


@dataclass(eq=False)
class Mark:
    start: int
    end: int
    state: MarkState
    fp: str
    t0: float | None = None
    elapsed: float | None = None
    detail: str = ""
    row: int = 0
    row_end: int = 0
    alive: bool = True
    message: str = ""
    warnings: tuple[str, ...] = ()
    rows_affected: int | None = None
    where: str = ""

    @property
    def terminal(self) -> bool:
        return self.state not in IN_FLIGHT

    def time_text(self, now: float) -> str:
        if self.state is MarkState.RUNNING and self.t0 is not None:
            return fmt_elapsed(now - self.t0)
        if self.state is MarkState.WAITING:
            return WAIT_TEXT
        if self.elapsed is not None and self.state not in IN_FLIGHT | {MarkState.BLOCKED}:
            return fmt_elapsed(self.elapsed)
        return ""

    def end_text(self, now: float) -> str:
        """Texto atenuado al final de la línea: tiempo y, si hay, el detalle."""
        return " · ".join(p for p in (self.time_text(now), self.detail) if p)

    def describe(self, now: float) -> str:
        """Detalle completo para el tooltip del margen (todas las advertencias, una por línea)."""
        head = LABEL[self.state]
        tail = self.end_text(now)
        text = f"{head}: {tail}" if tail else head
        if len(self.warnings) > 1:
            text += "\n" + "\n".join(f"- {one_line(w)}" for w in self.warnings)
        return text

    def detail_lines(self, now: float) -> list[str]:
        """Detalle para el modal: estado, mensaje, advertencias, filas, tiempo y lugar."""
        lines = [f"Estado: {LABEL[self.state]}"]
        if self.message:
            lines.append(f"Mensaje del servidor: {self.message}")
        elif self.detail and not self.warnings:
            lines.append(f"Detalle: {self.detail}")
        if self.warnings:
            lines.append(f"Advertencias ({len(self.warnings)}):")
            lines.extend(f"  - {w}" for w in self.warnings)
        if self.rows_affected is not None:
            lines.append(f"Filas afectadas: {self.rows_affected}")
        elapsed = self.time_text(now)
        if elapsed:
            lines.append(f"Tiempo: {elapsed}")
        if self.where:
            lines.append(f"Conexión y base: {self.where}")
        return lines


def attention_of(report: Any) -> str | None:
    """Motivo de ⚠ tras ejecutar: la primera advertencia del servidor (+N más) o 0 filas."""
    warnings = tuple(str(w) for w in (getattr(report, "warnings", ()) or ()) if str(w).strip())
    if warnings:
        first = one_line(warnings[0], 120)
        return first if len(warnings) == 1 else f"{first} (+{len(warnings) - 1} más)"
    kind = report.statement.kind
    if kind in (StatementKind.UPDATE, StatementKind.DELETE) and report.rows_affected == 0:
        return "0 filas afectadas"
    return None


def dominant(marks: Sequence[Mark]) -> Mark:
    """La marca que representa a un grupo: la de mayor atención y, a igualdad, la primera."""
    return min(marks, key=lambda m: ATTENTION.index(m.state))


def tail_pieces(
    marks: Sequence[Mark], now: float, glyph: Callable[[Mark], str]
) -> list[tuple[str, Mark | None]]:
    """Trozos del texto tras la línea; cada uno con la marca que le da color (None: atenuado).

    Una sentencia: tiempo y detalle. Varias: primero el tiempo de cada una (su glifo si no tiene)
    y después los detalles numerados, así un error largo no oculta los tiempos.
    """
    pieces: list[tuple[str, Mark | None]] = []
    if len(marks) == 1:
        mark = marks[0]
        time_part = mark.time_text(now)
        if time_part:
            pieces.append((time_part, None))
        if mark.detail:
            joiner = " · " if time_part else ""
            pieces.append((joiner + mark.detail, mark if mark.state in HOT else None))
        return pieces
    times = ["" if m.state is MarkState.WAITING else m.time_text(now) for m in marks]
    if not any(times) and not any(m.detail for m in marks):
        return []
    for mark, time_part in zip(marks, times, strict=True):
        joiner = " · " if pieces else ""
        pieces.append((joiner + (time_part or glyph(mark)), mark if mark.state in HOT else None))
    for number, mark in enumerate(marks, 1):
        if mark.detail:
            hot = mark if mark.state in HOT else None
            pieces.append((f" · {number}) {mark.detail}", hot))
    return pieces


@dataclass
class MarkBoard:
    """Marcas de un editor, con el texto al que se refieren sus rangos."""

    text: str = ""
    marks: list[Mark] = field(default_factory=list)
    version: int = 0
    _rows: dict[int, list[Mark]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _rows_at: int = field(default=-1, init=False, repr=False, compare=False)

    def touch(self) -> None:
        """Recalcula las filas de todas las marcas: una pasada por el texto y búsqueda binaria."""
        self.version += 1
        if not self.marks:
            return
        newlines: list[int] = []
        at = self.text.find("\n")
        while at != -1:
            newlines.append(at)
            at = self.text.find("\n", at + 1)
        for m in self.marks:
            m.row = bisect_left(newlines, m.start)
            m.row_end = bisect_left(newlines, max(m.end - 1, m.start))

    def sync(self, new_text: str) -> bool:
        """Ajusta los rangos al texto nuevo; True si algo cambió."""
        if new_text == self.text:
            return False
        span = edit_span(self.text, new_text)
        kept: list[Mark] = []
        for m in self.marks:
            moved = translate(m.start, m.end, span)
            if moved is not None and fingerprint(new_text, *moved) == m.fp:
                m.start, m.end = moved
                kept.append(m)
            else:
                m.alive = False
        self.marks, self.text = kept, new_text
        self.touch()
        return True

    def add(
        self,
        script: str,
        start: int,
        end: int,
        state: MarkState,
        *,
        touch: bool = True,
        bulk: bool = False,
        **fields: Any,
    ) -> Mark | None:
        """Marca la sentencia [start, end) de `script`; sustituye las que se le solapan."""
        if script != self.text:
            moved = translate(start, end, edit_span(script, self.text))
            if moved is None or fingerprint(self.text, *moved) != fingerprint(script, start, end):
                return None
            start, end = moved
        if not 0 <= start < end <= len(self.text):
            return None
        mark = Mark(start, end, state, fingerprint(self.text, start, end), **fields)
        if not bulk:  # `bulk`: el llamador garantiza rangos que no se solapan (un plan)
            for old in self.marks:
                if old.start < end and start < old.end:
                    old.alive = False
            self.marks = [m for m in self.marks if m.alive]
        self.marks.append(mark)
        if touch:
            self.touch()
        return mark

    def drop_overlapped(self, fresh: Sequence[Mark]) -> None:
        """Quita las marcas anteriores que solapan alguna de `fresh` (que no se solapan entre
        sí): una búsqueda binaria por marca, también con miles de sentencias."""
        if not fresh:
            return
        ranges = sorted((m.start, m.end) for m in fresh)
        starts = [start for start, _ in ranges]
        keep = {id(m) for m in fresh}

        def overlapped(m: Mark) -> bool:
            i = bisect_left(starts, m.end) - 1
            return i >= 0 and ranges[i][1] > m.start

        self.remove([m for m in self.marks if id(m) not in keep and overlapped(m)])

    def remove(self, marks: Iterable[Mark]) -> None:
        drop = {id(m) for m in marks}
        if not drop:
            return
        for m in self.marks:
            if id(m) in drop:
                m.alive = False
        self.marks = [m for m in self.marks if m.alive]
        self.touch()

    def clear(self, *, terminal_only: bool = False) -> None:
        keep = [m for m in self.marks if terminal_only and not m.terminal]
        for m in self.marks:
            if m not in keep:
                m.alive = False
        self.marks = keep
        self.touch()

    def by_row(self) -> dict[int, list[Mark]]:
        """Marcas agrupadas por su línea inicial, en el orden del texto (se calcula una vez por
        versión: se consulta en cada línea pintada)."""
        if self._rows_at != self.version:
            rows: dict[int, list[Mark]] = {}
            for m in sorted(self.marks, key=lambda m: m.start):
                rows.setdefault(m.row, []).append(m)
            self._rows, self._rows_at = rows, self.version
        return self._rows

    def first_rows(self) -> dict[int, Mark]:
        """La marca que representa cada línea (la de mayor atención)."""
        return {row: dominant(found) for row, found in self.by_row().items()}

    def preview(self, mark: Mark) -> str:
        return one_line(self.text[mark.start : mark.end], PREVIEW_MAX)

    def tooltip(self, row: int, now: float) -> str | None:
        """Detalle de las sentencias que empiezan en `row`, para el margen."""
        found = self.by_row().get(row)
        if not found:
            return None
        if len(found) == 1:
            return found[0].describe(now)
        lines = [
            f"{number}) {self.preview(m)}\n{m.describe(now)}"
            for number, m in enumerate(found[:TIP_MAX], 1)
        ]
        if len(found) > TIP_MAX:
            lines.append(f"(+{len(found) - TIP_MAX} más en el detalle de la marca)")
        return "\n".join(lines)

    def detail_lines(self, found: Sequence[Mark], now: float) -> list[str]:
        """Detalle para el modal de todas las marcas de una línea."""
        if len(found) == 1:
            return found[0].detail_lines(now)
        lines: list[str] = []
        for number, m in enumerate(found, 1):
            if lines:
                lines.append("")
            lines.append(f"Sentencia {number} de {len(found)}: {self.preview(m)}")
            lines.extend(m.detail_lines(now))
        return lines

    def tinted_rows(self) -> set[int]:
        """Filas de las sentencias que están por ejecutarse o ejecutándose."""
        rows: set[int] = set()
        for m in self.marks:
            if m.state in (MarkState.RUNNING, MarkState.WAITING):
                rows.update(range(m.row, m.row_end + 1))
        return rows

    @property
    def animated(self) -> list[Mark]:
        return [m for m in self.marks if m.state is MarkState.RUNNING]

    def attention(self) -> list[Mark]:
        """Marcas con ✗ o ⚠ en el orden del texto."""
        return sorted(
            (m for m in self.marks if m.state in (MarkState.ERROR, MarkState.WARN)),
            key=lambda m: m.start,
        )

    def jump(self, row: int, step: int) -> Mark | None:
        """Siguiente (+1) o anterior (-1) marca con ✗ o ⚠ respecto a `row`, de forma cíclica."""
        found = self.attention()
        if not found:
            return None
        if step > 0:
            return next((m for m in found if m.row > row), found[0])
        return next((m for m in reversed(found) if m.row < row), found[-1])

    def on_row(self, row: int) -> list[Mark]:
        """Marcas de las sentencias que cubren `row` (en cualquiera de sus líneas)."""
        found = (m for m in self.marks if m.row <= row <= m.row_end)
        return sorted(found, key=lambda m: m.start)


@dataclass(frozen=True)
class Target:
    """Lo que se ejecutaría ahora: rango de texto y filas (0 a n) que ocupa."""

    start: int
    end: int
    first: int
    last: int

    @property
    def label(self) -> str:
        a, b = self.first + 1, self.last + 1
        return f"línea {a}" if a == b else f"líneas {a}-{b}"


def target_of(statements: Sequence[Any], text: str) -> Target | None:
    """Rango que cubren las sentencias que `plan()` ejecutaría (None si no hay ninguna)."""
    if not statements:
        return None
    start = min(s.start for s in statements)
    end = max(s.end if s.end is not None else s.start + len(s.text) for s in statements)
    start, end = max(0, min(start, len(text))), max(0, min(end, len(text)))
    if end <= start:
        return None
    first = text.count("\n", 0, start)
    return Target(start, end, first, text.count("\n", 0, end - 1))


class RunMarks:
    """Traduce los eventos de una ejecución del editor a estados de marca (sin Textual)."""

    def __init__(self, board: MarkBoard, script: str) -> None:
        self.board = board
        self.script = script
        self.marks: list[Mark | None] = []

    def _live(self) -> list[Mark]:
        return [m for m in self.marks if m is not None and m.alive]

    def show_plan(self, statements: Sequence[Any], decisions: Sequence[Any] = ()) -> None:
        """Una marca por sentencia: ⚠ si exige confirmación, 🛡 si la bloquea, ● el resto."""
        self.board.remove(self._live())
        self.marks = []
        aligned = len(decisions) == len(statements)
        for i, st in enumerate(statements):
            action = decisions[i].action if aligned else Action.ALLOW
            detail = one_line(decisions[i].reason) if aligned and decisions[i].reason else ""
            if action is Action.BLOCK:
                state = MarkState.BLOCKED
            elif action in (Action.CONFIRM, Action.CONFIRM_TYPING_NAME):
                state = MarkState.WAITING
            else:
                state, detail = MarkState.QUEUED, ""
            end = st.end if st.end is not None else st.start + len(st.text)
            self.marks.append(
                self.board.add(
                    self.script, st.start, end, state, touch=False, bulk=True, detail=detail
                )
            )
        self.board.drop_overlapped([m for m in self.marks if m is not None])  # re-ejecución
        self.board.touch()  # una sola vez: 2000 sentencias congelaban la interfaz 10 s

    def blocked(self, reasons: Sequence[str]) -> None:
        """Bloqueo del guard: quedan las sentencias bloqueadas (o todas si no se sabe cuál)."""
        rule = one_line("; ".join(reasons)) if reasons else "bloqueada por la política"
        live = self._live()
        keep = [m for m in live if m.state is MarkState.BLOCKED] or live
        self.board.remove([m for m in live if m not in keep])
        for m in keep:
            m.state = MarkState.BLOCKED
            m.detail = m.detail or rule
        self.board.touch()

    def confirmed(self) -> None:
        for m in self._live():
            if m.state is MarkState.WAITING:
                m.state, m.detail = MarkState.QUEUED, ""
        self.board.touch()

    def declined(self) -> None:
        for m in self._live():
            if m.state in IN_FLIGHT:
                m.state, m.detail = MarkState.CANCELLED, "no se confirmó"
        self.board.touch()

    def dismiss(self) -> None:
        self.board.remove(self._live())
        self.marks = []

    def _at(self, index: int) -> Mark | None:
        if 0 <= index < len(self.marks):
            m = self.marks[index]
            return m if m is not None and m.alive else None
        return None

    def started(self, index: int, now: float) -> None:
        m = self._at(index)
        if m is not None:
            m.state, m.t0, m.detail = MarkState.RUNNING, now, ""
            self.board.version += 1  # solo cambia el estado: las filas no se recalculan

    def finished(
        self, index: int, report: Any, cancel_requested: bool = False, where: str = ""
    ) -> None:
        m = self._at(index)
        if m is None:
            return
        m.elapsed = report.elapsed
        m.where = where
        m.rows_affected = report.rows_affected
        m.warnings = tuple(str(w) for w in (getattr(report, "warnings", ()) or ()))
        m.message = str(report.error) if report.error and not cancel_requested else ""
        if report.error and cancel_requested:
            m.state, m.detail = MarkState.CANCELLED, "cancelada"
        elif report.error:
            m.state, m.detail = MarkState.ERROR, one_line(str(report.error))
        elif (why := attention_of(report)) is not None:
            m.state, m.detail = MarkState.WARN, why
        else:
            m.state, m.detail = MarkState.OK, ""
        self.board.version += 1  # solo cambia el estado: las filas no se recalculan

    def run_finished(self, cancelled: bool, message: str = "") -> None:
        """Cierre: lo que no corrió queda ⊘ si se canceló y sin marca si falló antes."""
        for m in self._live():
            if m.state not in IN_FLIGHT:
                continue
            if cancelled:
                m.state, m.detail = MarkState.CANCELLED, "cancelada"
            elif m.state is MarkState.RUNNING:
                m.state, m.detail = MarkState.ERROR, one_line(message) if message else "falló"
            else:
                self.board.remove([m])
        self.board.touch()

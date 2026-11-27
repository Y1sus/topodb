# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pantalla de historial: búsqueda FTS, filtros, tabla paginada, detalle y acciones (nunca ejecuta).
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from rich.text import Text
from tdb_contracts import HistoryEntry, HistoryOutcome
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.timer import Timer
from textual.widgets import Button, DataTable, Input, Label, Select, Static

from tdb_tui.flow import describe_error
from tdb_tui.screens import BaseModal, ChoiceModal
from tdb_tui.ui import (
    KEY_ENTER,
    KEY_ESC,
    ActionButton,
    cell_painter,
    icon_of,
    tdb_color,
    title_text,
)

PAGE = 40
DEBOUNCE = 0.15
ALL = ""
OUTCOME_LABEL: dict[HistoryOutcome, tuple[str, str]] = {
    # resultado: (etiqueta, estilo: variable `tdb-*` del tema y prefijo de Rich)
    HistoryOutcome.COMPLETED: ("completado", "tdb-ok"),
    HistoryOutcome.FAILED: ("FALLÓ", "bold tdb-bad"),
    HistoryOutcome.CANCELLED: ("cancelado", "tdb-warn"),
    HistoryOutcome.BLOCKED: ("BLOQUEADO", "bold reverse tdb-bad"),
    HistoryOutcome.DECLINED: ("DECLINADO", "bold reverse tdb-orange"),
}
Runner = Callable[[Callable[[], Any], Callable[[Any], None], Callable[[BaseException], None]], None]


def one_line(text: str, limit: int = 60) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def local_time(ts: str) -> str:
    try:
        return (
            datetime.fromisoformat(ts.replace("Z", "+00:00"))
            .astimezone()
            .strftime("%Y-%m-%d %H:%M:%S")
        )
    except ValueError:
        return ts


def outcome_text(outcome: HistoryOutcome, color_of: Callable[[str], str] | None = None) -> Text:
    """Resultado con el color del tema: `color_of('tdb-ok')` devuelve el hex de la variable."""
    label, spec = OUTCOME_LABEL.get(outcome, (str(outcome), ""))
    words = spec.split()
    var = words.pop() if words and words[-1].startswith("tdb-") else ""
    color = color_of(var) if (color_of and var) else ""
    return Text(label, style=" ".join([*words, color]).strip())


def detail_text(entry: HistoryEntry, conn_name: str) -> str:
    label = OUTCOME_LABEL.get(entry.outcome, (str(entry.outcome),))[0]
    rows = "-" if entry.rows_affected is None else str(entry.rows_affected)
    secs = "-" if entry.elapsed is None else f"{entry.elapsed:.3f} s"
    head = (
        f"{local_time(entry.ts)} | {conn_name} [{entry.environment}] | {label} | "
        f"guardia: {entry.action.value}{' (confirmada)' if entry.confirmed else ''} | "
        f"filas: {rows} | tiempo: {secs}"
    )
    parts = [head]
    if entry.error:
        parts.append(f"Error: {entry.error}")
    if entry.redacted:
        parts.append("Sentencia redactada: los secretos se guardaron como '***'.")
    parts.append("")
    parts.append(entry.text)
    return "\n".join(parts)


class HistoryScreen(BaseModal):
    """Busca en el historial; Enter o «Insertar» devuelven el texto (jamás se ejecuta)."""

    DEFAULT_CSS = """
    HistoryScreen > #history-box { width: 100%; height: 100%; max-height: 100%; }
    HistoryScreen #h-filters { height: 3; }
    HistoryScreen #h-q { width: 2fr; min-width: 8; }
    HistoryScreen Select { width: 1fr; min-width: 6; }
    HistoryScreen #h-table { height: 1fr; min-height: 3; }
    HistoryScreen #h-page { height: 1; color: $tdb-muted; }
    HistoryScreen #h-detail-box { height: 20%; min-height: 2; max-height: 9; border: round $panel;
        background: $background; padding: 0 1; }
    HistoryScreen .buttons Button { padding: 0; }
    HistoryScreen #h-prev, HistoryScreen #h-next { min-width: 3; }
    """

    def __init__(
        self,
        store: Any,
        run: Runner,
        notify: Callable[..., None],
        copy: Callable[[str], None],
        connections: dict[str, str],
        environments: list[str],
        *,
        page_size: int = PAGE,
    ) -> None:
        super().__init__()
        self._store = store
        self._run = run
        self._notify = notify
        self._copy = copy
        self.conn_names = connections
        self._envs = environments
        self.page_size = page_size
        self.page = 0
        self.total = 0
        self.entries: list[HistoryEntry] = []
        self.selected: HistoryEntry | None = None
        self.detail = ""
        self.seq = 0
        self.done_seq = 0
        self._timer: Timer | None = None

    def compose(self) -> ComposeResult:
        paint_cell = cell_painter(self)  # un `str` en una opción se leería como marcado
        conns = [("Todas las conexiones", ALL)] + [
            (paint_cell(n), i) for i, n in self.conn_names.items()
        ]
        envs = [("Todos los ambientes", ALL)] + [(e, e) for e in self._envs]
        outs = [("Todos los resultados", ALL)] + [
            (OUTCOME_LABEL[o][0], o.value) for o in OUTCOME_LABEL
        ]
        with Vertical(id="history-box"):
            yield Label(title_text(self, "history", "Historial"), classes="title", markup=False)
            with Horizontal(id="h-filters"):
                yield Input(placeholder="Buscar en el historial…", id="h-q")
                yield Select(conns, allow_blank=False, value=ALL, id="h-conn")
                yield Select(envs, allow_blank=False, value=ALL, id="h-env")
                yield Select(outs, allow_blank=False, value=ALL, id="h-out")
            yield DataTable(id="h-table", cursor_type="row", zebra_stripes=True)
            yield Static("", id="h-page", markup=False)
            with VerticalScroll(id="h-detail-box"):
                yield Static("Sin selección", id="h-detail", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton(
                    icon_of(self, "prev") or "<", id="h-prev", tooltip="Página anterior"
                )
                yield ActionButton(
                    icon_of(self, "next") or ">", id="h-next", tooltip="Página siguiente"
                )
                yield ActionButton(
                    "Insertar",
                    KEY_ENTER,
                    id="h-insert",
                    variant="primary",
                    tooltip="Insertar en el editor",
                )
                yield ActionButton("Copiar", id="h-copy", tooltip="Copiar sentencia")
                yield ActionButton(
                    "Limpiar", id="h-clear", variant="error", tooltip="Limpiar historial"
                )
                yield ActionButton("Cerrar", KEY_ESC, id="h-close")

    def on_mount(self) -> None:
        table = self.query_one("#h-table", DataTable)
        table.add_columns(
            "Fecha", "Conexión", "Ambiente", "Resultado", "Guardia", "Sentencia", "Filas", "Tiempo"
        )
        self._buttons()
        self.query_one("#h-q", Input).focus()
        self.refresh_results()

    # ----------------------------------------------------------------- búsqueda

    @property
    def idle(self) -> bool:
        return self._timer is None and self.done_seq == self.seq

    def _value(self, ident: str) -> str | None:
        value = self.query_one(ident, Select).value
        return None if value in (ALL, Select.BLANK) else str(value)

    def _filters(self) -> dict[str, Any]:
        text = self.query_one("#h-q", Input).value.strip()
        outcome = self._value("#h-out")
        return {
            "query": text or None,
            "connection_id": self._value("#h-conn"),
            "environment": self._value("#h-env"),
            "outcome": HistoryOutcome(outcome) if outcome else None,
        }

    def schedule(self) -> None:
        if self._timer is not None:
            self._timer.stop()
        self.page = 0
        self._timer = self.set_timer(DEBOUNCE, self.refresh_results)

    def refresh_results(self) -> None:
        self._timer = None
        self.seq += 1
        seq, page, size, filters, store = (
            self.seq,
            self.page,
            self.page_size,
            self._filters(),
            self._store,
        )

        def job() -> tuple[list[HistoryEntry], int]:
            total = store.count(**filters)
            return store.search(**filters, limit=size, offset=page * size), total

        self._run(job, lambda r: self._loaded(seq, r), lambda e: self._failed(seq, e))

    def _loaded(self, seq: int, result: tuple[list[HistoryEntry], int]) -> None:
        if not self.is_attached or seq != self.seq:
            return
        entries, total = result
        self.done_seq = seq
        self.entries, self.total = entries, total
        table = self.query_one("#h-table", DataTable)
        table.clear()
        paint_cell = cell_painter(self)
        for i, e in enumerate(entries):
            table.add_row(
                paint_cell(local_time(e.ts)),
                paint_cell(self.conn_names.get(e.connection_id, e.connection_id)),
                paint_cell(e.environment),
                outcome_text(e.outcome, lambda name: tdb_color(self, name)),
                paint_cell(e.action.value),
                paint_cell(one_line(e.text)),
                paint_cell("-" if e.rows_affected is None else e.rows_affected),
                paint_cell("-" if e.elapsed is None else f"{e.elapsed:.3f} s"),
                key=str(i),
            )
        pages = max(1, -(-total // self.page_size))
        self.query_one("#h-page", Static).update(
            f"Página {self.page + 1}/{pages} | {total} entradas"
            if total
            else "Sin entradas que coincidan"
        )
        self._select(0 if entries else None)
        self._buttons()

    def _failed(self, seq: int, exc: BaseException) -> None:
        if not self.is_attached or seq != self.seq:
            return
        self.done_seq = seq
        self._notify(f"No se pudo leer el historial: {describe_error(exc)}", severity="error")

    def _select(self, index: int | None) -> None:
        self.selected = (
            self.entries[index] if index is not None and index < len(self.entries) else None
        )
        if self.selected is None:
            self.detail = "Sin selección"
        else:
            e = self.selected
            self.detail = detail_text(e, self.conn_names.get(e.connection_id, e.connection_id))
        self.query_one("#h-detail", Static).update(self.detail)
        self._buttons()

    def _buttons(self) -> None:
        pages = max(1, -(-self.total // self.page_size))
        self.query_one("#h-prev", Button).disabled = self.page <= 0
        self.query_one("#h-next", Button).disabled = self.page + 1 >= pages
        for ident in ("#h-insert", "#h-copy"):
            self.query_one(ident, Button).disabled = self.selected is None
        self.query_one("#h-clear", Button).disabled = self.total == 0 and not self.entries

    # ------------------------------------------------------------------- eventos

    @on(Input.Changed, "#h-q")
    def _typed(self) -> None:
        self.schedule()

    @on(Input.Submitted, "#h-q")
    def _submitted(self) -> None:
        if self._timer is not None:
            self._timer.stop()
        self.page = 0
        self.refresh_results()

    @on(Select.Changed)
    def _filter_changed(self) -> None:
        self.schedule()

    @on(DataTable.RowHighlighted, "#h-table")
    def _highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._select(event.cursor_row if self.entries else None)

    @on(DataTable.RowSelected, "#h-table")
    def _row_selected(self, event: DataTable.RowSelected) -> None:
        self._select(event.cursor_row)
        self.insert()

    @on(Button.Pressed, "#h-prev")
    def _prev(self) -> None:
        if self.page > 0:
            self.page -= 1
            self.refresh_results()

    @on(Button.Pressed, "#h-next")
    def _next(self) -> None:
        self.page += 1
        self.refresh_results()

    @on(Button.Pressed, "#h-insert")
    def insert(self) -> None:
        if self.selected is not None:
            self.dismiss(self.selected.text)

    @on(Button.Pressed, "#h-copy")
    def copy(self) -> None:
        if self.selected is not None:
            self._copy(self.selected.text)

    @on(Button.Pressed, "#h-close")
    def _close(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#h-clear")
    def ask_clear(self) -> None:
        self.app.push_screen(
            ChoiceModal(
                "Limpiar historial",
                f"Se borrarán las {self.total} entradas del historial. No se puede deshacer.",
                "Limpiar",
                "Cancelar",
            ),
            self._clear_answer,
        )

    def _clear_answer(self, yes: bool | None) -> None:
        if not yes:
            self._notify("Historial intacto", severity="warning")
            return
        self._run(self._store.clear, self._cleared, self._clear_failed)

    def _cleared(self, n: int) -> None:
        self._notify(f"Historial limpiado: {n} entradas borradas")
        if self.is_attached:
            self.page = 0
            self.refresh_results()

    def _clear_failed(self, exc: BaseException) -> None:
        self._notify(f"No se pudo limpiar el historial: {describe_error(exc)}", severity="error")

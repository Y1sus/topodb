# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Mixin de la app: resalte de la sentencia a ejecutar, marcas en el editor y barra de actividad.
"""Todo sale del estado de la app (sin registro paralelo) y se anima con un temporizador de 100 ms.

El temporizador solo corre mientras haya una tarea o una marca con spinner; cada tick refresca la
barra de estado, las líneas con spinner y los rótulos de pestañas, sin tocar ninguna altura.
"""

from __future__ import annotations

import contextlib
import time
from typing import Any

from rich.text import Text
from tdb_session.api import RunStatus
from textual.css.query import NoMatches

from tdb_tui.activity import Activity, abbreviate, activity_text, export_speed, primary
from tdb_tui.mark_detail import MarkDetailModal
from tdb_tui.marks import RunMarks, fmt_clock, target_of
from tdb_tui.theme import cursor_line_bg, cursor_statement_bg, spinner_frame, statement_bg

TICK = 0.1
TARGET_DELAY = 0.15


FLASH_SECONDS = 1.5


class ExecFeedback:
    """Mezcla para `TdbApp`: requiere `sessions`, `run_state`, `export_state`, `loads`, etc."""

    def init_feedback(self) -> None:
        self.frame = 0
        self._anim: Any = None
        self._seen: dict[str, float] = {}
        self.flashing: set[str] = set()

    # ------------------------------------------------------------------ reloj y tema

    def now(self) -> float:
        return time.perf_counter()

    def spin_glyph(self) -> str:
        return spinner_frame(self.frame, self.icon_mode)  # type: ignore[attr-defined]

    def statement_hex(self) -> str:
        return statement_bg(self.palette).hex6  # type: ignore[attr-defined]

    def statement_colors(self) -> tuple[str, str, str]:
        """(fondo de la sentencia, línea del cursor dentro de ella, línea del cursor normal)."""
        pal = self.palette  # type: ignore[attr-defined]
        return (
            statement_bg(pal).hex6,
            cursor_statement_bg(pal).hex6,
            cursor_line_bg(pal).hex6,
        )

    # ------------------------------------------------------------------ sentencia a ejecutar

    def schedule_target(self, ed: Any) -> None:
        """Reanaliza (sin plan ni historial) 150 ms después del último movimiento o edición."""
        if ed.target_timer is not None:
            ed.target_timer.stop()
        ed.target_timer = self.set_timer(TARGET_DELAY, lambda: self._compute_target(ed))  # type: ignore[attr-defined]

    def _compute_target(self, ed: Any) -> None:
        ed.target_timer = None
        if not ed.is_attached:
            return
        session = self.sessions.get(ed.conn_id) if ed.conn_id else None  # type: ignore[attr-defined]
        if session is None or not ed.text.strip():
            ed.set_target(None)
            self.refresh_bar()
            return
        req = self._request(ed, False)  # type: ignore[attr-defined]
        ed.target_gen += 1
        gen = ed.target_gen

        def ok(statements: Any) -> None:
            if gen != ed.target_gen or ed.text != req.script:
                return
            ed.set_target(target_of(statements, req.script))
            self.refresh_bar()

        def fail(_exc: BaseException) -> None:
            if gen == ed.target_gen:
                ed.set_target(None)
                self.refresh_bar()

        self._bg(  # type: ignore[attr-defined]
            lambda: session.statements(
                req.script, req.scope, start=req.start, end=req.end, cursor=req.cursor
            ),
            ok,
            fail,
            name="highlight",
        )

    # ------------------------------------------------------------------ tareas en curso

    def _first_seen(self, key: str, now: float) -> float:
        return self._seen.setdefault(key, now)

    def activities(self) -> list[Activity]:
        now = self.now()
        items: list[Activity] = []
        run = self.run_state  # type: ignore[attr-defined]
        if run is not None and (run.sink is None or run.sink.kind == "count"):
            kind = "query" if run.sink is None else "count"
            extra = f"ejecutando {run.index}/{run.total}" if run.total > 1 else ""
            items.append(Activity("run", kind, self._run_label(run), run.started, True, extra))
        export = self.export_state  # type: ignore[attr-defined]
        if export is not None:
            speed = export_speed(export.rows, now - export.started)
            label = f"exportando a {export.path.name}"
            items.append(Activity("export", "export", label, export.started, True, speed))
        for cid in sorted(self.connecting):  # type: ignore[attr-defined]
            conn = self.connection(cid)  # type: ignore[attr-defined]
            label = f"conectando a {conn.name if conn else cid}"
            key = f"connect:{cid}"
            items.append(Activity(key, "connect", label, self._first_seen(key, now)))
        for cid in self.loads.busy():  # type: ignore[attr-defined]
            conn = self.connection(cid)  # type: ignore[attr-defined]
            label = f"cargando {conn.name if conn else cid}"
            key = f"tree:{cid}"
            items.append(Activity(key, "tree", label, self._first_seen(key, now)))
        stoppable = run is not None and run.sink is not None and run.sink.kind == "data"
        for tab in self._data_tabs():
            if tab.loading:
                key = f"data:{id(tab)}"
                what = "aplicando cambios en" if tab.applying else "cargando datos de"
                label = f"{what} {tab.title}"
                items.append(
                    Activity(
                        key, "data", label, self._first_seen(key, now), stoppable or tab.applying
                    )
                )
        live = {a.key for a in items}
        for key in [k for k in self._seen if k not in live]:
            del self._seen[key]
        return items

    def _data_tabs(self) -> list[Any]:
        try:
            return list(self.data_panel.tabs)  # type: ignore[attr-defined]
        except NoMatches:
            return []

    def _run_label(self, run: Any) -> str:
        conn = self.connection(run.conn_id)  # type: ignore[attr-defined]
        db = self.database_of(run.conn_id)  # type: ignore[attr-defined]
        where = (conn.name if conn else run.conn_id) + (f"/{db}" if db else "")
        if run.waiting:
            what = "esperando confirmación"
        else:
            what = abbreviate(run.sql) if run.sql else "preparando…"
        return f"{where} · {what}"

    def activity_segment(self, prod: bool = False, max_cells: int | None = None) -> Text:
        """Barra de actividad (vacía sin tareas); sin colores si el fondo es el de producción."""
        info = warn = muted = ""
        if not prod:
            info, warn = self.rich_color("tdb-info"), self.rich_color("tdb-warn")  # type: ignore[attr-defined]
            muted = self.rich_color("tdb-muted")  # type: ignore[attr-defined]
        return activity_text(
            self.activities(),
            self.now(),
            self.spin_glyph(),
            info=info,
            warn=warn,
            muted=muted,
            max_cells=max_cells,
        )

    def with_activity(self, rest: Text, prod: bool = False) -> Text:
        """Antepone la actividad a la barra sin recortar lo crítico (ambiente, SOLO LECTURA)."""
        from tdb_tui.widgets import StatusBar  # noqa: PLC0415

        try:
            width = self.query_one(StatusBar).content_size.width  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            width = 0
        room = (width - rest.cell_len - 3) if width else None
        lead = self.activity_segment(prod, None if room is None else max(room, 6))
        if not lead:
            return rest
        out = Text(no_wrap=True, overflow="ellipsis")
        out.append_text(lead)
        out.append(" | ")
        out.append_text(rest)
        return out

    def refresh_bar(self) -> None:
        """Repinta solo la barra de estado (el tick no toca barra de contexto ni pestañas)."""
        from tdb_tui.widgets import StatusBar  # noqa: PLC0415

        with contextlib.suppress(Exception):
            bar = self.query_one(StatusBar)  # type: ignore[attr-defined]
            text, bg = self.status_text()  # type: ignore[attr-defined]
            bar.show(text, bg, self.badge_text(bg) if bg else None)  # type: ignore[attr-defined]

    # ------------------------------------------------------------------ destello

    def flash_tab(self, key: str) -> None:
        """Resalta un momento la pestaña `key` (`tab-N` de un editor o `data:<id>` de una tabla)."""
        self.flashing.add(key)
        self._paint_flash()

        def end() -> None:
            self.flashing.discard(key)
            self._paint_flash()

        self.set_timer(FLASH_SECONDS, end)  # type: ignore[attr-defined]

    def _paint_flash(self) -> None:
        self.refresh_tabs()  # type: ignore[attr-defined]
        with contextlib.suppress(Exception):
            self.data_panel.render_tabs()  # type: ignore[attr-defined]

    # ------------------------------------------------------------------ animación

    def _editors(self) -> list[Any]:
        from tdb_tui.widgets import SqlEditor  # noqa: PLC0415

        with contextlib.suppress(Exception):
            return list(self.editors.query(SqlEditor))  # type: ignore[attr-defined]
        return []

    def poke(self) -> None:
        """Arranca el temporizador si hay algo que animar (idempotente)."""
        if self._anim is None and self._needs_anim():
            self._anim = self.set_interval(TICK, self.anim_tick)  # type: ignore[attr-defined]

    def _needs_anim(self) -> bool:
        try:
            return bool(self.activities()) or any(ed.marks.animated for ed in self._editors())
        except Exception:  # noqa: BLE001  (la app aún no está montada)
            return False

    def stop_anim(self) -> None:
        if self._anim is not None:
            self._anim.stop()
            self._anim = None

    def anim_tick(self) -> None:
        """Un paso de animación: spinner, tiempos en vivo y rótulos; nunca cambia alturas."""
        items = self.activities()
        animated = [ed for ed in self._editors() if ed.marks.animated]
        self.sync_run_button()  # type: ignore[attr-defined]
        if not items and not animated:
            self.stop_anim()
            self.refresh_status()  # type: ignore[attr-defined]
            self._paint_busy([])
            return
        self.frame += 1
        self.refresh_bar()
        for ed in animated:
            ed.tick()
        self.refresh_tabs()  # type: ignore[attr-defined]
        self._paint_busy(items)

    def _paint_busy(self, items: list[Activity]) -> None:
        """Línea de resultados («Ejecutando… 0:07») y pestañas de datos con spinner."""
        now = self.now()
        lead = primary(items)
        text: Text | None = None
        if lead is not None and lead.kind in ("query", "export"):
            what = "Ejecutando…" if lead.kind == "query" else f"Exportando… {lead.extra}"
            text = Text(f"{self.spin_glyph()} {what} {fmt_clock(now - lead.t0)}", no_wrap=True)
        with contextlib.suppress(Exception):
            self.results.set_busy(text)  # type: ignore[attr-defined]
            panel = self.data_panel  # type: ignore[attr-defined]
            busy = {i for i, t in enumerate(self._data_tabs()) if t.loading}
            panel.set_busy(busy, self.spin_glyph() if busy else "")

    # ------------------------------------------------------------------ marcas de la ejecución

    def marks_waiting(self, run: Any, plan: Any) -> None:
        """⚠ «esperando confirmación» antes de abrir el modal (nada se ha enviado)."""
        run.waiting = True
        if run.marks is not None:
            run.marks.show_plan(plan.statements, plan.decision.decisions)
            self._repaint(run)
        self.refresh_bar()

    def marks_ready(self, run: Any, plan: Any) -> None:
        """Plan aceptado y a punto de enviarse: todas las sentencias quedan en cola (●)."""
        run.waiting = False
        marks: RunMarks | None = run.marks
        if marks is None:
            return
        if marks.marks:
            marks.confirmed()
        else:
            marks.show_plan(plan.statements)
        self._repaint(run)

    def marks_flow_outcome(self, run: Any, result: Any) -> None:
        """Marcas de lo que no llegó a enviarse: bloqueo, confirmación declinada o rechazo."""
        marks: RunMarks | None = run.marks
        run.waiting = False
        if marks is None:
            return
        out = result.outcome.value
        plan = result.plan
        if out == "started":
            return
        if out == "blocked" and plan is not None:
            marks.show_plan(plan.statements, plan.decision.decisions)
            marks.blocked(result.reasons)
        elif out == "cancelled" and marks.marks:
            marks.declined()
        else:
            marks.dismiss()
        self._repaint(run)

    def marks_event(self, run: Any, ev: Any) -> None:
        """Eventos de la sesión (StatementStarted/Finished, RunFinished) a estados de marca."""
        marks: RunMarks | None = run.marks
        if marks is None:
            return
        name = type(ev).__name__
        if name == "StatementStarted":
            marks.started(ev.index, self.now())
        elif name == "StatementFinished":
            marks.finished(ev.index, ev.report, run.cancel_requested, self._where(run.conn_id))
        elif name == "RunFinished":
            cancelled = ev.status is RunStatus.CANCELLED
            marks.run_finished(cancelled, run.error or ev.message)
            self._notify_server_warnings(ev)
        else:
            return
        self._repaint(run)

    def _where(self, conn_id: str) -> str:
        conn = self.connection(conn_id)  # type: ignore[attr-defined]
        db = self.database_of(conn_id)  # type: ignore[attr-defined]
        return (conn.name if conn else conn_id) + (f" / {db}" if db else "")

    def _notify_server_warnings(self, ev: Any) -> None:
        """Un solo aviso por ejecución con el conteo de advertencias del servidor."""
        reports = [r for r in getattr(ev, "reports", ()) if getattr(r, "warnings", ())]
        total = sum(len(r.warnings) for r in reports)
        if total:
            self.notify(  # type: ignore[attr-defined]
                f"{total} advertencia(s) del servidor en {len(reports)} sentencia(s): "
                f"{reports[0].warnings[0]}",
                severity="warning",
            )

    # ------------------------------------------------------------------ saltar y detalle

    def _mark_editor(self) -> Any:
        from tdb_tui.widgets import SqlEditor  # noqa: PLC0415

        focused = self.focused  # type: ignore[attr-defined]
        return focused if isinstance(focused, SqlEditor) else None

    def _jump_mark(self, step: int) -> None:
        ed = self._mark_editor()
        if ed is None:
            return
        mark = ed.marks.jump(ed.cursor_location[0], step)
        if mark is None:
            self.notify("No hay sentencias con ✗ o ⚠", routine=True)  # type: ignore[attr-defined]
            return
        ed.move_cursor((mark.row, 0), center=True)

    def action_next_mark(self) -> None:
        self._jump_mark(1)

    def action_prev_mark(self) -> None:
        self._jump_mark(-1)

    def action_mark_detail(self) -> None:
        ed = self._mark_editor()
        if ed is None:
            return
        row = ed.cursor_location[0]
        found = ed.marks.on_row(row)
        if not found:
            self.notify("La línea no tiene marca de ejecución", severity="warning")  # type: ignore[attr-defined]
            return
        one = len(found) == 1
        title = f"Marca de la línea {found[0].row + 1}" if one else f"Marcas de la línea {row + 1}"
        lines = ed.marks.detail_lines(found, self.now())
        self.push_screen(MarkDetailModal(title, lines, self.copy_to_clipboard))  # type: ignore[attr-defined]

    def _repaint(self, run: Any) -> None:
        ed = run.owner
        if ed is not None and ed.is_attached:
            ed.refresh()

    def clear_marks(self, conn_id: str) -> None:
        """Cambió la conexión o la base activa: las marcas ya terminadas dejan de ser ciertas."""
        for ed in self._editors():
            if ed.conn_id == conn_id and ed.marks.marks:
                ed.marks.clear(terminal_only=True)
                ed.refresh()

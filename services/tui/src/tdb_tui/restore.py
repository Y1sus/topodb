# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Recordar el estado al cerrar y reabrir (P3): captura, guardado con retardo y restauración.
"""Mixin de `TdbApp` que guarda y restaura `session.toml` (árbol, consolas y pestañas de datos).

Nada se conecta solo: las consolas y tablas restauradas quedan «desconectadas» y la conexión se
abre al usarlas (`after_connect`). El guardado es por sondeo: cada `STATE_POLL` s se compara la
captura con la última guardada y se escribe cuando lleva `STATE_DELAY` s sin cambiar (y al salir).
El texto de las consolas de producción y sus marcas de ejecución (con los mensajes del servidor,
en claro) no se guardan ni se reponen salvo `restore_production_text = true`; los avisos surgidos
con producción de por medio y los cambios pendientes de producción no se guardan nunca.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
import time
from collections.abc import Callable
from typing import Any

from tdb_contracts import Connection
from textual.css.query import NoMatches
from textual.widgets import TabPane

from tdb_tui.data_model import TableTab
from tdb_tui.flow import describe_error
from tdb_tui.marks import IN_FLIGHT, Mark, MarkState, fingerprint
from tdb_tui.model import is_mongo, is_production
from tdb_tui.notifications import CAP, SEVERITIES, Notice
from tdb_tui.pending_state import dump_pending, restore_pending
from tdb_tui.session_state import (
    MAX_MARKS,
    MAX_TEXT,
    SESSION_FILE,
    ConsoleState,
    DataTabState,
    SavedMark,
    SavedNotice,
    SessionState,
    forget_state,
    load_state,
    save_state,
)
from tdb_tui.widgets import SqlEditor


def saved_marks(ed: SqlEditor) -> tuple[SavedMark, ...]:
    """Las marcas ya terminadas de una consola, listas para guardar."""
    return tuple(
        SavedMark(
            m.start,
            m.end,
            m.fp,
            m.state.value,
            m.detail[:MAX_TEXT],
            m.message[:MAX_TEXT],
            tuple(w[:MAX_TEXT] for w in m.warnings),
            m.rows_affected,
            m.where,
        )
        for m in ed.sync_marks().marks[-MAX_MARKS:]
        if m.terminal
    )


def restore_marks(ed: SqlEditor, saved: tuple[SavedMark, ...]) -> None:
    """Repone las marcas cuyo texto sigue igual; sin tiempos."""
    if not saved:
        return
    board = ed.sync_marks()
    states = {s.value: s for s in MarkState if s not in IN_FLIGHT}
    for m in saved:
        state = states.get(m.state)
        if state is None or not 0 <= m.start < m.end <= len(board.text):
            continue
        if fingerprint(board.text, m.start, m.end) != m.fp:
            continue
        board.marks.append(
            Mark(
                m.start,
                m.end,
                state,
                m.fp,
                detail=m.detail,
                message=m.message,
                warnings=m.warnings,
                rows_affected=m.rows,
                where=m.where,
            )
        )
    board.touch()
    ed.refresh()


class SessionRestore:
    STATE_DELAY = 2.0
    STATE_POLL = 0.5

    def init_restore(self) -> None:
        self.session_path = self.state_dir / SESSION_FILE  # type: ignore[attr-defined]
        self.state_delay = self.STATE_DELAY
        self.state_poll = self.STATE_POLL
        self.restore_db: dict[str, str] = {}
        self.connect_waiters: dict[str, list[Callable[[], None]]] = {}
        self.state_off = False
        self.state_saved: SessionState | None = None
        self.state_writes = 0
        self._state_seen: SessionState | None = None
        self._state_changed = 0.0
        self._hup_loop: asyncio.AbstractEventLoop | None = None

    # ------------------------------------------------------------- captura

    def capture_state(self) -> SessionState | None:
        """Estado actual para guardar; `None` si la configuración está rota (no hay con qué
        comparar conexiones y se perdería lo guardado)."""
        if self.config_error is not None:  # type: ignore[attr-defined]
            return None
        known = {c.id for c in self.config.connections}  # type: ignore[attr-defined]
        expanded, selected = self.ctree.state_paths()  # type: ignore[attr-defined]

        def alive(path: tuple[str, ...]) -> bool:
            return all(p[5:] in known for p in path if p.startswith("conn:"))

        keep_text = self.theme_state.restore_production_text  # type: ignore[attr-defined]
        consoles: list[ConsoleState] = []
        active = 0
        editors = self.editors  # type: ignore[attr-defined]
        for pane in editors.query(TabPane):
            found = pane.query(SqlEditor)
            ed = found.first() if found else None
            if ed is None:
                continue
            conn = self.connection(ed.conn_id)  # type: ignore[attr-defined]
            if ed.conn_id and conn is None:
                continue
            if pane.id == editors.active:
                active = len(consoles)
            env, policy = self._env_of(conn)  # type: ignore[attr-defined]
            secret = conn is not None and is_production(env, policy) and not keep_text
            row, col = (0, 0) if secret else ed.cursor_location
            consoles.append(
                ConsoleState(
                    ed.conn_id,
                    "" if secret else ed.text,
                    row,
                    col,
                    self.console_database(ed) if conn else None,  # type: ignore[attr-defined]
                    () if secret else saved_marks(ed),
                )
            )
        panel = self.data_panel  # type: ignore[attr-defined]
        tabs = [
            DataTabState(
                t.conn_id,
                t.table,
                t.database,
                t.is_view,
                t.where,
                t.order_by,
                t.page,
                t.page_size,
                self._pending_of(t),
            )
            for t in panel.tabs
            if self.connection(t.conn_id) is not None  # type: ignore[attr-defined]
        ]
        return SessionState(
            expanded=tuple(p for p in expanded if alive(p)),
            has_tree=True,
            selected=selected if selected is not None and alive(selected) else None,
            consoles=tuple(consoles),
            active_console=active,
            data_tabs=tuple(tabs),
            active_data=min(panel.active, max(len(tabs) - 1, 0)),
            data_visible=bool(panel.display),
            notices=tuple(
                SavedNotice(n.message[:MAX_TEXT], n.severity, n.title, n.at, n.conn)
                for n in self.notifications_log  # type: ignore[attr-defined]
                if not n.private
            ),
        )

    def _pending_of(self, tab: TableTab) -> str:
        """Pendientes del grid a guardar: nunca en producción; sin cargar, los ya guardados."""
        env, policy = self._env_of(self.connection(tab.conn_id))  # type: ignore[attr-defined]
        if is_production(env, policy):
            return ""
        if tab.stub or not tab.loaded:
            return tab.restored_pending
        if tab.edits.empty:
            return ""
        return dump_pending(tab.edits, tab.edit_state()[0], [c.name for c in tab.columns], tab.rows)

    def unsaved_pending(self) -> list[TableTab]:
        """Pestañas con cambios pendientes que NO quedarán en `session.toml` al salir."""
        off = (
            self.state_off
            or self.config_error is not None  # type: ignore[attr-defined]
            or not self.theme_state.restore  # type: ignore[attr-defined]
        )
        return [
            t
            for t in self.data_panel.tabs  # type: ignore[attr-defined]
            if (not t.edits.empty or t.restored_pending)
            and (off or self.connection(t.conn_id) is None or not self._pending_of(t))  # type: ignore[attr-defined]
        ]

    def reapply_pending(self, tab: TableTab) -> None:
        """Tras cargar la página de una pestaña restaurada: reaplica lo guardado y avisa."""
        raw, tab.restored_pending = tab.restored_pending, ""
        if not raw or not tab.edits.empty:
            return
        key, reason = tab.edit_state()
        buf, dropped = (
            restore_pending(raw, key, [c.name for c in tab.columns], tab.rows)
            if not reason
            else (tab.edits, -1)
        )
        if buf.count:
            tab.edits.updates.update(buf.updates)
            tab.edits.deletes.update(buf.deletes)
            tab.edits.inserts.extend(buf.inserts)
            n = buf.count
            word = "cambio pendiente recuperado" if n == 1 else "cambios pendientes recuperados"
            self.notify(f"{n} {word} en {tab.title}")  # type: ignore[attr-defined]
        if dropped:
            why = reason or "la fila ya no existe o el valor original cambió"
            self.notify(  # type: ignore[attr-defined]
                f"Se descartaron cambios pendientes de {tab.title}: {why}",
                severity="warning",
                timeout=10,
            )

    # ------------------------------------------------------------- guardado

    def start_state_timer(self) -> None:
        self.set_interval(self.state_poll, self._state_tick)  # type: ignore[attr-defined]
        if getattr(self, "is_headless", True):
            return
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError, AttributeError):
            loop = asyncio.get_running_loop()
            loop.add_signal_handler(signal.SIGHUP, self.on_hangup)
            self._hup_loop = loop

    def stop_state_timer(self) -> None:
        loop, self._hup_loop = self._hup_loop, None
        if loop is not None:
            with contextlib.suppress(Exception):
                loop.remove_signal_handler(signal.SIGHUP)

    def on_hangup(self) -> None:
        """Cierre de la terminal (SIGHUP): guarda y sale por la ruta normal."""
        self.save_state_now()
        self.exit()  # type: ignore[attr-defined]

    def _state_tick(self) -> None:
        if self.state_off or self._quitting or not self.theme_state.restore:  # type: ignore[attr-defined]
            return
        try:
            snap = self.capture_state()
        except Exception:  # noqa: BLE001  (la pantalla se está desmontando)
            return
        if snap is None:
            return
        if self.state_saved is None:  # primera pasada: lo que se ve es el punto de partida
            self.state_saved = self._state_seen = snap
            return
        now = time.monotonic()
        if snap != self._state_seen:
            self._state_seen, self._state_changed = snap, now
        if snap != self.state_saved and now - self._state_changed >= self.state_delay:
            self._write_state(snap)

    def save_state_now(self) -> None:
        """Al salir: guarda si hubo cambios desde la última escritura (o desde el arranque)."""
        if self.state_off or self.state_saved is None or not self.theme_state.restore:  # type: ignore[attr-defined]
            return
        try:
            snap = self.capture_state()
        except Exception:  # noqa: BLE001
            return
        if snap is not None and snap != self.state_saved:
            self._write_state(snap)

    def _write_state(self, snap: SessionState) -> None:
        self.state_saved = snap
        self.state_writes += 1
        if (error := save_state(self.session_path, snap)) is not None:
            self.notify(error, severity="warning", timeout=10)  # type: ignore[attr-defined]

    def save_console_state(self, ed: SqlEditor) -> tuple[bool, str]:
        """`:w` del modo vim: escribe `session.toml` ya; (texto de `ed` guardado, mensaje)."""
        if self.state_off or not self.theme_state.restore:  # type: ignore[attr-defined]
            return False, "No se guardó: el estado de la sesión está desactivado"
        snap = self.capture_state()
        if snap is None:
            return False, "No se guardó: la configuración es inválida"
        if (error := save_state(self.session_path, snap)) is not None:
            return False, error
        self.state_saved = self._state_seen = snap
        self.state_writes += 1
        conn = self.connection(ed.conn_id)  # type: ignore[attr-defined]
        if ed.conn_id and conn is None:
            return False, "No se guardó esta consola: su conexión ya no existe"
        env, policy = self._env_of(conn)  # type: ignore[attr-defined]
        keep = self.theme_state.restore_production_text  # type: ignore[attr-defined]
        if conn is not None and is_production(env, policy) and not keep:
            return False, "El texto de una consola de producción no se guarda"
        return True, "Consola guardada en session.toml"

    def action_forget_state(self) -> None:
        self.state_off = True
        if (error := forget_state(self.session_path)) is not None:
            self.notify(error, severity="warning", timeout=10)  # type: ignore[attr-defined]
            return
        self.notify(  # type: ignore[attr-defined]
            "Estado guardado olvidado: esta sesión ya no se guardará", severity="warning"
        )

    # ----------------------------------------------------------- restauración

    async def restore_state(self) -> None:
        if not self.theme_state.restore:  # type: ignore[attr-defined]
            self.state_off = True
            return
        if self.config_error is not None:  # type: ignore[attr-defined]
            self.state_off = True
            return
        state, error = load_state(self.session_path)
        if error:
            self.notify(  # type: ignore[attr-defined]
                f"Estado guardado ilegible, se abre limpio: {error}", severity="warning", timeout=10
            )
            return
        if state.empty:
            return
        skipped = 0
        if state.has_tree:
            known = {c.id for c in self.config.connections}  # type: ignore[attr-defined]
            self.ctree.restore_state(  # type: ignore[attr-defined]
                [
                    p
                    for p in state.expanded
                    if all(s[5:] in known for s in p if s.startswith("conn:"))
                ],
                state.selected,
            )
        self._restore_notices(state)
        n_consoles, lost = await self._restore_consoles(state)
        n_tabs, lost_tabs = self._restore_data(state)
        skipped = lost + lost_tabs
        self.refresh_status()  # type: ignore[attr-defined]
        if n_consoles or n_tabs:
            self.notify(  # type: ignore[attr-defined]
                f"Sesión restaurada: {n_consoles} consola(s), {n_tabs} tabla(s), sin conectar",
                routine=True,
            )
        if skipped:
            self.notify(  # type: ignore[attr-defined]
                f"Se omitieron {skipped} elemento(s) de conexiones que ya no existen",
                severity="warning",
                timeout=10,
            )

    def touches_production(self, conn: Connection | None) -> bool:
        """Hay producción de por medio (activa, abierta o abriéndose); ante la duda, sí."""
        try:
            ids = set(self.sessions) | set(self.connecting)  # type: ignore[attr-defined]
            if conn is not None:
                ids.add(conn.id)
            if (ed := self.active_editor()) is not None and ed.conn_id:  # type: ignore[attr-defined]
                ids.add(ed.conn_id)
            return any(
                found is not None and is_production(*self._env_of(found))  # type: ignore[attr-defined]
                for found in map(self.connection, ids)  # type: ignore[attr-defined]
            )
        except NoMatches:
            return False  # la pantalla aún no está montada: no hay nada abierto
        except Exception:  # noqa: BLE001
            return True

    def _restore_notices(self, state: SessionState) -> None:
        """Los avisos de la vez anterior vuelven al centro como leídos, antes de los nuevos."""
        old = [
            Notice(n.message, n.severity, n.title, n.at, n.conn, read=True)
            for n in state.notices
            if n.severity in SEVERITIES
        ]
        log = self.notifications_log  # type: ignore[attr-defined]
        log[:0] = old[-max(CAP - len(log), 0) :] if len(log) < CAP else []

    async def _restore_consoles(self, state: SessionState) -> tuple[int, int]:
        items: list[tuple[int, ConsoleState]] = []
        lost = 0
        for i, c in enumerate(state.consoles):
            if c.conn and self.connection(c.conn) is None:  # type: ignore[attr-defined]
                lost += 1
            else:
                items.append((i, c))
        if not items:
            return 0, lost
        for n, (_, c) in enumerate(items):
            if n == 0:
                ed = self.active_editor()  # type: ignore[attr-defined]
                self._fill_console(ed, c)
            else:
                self._tab_seq += 1  # type: ignore[attr-defined]
                num = self._tab_seq  # type: ignore[attr-defined]
                ed = SqlEditor(c.text, c.conn, id=f"ed-{num}")
                await self.editors.add_pane(  # type: ignore[attr-defined]
                    TabPane(f"Consulta {num}", ed, id=f"tab-{num}")
                )
                self._fill_console(ed, c)
        pick = next((n for n, (i, _) in enumerate(items) if i == state.active_console), 0)
        tabs = list(self.editors.query(TabPane))  # type: ignore[attr-defined]
        self.editors.active = tabs[pick].id  # type: ignore[attr-defined]
        for _, c in sorted(items, key=lambda it: it[0] == state.active_console):
            if c.conn and c.database:
                self.restore_db[c.conn] = c.database
                self.current_db[c.conn] = c.database  # type: ignore[attr-defined]
        self.focus_home()  # type: ignore[attr-defined]
        return len(items), lost

    def _fill_console(self, ed: SqlEditor | None, c: ConsoleState) -> None:
        if ed is None:
            return
        conn = self.connection(c.conn)  # type: ignore[attr-defined]
        ed.conn_id = c.conn
        ed.database = c.database
        ed.set_engine(conn.engine if conn else None)
        if ed.text != c.text:
            ed.load_text(c.text)
        ed.mark_saved()
        keep = self.theme_state.restore_production_text  # type: ignore[attr-defined]
        if keep or conn is None or not is_production(*self._env_of(conn)):  # type: ignore[attr-defined]
            restore_marks(ed, c.marks)
        doc = ed.document
        row = min(c.row, max(doc.line_count - 1, 0))
        ed.move_cursor((row, min(c.col, len(doc.get_line(row)))))

    def _restore_data(self, state: SessionState) -> tuple[int, int]:
        panel = self.data_panel  # type: ignore[attr-defined]
        lost = 0
        for t in state.data_tabs:
            conn = self.connection(t.conn)  # type: ignore[attr-defined]
            if conn is None:
                lost += 1
                continue
            _, policy = self._env_of(conn)  # type: ignore[attr-defined]
            panel.tabs.append(
                TableTab(
                    t.conn,
                    t.database,
                    t.table,
                    conn.name,
                    t.is_view,
                    where=t.where,
                    order_by=t.order_by,
                    page=t.page,
                    page_size=t.page_size,
                    read_only=bool(policy and policy.read_only),
                    mongo=is_mongo(conn.engine),
                    stub=True,
                    restored_pending=""
                    if is_production(*self._env_of(conn))  # type: ignore[attr-defined]
                    else t.pending,
                )
            )
        if not panel.tabs:
            return 0, lost
        panel.active = min(state.active_data, len(panel.tabs) - 1)
        panel.render_current()
        if state.data_visible:
            self._show_data_panel()  # type: ignore[attr-defined]
        return len(panel.tabs), lost

    # ------------------------------------------------------------- conexión

    def after_connect(self, conn_id: str, fn: Callable[[], None]) -> None:
        """Ejecuta `fn` al conectar `conn_id` (la abre si hace falta); si falla, se descarta."""
        self.connect_waiters.setdefault(conn_id, []).append(fn)
        if conn_id not in self.connecting:  # type: ignore[attr-defined]
            self.connect(conn_id)  # type: ignore[attr-defined]
            if conn_id not in self.connecting and conn_id not in self.sessions:  # type: ignore[attr-defined]
                self.connect_waiters.pop(conn_id, None)

    def connect_done(self, conn_id: str, ok: bool) -> None:
        waiters = self.connect_waiters.pop(conn_id, [])
        if ok:
            for fn in waiters:
                fn()

    def apply_saved_database(self, conn_id: str, session: Any) -> None:
        """Tras conectar: la base recordada se aplica con `use_database`; si falla, aviso."""
        db = self.restore_db.pop(conn_id, None)
        if not db or db == getattr(session, "database", None):
            return

        def ok(_: Any) -> None:
            self.current_db[conn_id] = db  # type: ignore[attr-defined]
            self.refresh_status()  # type: ignore[attr-defined]

        def fail(exc: BaseException) -> None:
            self.current_db.pop(conn_id, None)  # type: ignore[attr-defined]
            self.refresh_status()  # type: ignore[attr-defined]
            self.notify(  # type: ignore[attr-defined]
                f"La base guardada «{db}» no se pudo usar ({describe_error(exc)}): "
                "se queda la base por defecto",
                severity="warning",
                timeout=10,
            )

        self.loads.submit(conn_id, ("restore-db", db), lambda: session.use_database(db), ok, fail)  # type: ignore[attr-defined]

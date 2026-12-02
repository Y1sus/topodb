# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Aplicación Textual de tdb: árbol, editores, resultados, ejecución guardada y paleta.
from __future__ import annotations

import asyncio
import contextlib
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from rich.text import Text
from tdb_config import Config, ConfigError, config_dir, folder_tree, load_dir
from tdb_contracts import Connection, Engine, Environment, Policy, QueryResult
from tdb_export import ExportError, export_pages
from tdb_history import HistoryStore, default_path
from tdb_schemadiff import SchemaDiffError, diff_snapshots, render_text, summarize
from tdb_session.api import (
    ConnectCancelled,
    DatabaseChanged,
    ExportFinished,
    ExportFormat,
    ExportProgress,
    HistoryFailed,
    OnFailure,
    PasswordAnswer,
    PasswordCancelled,
    RunFinished,
    RunStatus,
    Scope,
    SecretNotSaved,
    SecretSaved,
    Session,
    SessionEvent,
    SessionState,
    StateChanged,
    StatementFinished,
    StatementStarted,
    StoredPasswordRejected,
    TunnelEvent,
)
from textual import events
from textual.app import App, ComposeResult, SystemCommand
from textual.containers import Vertical
from textual.css.query import NoMatches
from textual.filter import LineFilter
from textual.message import Message
from textual.notifications import Notification, Notify
from textual.screen import Screen
from textual.timer import Timer
from textual.widgets import Static, TabbedContent, TabPane, Tree
from textual.widgets._tabbed_content import ContentTab
from textual.widgets._tabs import Tabs, Underline
from textual.widgets._toast import ToastRack

from tdb_tui import notifications as notes
from tdb_tui import toasts
from tdb_tui.autocomplete import CompletionController, CompletionPopup
from tdb_tui.clipboard import Clipboard
from tdb_tui.conn_ops import ConnOps
from tdb_tui.console_db import ConsoleDatabase, use_if_needed
from tdb_tui.context_bar import BarInfo, ContextBar
from tdb_tui.data_model import DEFAULT_PAGE_SIZE
from tdb_tui.data_panel import DataPanel
from tdb_tui.diff_screen import SUMMARY_LABEL, SchemaDiffScreen, SchemaPickModal
from tdb_tui.exec_feedback import ExecFeedback
from tdb_tui.explain import (
    EXPLAINABLE,
    explain_text,
    first_word,
    mongo_explain,
    pick_statement,
)
from tdb_tui.export_screen import ExportAllModal, ExportChoice
from tdb_tui.files import slug, stamp, unique_path, write_text_unique
from tdb_tui.flow import FlowResult, Gate, GateKind, Outcome, Request, describe_error, run_flow
from tdb_tui.grid_copy import LABELS, GridCopy
from tdb_tui.history_screen import PAGE as HISTORY_PAGE
from tdb_tui.history_screen import HistoryScreen
from tdb_tui.keymap import (
    DATA_ACTIONS,
    EDIT_ACTIONS,
    KEYMAP,
    SELECT_ACTIONS,
    TABLE_ACTIONS,
    Loader,
    make_bindings,
    read_keymap_file,
)
from tdb_tui.layout import (
    KIND_DATA,
    KIND_RESULTS,
    KIND_SIDE,
    LAYOUT_FILE,
    LeftColumn,
    MainRow,
    PaneLayout,
    Splitter,
    WorkRow,
    focus_skipping_bars,
)
from tdb_tui.layout import (
    state_dir as default_state_dir,
)
from tdb_tui.load_queue import LoadQueue
from tdb_tui.marks import RunMarks
from tdb_tui.menu import (
    ContextMenu,
    MenuItem,
    editor_items,
    flatten,
    hide_tree_items,
    results_items,
    tree_items,
)
from tdb_tui.model import (
    env_color,
    is_mongo,
    is_production,
    select_100,
    tab_title,
)
from tdb_tui.notifications import Notice
from tdb_tui.notifications_screen import NotificationsScreen
from tdb_tui.output_filter import CONTROL_FILTER
from tdb_tui.panel_focus import PanelFocus
from tdb_tui.restore import SessionRestore
from tdb_tui.runlog import finished_entry, masked, started_entry
from tdb_tui.schema_tree import TreeFilter, TreeSearchBar
from tdb_tui.screens import (
    BlockedModal,
    ChoiceModal,
    ConfirmRunModal,
    HelpModal,
    PasswordModal,
)
from tdb_tui.sidebar import Sidebar, SideRail
from tdb_tui.styles import APP_CSS
from tdb_tui.tab_label import TabInfo, engine_tag, tab_label
from tdb_tui.table_actions import RunSink, TableActions, only_select
from tdb_tui.table_edits import TableEdits
from tdb_tui.theme import (
    DEFAULT_THEME,
    Palette,
    ThemeState,
    badge_text,
    canonical_theme,
    env_badge,
    env_role,
    env_text,
    icon,
    palette_of,
    persist_theme,
    read_theme_file,
    tdb_variables,
)
from tdb_tui.theme_screen import ThemeModal
from tdb_tui.ui import muted as muted_style
from tdb_tui.vim_actions import VimActions
from tdb_tui.vim_footer import StatusFooter
from tdb_tui.widgets import (
    ConnectionTree,
    NodeData,
    ResultsPanel,
    SqlEditor,
    StatusBar,
)

PAGE_SIZE = 200
TICK = 0.1
RUN_LABEL = {
    RunStatus.COMPLETED: "completada",
    RunStatus.FAILED: "con errores",
    RunStatus.CANCELLED: "cancelada",
}
GLOBAL_ACTIONS = tuple(
    a for a in KEYMAP if a not in TABLE_ACTIONS + DATA_ACTIONS + EDIT_ACTIONS + SELECT_ACTIONS
)
FAIL_LABEL = {
    OnFailure.STOP: "parar",
    OnFailure.CONTINUE: "continuar",
    OnFailure.ROLLBACK: "rollback",
}
TUNNEL_BAD = ("error", "fail", "lost", "down", "closed")


class ResolveError(Exception):
    pass


NO_DIFF_MONGO = "Comparar esquemas no aplica a MongoDB"


class SessionEventMsg(Message):
    def __init__(self, conn_id: str, event: SessionEvent, at: datetime | None = None) -> None:
        super().__init__()
        self.conn_id = conn_id
        self.event = event
        self.at = at or datetime.now()  # hora de emisión, no de cuando la atiende la interfaz


@dataclass
class RunState:
    conn_id: str
    started: float = field(default_factory=time.perf_counter)
    handle: Any = None
    index: int = 0
    total: int = 0
    lines: int = 0
    last_cursor: Any = None
    cursor_stmt: int = 0
    cursor_sql: str = ""
    cancel_requested: bool = False
    finished: bool = False
    failures: int = 0
    dirty: bool = True
    sink: RunSink | None = None
    error: str = ""
    owner: SqlEditor | None = None
    marks: RunMarks | None = None
    sql: str = ""
    waiting: bool = False
    shown_sql: str = ""  # la sentencia en curso sin contraseñas, para el registro
    secret: bool = False


@dataclass
class ExportState:
    conn_id: str
    path: Path
    fmt: str
    started: float = field(default_factory=time.perf_counter)
    handle: Any = None
    rows: int = 0
    cancel_requested: bool = False
    finished: bool = False


_DEFAULT: Any = object()


def default_factory() -> Callable[..., Session] | None:
    try:
        from tdb_session import open_session  # noqa: PLC0415
    except ImportError:
        return None
    return open_session


def default_loader(directory: Path) -> tuple[Config, dict[str, Policy]]:
    return load_dir(directory)


class TdbApp(
    ConnOps,
    ConsoleDatabase,
    ExecFeedback,
    GridCopy,
    TableActions,
    TableEdits,
    SessionRestore,
    PanelFocus,
    VimActions,
    App,
):
    TITLE = "topodb"
    ENABLE_COMMAND_PALETTE = True
    BINDINGS = make_bindings(GLOBAL_ACTIONS)
    CSS = APP_CSS

    def __init__(
        self,
        *,
        config_path: Path | None = None,
        session_factory: Callable[..., Session] | None = None,
        config_loader: Callable[[Path], tuple[Config, dict[str, Policy]]] = default_loader,
        clipboard: Clipboard | None = None,
        export_dir: Path | None = None,
        secrets: Any = None,
        keymap_loader: Loader | None = None,
        page_size: int = PAGE_SIZE,
        history_store: Any = _DEFAULT,
        forget_password: Callable[[Connection], Any] | None = None,
        store_password: Callable[[str, str], Any] | None = None,
        connection_tester: Callable[..., Any] | None = None,
        theme_env: Mapping[str, str] | None = None,
        state_dir: Path | None = None,
    ) -> None:
        self._tdb_cache: dict[str, dict[str, str]] = {}
        self._palette_cache: dict[str, Palette] = {}
        super().__init__()
        self._theme_env = os.environ if theme_env is None else theme_env
        self.theme_state = ThemeState()
        self.icon_mode = "unicode"
        for builtin in list(self.available_themes.values()):
            self.register_theme(canonical_theme(builtin))
        self.theme = DEFAULT_THEME
        self._history_opt = history_store
        self._forget = forget_password
        self.init_conn_ops(store_password, connection_tester)
        self.history_store: HistoryStore | None = None
        self.export_state: ExportState | None = None
        self.completion: CompletionController | None = None
        self._history_reason = ""
        self.history_page_size = HISTORY_PAGE
        self.config_path = config_path or config_dir(os.environ, Path.home())
        self._factory = session_factory
        self._loader = config_loader
        self._clip = clipboard or Clipboard()
        self.export_dir = export_dir or (Path.home() / "tdb-exports")
        self._secrets = secrets
        self._keymap_loader = keymap_loader
        self.keymap: dict[str, tuple[str, ...]] = dict(KEYMAP)
        self.keymap_error: str | None = None
        self.page_size = page_size
        self.notifications_log: list[Notice] = []
        self._badge_width = 0
        self.config = Config()
        self.policies: dict[str, Policy] = {}
        self.config_error: ConfigError | OSError | None = None
        self.sessions: dict[str, Session] = {}
        self.connecting: set[str] = set()
        self.current_conn: str | None = None
        self.on_failure = OnFailure.STOP
        self.run_state: RunState | None = None
        self.wall_clock: Callable[[], datetime] = datetime.now
        self.last_elapsed: float | None = None
        self.statement_highlight = (
            False  # solo el foco en la línea; la sentencia se resalta si se pide
        )
        self.last_rows: int | None = None
        self.last_status: str = ""
        self.last_message_run = False
        self._tab_seq = 0
        self._timer: Timer | None = None
        self._flush_timer: Timer | None = None
        self._to_close: list[Any] = []
        self._closing_cursors = False
        self._fetching = False
        self._lost_prompt: set[str] = set()
        self._futures: set[asyncio.Future] = set()
        self._quitting = False
        self.current_db: dict[str, str | None] = {}  # None: la sesión no pudo saberla
        self.data_page_size = DEFAULT_PAGE_SIZE
        self.state_dir = state_dir if state_dir is not None else default_state_dir()
        self.pane_layout = PaneLayout(self, self.state_dir / LAYOUT_FILE)
        self.loads = LoadQueue(
            lambda fn, ok, err: (self._bg(fn, ok, err, name="meta"), self.poke()),
            lambda delay, cb: self.set_timer(delay, cb),
        )
        self._tab_sig: dict[str, tuple[TabInfo, bool]] = {}
        self._tab_glyph: dict[str, str] = {}
        self._toast_last: dict[tuple[str, str, str], tuple[int, Notification]] = {}
        self.init_feedback()
        self.init_restore()

    def get_line_filters(self) -> Sequence[LineFilter]:
        return [*super().get_line_filters(), CONTROL_FILTER]

    def notify(  # type: ignore[override]
        self,
        message: str,
        *,
        title: str = "",
        severity: str = "information",
        timeout: float | None = None,
        markup: bool = False,
        routine: bool = False,
    ) -> None:
        """Siempre al registro (últimas 200); el aviso emergente sigue el modo de `theme.toml`.

        `routine` es estado rutinario (nace leído y no sale emergente en `normal`). El aviso es de
        una línea recortada; el texto completo queda en el centro de notificaciones.
        """
        conn = self.connection(self.current_conn)
        note = Notice(
            message,
            severity,
            title,
            conn=conn.name if conn else "",
            read=routine,
            private=self.touches_production(conn),
        )
        notes.record(self.notifications_log, note)
        if threading.get_ident() == getattr(self, "_thread_id", None):
            self.refresh_bar()
        cfg = self.theme_state.notifications
        if not toasts.should_toast(cfg.mode, severity, routine, cfg.toast):
            return
        super().notify(
            notes.toast_text(note),
            severity=severity,  # type: ignore[arg-type]
            timeout=toasts.timeout_for(severity, timeout, cfg.timeout_of(severity)),
            markup=False,
        )

    def _on_notify(self, event: Notify) -> None:
        """Tope de 3 avisos visibles y fusión de repetidos en 1 s (`×N`); errores sin fusionar."""
        event.prevent_default()
        note = event.notification
        key = (note.message, note.severity, note.title)
        count = 1
        prev = self._toast_last.get(key)
        if prev is not None and toasts.mergeable(note.severity):
            old_count, old = prev
            if old in self._notifications and note.raised_at - old.raised_at <= toasts.MERGE_WINDOW:
                del self._notifications[old]
                count = old_count + 1
                note.message = toasts.merged_text(note.message, count)
        self._toast_last = {
            k: v
            for k, v in self._toast_last.items()
            if note.raised_at - v[1].raised_at <= toasts.MERGE_WINDOW
        }
        self._toast_last[key] = (count, note)
        self._notifications.add(note)
        while len(self._notifications) > toasts.MAX_VISIBLE:
            del self._notifications[toasts.pick_victim(list(self._notifications))]
        self._place_toasts()
        self._refresh_notifications()

    def _place_toasts(self) -> None:
        """Coloca el contenedor de avisos en la esquina de `[notifications] position`."""
        dock, horizontal, vertical, top, bottom = toasts.rack_layout(
            self.theme_state.notifications.position
        )
        with contextlib.suppress(Exception):
            rack = self.screen.get_child_by_type(ToastRack)
            rack.styles.dock = dock  # type: ignore[assignment]
            rack.styles.align_horizontal = horizontal  # type: ignore[assignment]
            rack.styles.align_vertical = vertical  # type: ignore[assignment]
            rack.styles.margin = (top, 0, bottom, 0)

    def action_focus_next(self) -> None:
        focus_skipping_bars(self.screen)

    def action_focus_previous(self) -> None:
        focus_skipping_bars(self.screen, forward=False)

    def push_screen(self, screen: Any, callback: Any = None, wait_for_dismiss: bool = False) -> Any:
        """Cierra el popup de autocompletado antes de cualquier pantalla modal."""
        if self.completion is not None:
            self.completion.close()
        return super().push_screen(screen, callback, wait_for_dismiss)  # type: ignore[call-overload]

    def focus_editor(self, editor: SqlEditor | None = None) -> None:
        """Deja el foco en el editor tras el siguiente refresco (después de restaurar modales)."""

        def go() -> None:
            ed = editor or self.active_editor()
            if ed is not None and ed.is_attached and len(self.screen_stack) <= 1:
                ed.focus()

        self.call_after_refresh(go)

    # ---------------------------------------------------------------- layout

    def compose(self) -> ComposeResult:
        with MainRow(id="main"):
            yield SideRail(id="side-rail")
            with Sidebar(id="sidebar"):
                yield Static(id="notice", markup=False)
                yield TreeFilter(
                    id="tree-filter", placeholder="buscar tablas…", select_on_focus=False
                )
                yield TreeSearchBar(id="tree-search")
                yield ConnectionTree(id="tree")
            yield Splitter(KIND_SIDE, vertical=True, id="split-side")
            with Vertical(id="center"):
                yield ContextBar(id="ctxbar")
                with WorkRow(id="work"):
                    with LeftColumn(id="left"):
                        with TabbedContent(id="editors"):
                            self._tab_seq += 1
                            with TabPane("Consulta 1", id="tab-1"):
                                yield SqlEditor(id="ed-1")
                        yield Splitter(KIND_RESULTS, vertical=False, id="split-results")
                        yield ResultsPanel(id="results")
                    yield Splitter(KIND_DATA, vertical=True, id="split-data")
                    yield DataPanel(id="data-panel")
        yield StatusBar(id="status")
        yield StatusFooter()
        yield CompletionPopup(id="completion")

    async def on_mount(self) -> None:
        self.completion = CompletionController(self, self.query_one(CompletionPopup))
        self._open_history()
        self.theme_changed_signal.subscribe(self, self._theme_changed)
        self.load_theme()
        self.load_config()
        self.load_keymap()
        self.refresh_status()
        self.show_sidebar(not self.pane_layout.state.sidebar_hidden)
        self.start_panel_focus()
        self.focus_home()
        self.data_panel.tone, self.data_panel.meta = self._tab_tone, self._tab_meta
        await self.restore_state()
        self.refresh_panels()
        self.start_state_timer()
        self.call_after_refresh(self.pane_layout.apply)
        if self.pane_layout.load_error:
            self.notify(
                f"Diseño inválido, se usan los tamaños de fábrica: {self.pane_layout.load_error}",
                severity="warning",
                timeout=10,
            )

    def on_splitter_moved(self, msg: Splitter.Moved) -> None:
        self.pane_layout.drag_to(msg.kind, msg.x, msg.y, msg.final)

    def on_splitter_nudge(self, msg: Splitter.Nudge) -> None:
        self.pane_layout.nudge(msg.kind, msg.dx, msg.dy)

    def on_splitter_reset(self, msg: Splitter.Reset) -> None:
        self.pane_layout.reset(msg.kind)

    def action_reset_layout(self) -> None:
        self.pane_layout.reset()
        self.show_sidebar(True)
        self.notify("Diseño restablecido")

    def _open_history(self) -> None:
        if self._history_opt is not _DEFAULT:
            self.history_store = self._history_opt
            return
        try:
            self.history_store = HistoryStore(default_path())
        except Exception as exc:  # noqa: BLE001
            self.history_store = None
            self.notify(
                f"Historial desactivado: {describe_error(exc)}", severity="warning", timeout=10
            )

    def main_query(self, *selector: Any) -> Any:
        """`query_one` sobre la pantalla base: sigue funcionando con un modal arriba."""
        stack = self.screen_stack
        if not stack:
            raise NoMatches("sin pantalla base")
        return stack[0].query_one(*selector)

    @property
    def ctree(self) -> ConnectionTree:
        return self.main_query(ConnectionTree)

    @property
    def results(self) -> ResultsPanel:
        return self.main_query(ResultsPanel)

    @property
    def editors(self) -> TabbedContent:
        return self.main_query("#editors", TabbedContent)

    def active_editor(self) -> SqlEditor | None:
        try:
            pane = self.editors.active_pane
        except NoMatches:  # la pantalla ya se desmontó (temporizadores al cerrar la app)
            return None
        if pane is None:
            return None
        found = pane.query(SqlEditor)
        return found.first() if found else None

    # ---------------------------------------------------------------- config

    def load_config(self, announce: bool = False) -> bool:
        notice = self.main_query("#notice", Static)
        self.stamp_fingerprints()
        try:
            cfg, pols = self._loader(self.config_path)
        except ConfigError as exc:
            self.config_error = exc
            self.config, self.policies = Config(), {}
            self.ctree.populate(folder_tree(()), {}, {})
            notice.update(
                "Configuración inválida\n"
                f"Archivo: {exc.file}\nLínea: {exc.line if exc.line is not None else '?'}\n"
                f"Campo: {exc.path or '-'}\nError: {exc.message}\n\n"
                "Corrige el archivo y usa ctrl+p > Recargar configuración."
            )
            notice.display = True
            self.notify(f"Configuración inválida: {exc}", severity="error", timeout=10)
            return False
        except OSError as exc:
            self.config_error = exc
            self.config, self.policies = Config(), {}
            self.ctree.populate(folder_tree(()), {}, {})
            notice.update(f"No se pudo leer la configuración en {self.config_path}\n{exc}")
            notice.display = True
            self.notify(f"No se pudo leer la configuración: {exc}", severity="error", timeout=10)
            return False
        self.config_error = None
        self.config, self.policies = cfg, pols
        if self.completion is not None:
            self.completion.invalidate()
        envs = {e.name: e for e in cfg.environments}
        self.ctree.populate(folder_tree(cfg.connections), envs, pols)
        if not cfg.connections:
            notice.update(
                f"Sin conexiones en {self.config_path}\n\n"
                "Crea la primera con alt+c (gestor de conexiones) o ctrl+p > Nueva conexión; "
                "se guarda en connections.toml. También puedes importar de DataGrip desde ese "
                "gestor o con topodb-import."
            )
            notice.display = True
        else:
            notice.display = False
        for conn_id in list(self.sessions):
            if any(c.id == conn_id for c in cfg.connections):
                self.ctree.set_conn_state(conn_id, connected=True)
                self._load_databases(conn_id)
        if announce:
            self.notify(
                f"Configuración recargada: {len(cfg.connections)} conexiones, {len(pols)} políticas"
            )
        self._refresh_manager()
        return True

    def load_keymap(self, announce: bool = False) -> bool:
        state = read_keymap_file(self.config_path, self._keymap_loader)
        self.keymap, self.keymap_error = state.keys, state.error
        self.set_keymap({a: ",".join(keys) for a, keys in state.keys.items()})
        if state.error:
            self.notify(
                f"Atajos inválidos, se usan los de fábrica: {state.error}",
                severity="error",
                timeout=10,
            )
        elif announce:
            n = len(state.overrides)
            self.notify(f"Atajos recargados: {n} personalizado(s)" if n else "Atajos de fábrica")
        return state.ok

    def action_reload_config(self) -> None:
        self.load_config(announce=True)
        self.load_keymap(announce=True)
        self.load_theme(announce=True)

    # ------------------------------------------------------------------ tema

    def get_css_variables(self) -> dict[str, str]:
        variables = {**super().get_css_variables(), **self.tdb_variables()}
        self.theme_variables = variables
        return variables

    def tdb_variables(self) -> dict[str, str]:
        theme = self.current_theme
        if theme.name not in self._tdb_cache:
            self._tdb_cache[theme.name] = tdb_variables(theme)
        return self._tdb_cache[theme.name]

    def tdb_var(self, name: str, default: str = "") -> str:
        """Valor de una variable `tdb-*` del tema activo (hex, o color ANSI en `textual-ansi`)."""
        return self.tdb_variables().get(name, default)

    @property
    def palette(self) -> Palette:
        theme = self.current_theme
        if theme.name not in self._palette_cache:
            self._palette_cache[theme.name] = palette_of(theme)
        return self._palette_cache[theme.name]

    def rich_color(self, name: str) -> str:
        """Variable `tdb-*` como color de Rich (en modo ANSI quita el prefijo `ansi_`)."""
        return self.tdb_var(name).removeprefix("ansi_")

    def icon(self, name: str) -> str:
        return icon(name, self.icon_mode)

    def env_tone(self, env: Environment | None, policy: Policy | None) -> str:
        """Color de texto del ambiente, ajustado al tema activo para tener 4.5:1 de contraste."""
        if self.current_theme.ansi:
            return env_color(env, policy)
        return env_text(*self._env_raw(env, policy), self.palette, self.theme_state.harmonize)

    def env_badge(self, env: Environment | None, policy: Policy | None) -> tuple[str, str]:
        """(fondo, texto) de una insignia del ambiente en el tema activo."""
        raw, role = self._env_raw(env, policy)
        harmonize = self.theme_state.harmonize and not self.current_theme.ansi
        return env_badge(raw, role, self.palette, harmonize)

    def badge_text(self, background: str) -> str:
        return badge_text(background, self.palette)

    def _env_raw(
        self, env: Environment | None, policy: Policy | None
    ) -> tuple[str | None, str | None]:
        if env is None:
            return None, None
        return env.color, env_role(env.name, env.policy, is_production(env, policy))

    def load_theme(self, announce: bool = False) -> bool:
        """Aplica `theme.toml` (o el tema de fábrica) y el modo de iconos; un error se notifica."""
        state = read_theme_file(self.config_path, self.available_themes, self._theme_env)
        retone = announce and state.harmonize != self.theme_state.harmonize
        self.theme_state = state
        self.show_copy_format()
        self.icon_mode = state.icons
        if announce:
            self.call_after_refresh(self.refresh_panels)
        if self.theme != state.theme:
            self.theme = state.theme
        if retone:
            self._theme_changed(None)
        if state.ok or not announce:  # una recarga con el archivo roto no cambia el modo en uso
            self.apply_editor_mode(state.editor_mode)
        if state.restore_unknown:
            self.notify(
                "theme.toml inválido: no se sabe si quieres restaurar la sesión, así que no se "
                "restaura ni se guarda session.toml",
                severity="warning",
                timeout=10,
            )
        if state.error:
            self.notify(
                f"Tema inválido, se usa {state.theme}: {state.error}", severity="error", timeout=10
            )
        elif announce:
            self.notify(f"Tema: {state.theme}")
        return state.ok

    def _theme_changed(self, _theme: Any) -> None:
        """Repinta lo que lleva colores calculados en tiempo de ejecución."""
        for editor in self.query(SqlEditor):
            editor.apply_app_theme()
        self._tab_sig.clear()
        with contextlib.suppress(Exception):
            self.ctree.retone()
        self.refresh_tabs()
        self.apply_env_style()
        self.refresh_status()
        self.refresh_context_bar()
        with contextlib.suppress(Exception):
            self.data_panel.render_current()

    def action_change_theme(self) -> None:
        self.push_screen(ThemeModal(), self._theme_chosen)

    def _theme_chosen(self, name: str | None) -> None:
        if not name:
            return
        error = persist_theme(self.config_path, name, self.available_themes)
        if error:
            self.notify(f"Tema {name} aplicado. {error}", severity="warning", timeout=10)
        else:
            self.notify(f"Tema {name} aplicado y guardado en theme.toml")

    def resolve(self, conn: Connection) -> tuple[Environment, Policy]:
        env = next((e for e in self.config.environments if e.name == conn.environment), None)
        if env is None:
            raise ResolveError(f"el ambiente '{conn.environment}' de {conn.name} no existe")
        policy = self.policies.get(env.policy)
        if policy is None:
            raise ResolveError(
                f"la política '{env.policy}' del ambiente '{env.name}' no existe en policies.toml"
            )
        return env, policy

    def connection(self, conn_id: str | None) -> Connection | None:
        return next((c for c in self.config.connections if c.id == conn_id), None)

    # ------------------------------------------------------------- workers

    def _bg(
        self,
        fn: Callable[[], Any],
        ok: Callable[[Any], None],
        err: Callable[[BaseException], None],
        name: str = "bg",
    ) -> None:
        def job() -> None:
            try:
                result = fn()
            except BaseException as exc:  # noqa: BLE001
                self._deliver(err, exc)
            else:
                self._deliver(ok, result)

        self.run_worker(job, thread=True, name=name, exit_on_error=False)

    def _deliver(self, callback: Callable[[Any], None], value: Any) -> None:
        try:
            self.call_from_thread(callback, value)
        except RuntimeError:
            pass

    def _sink(self, conn_id: str) -> Callable[[SessionEvent], None]:
        def sink(event: SessionEvent) -> None:
            self.post_message(SessionEventMsg(conn_id, event, self.wall_clock()))

        return sink

    # ------------------------------------------------------------- conexión

    def connect(self, conn_id: str) -> None:
        conn = self.connection(conn_id)
        if conn is None:
            return
        if conn_id in self.sessions:
            self.notify(f"{conn.name} ya está conectada", severity="information")
            return
        if conn_id in self.connecting:
            self.notify(f"Ya se está conectando a {conn.name}", severity="warning")
            return
        try:
            env, policy = self.resolve(conn)
        except ResolveError as exc:
            self.notify(f"No se conecta: {exc}", severity="error", timeout=10)
            return
        factory = self._factory or default_factory()
        if factory is None:
            self.notify(
                "La capa de sesión (tdb_session.open_session) no está disponible", severity="error"
            )
            return
        self.connecting.add(conn_id)
        self.ctree.set_conn_state(conn_id, connected=False, state="conectando…")
        self.refresh_status()
        self.notify(f"Conectando a {conn.name} ({env.name})…")
        sink = self._sink(conn_id)

        extra: dict[str, Any] = {}
        if self.history_store is not None:
            extra["recorder"] = self.history_store.record

        def job() -> Session:
            return factory(
                conn,
                env,
                policy,
                secrets=self._secrets,
                password_prompt=self._make_prompt(conn),
                on_event=sink,
                **extra,
            )

        self._bg(
            job,
            lambda s: self._connected(conn, s),
            lambda e: self._connect_failed(conn, e),
            name=f"connect:{conn_id}",
        )

    def _make_prompt(self, conn: Connection) -> Callable[[], PasswordAnswer]:
        def prompt() -> PasswordAnswer:
            pending = self._pending_pw.pop(conn.id, None)
            if (
                pending is not None
            ):  # tecleada en el formulario: «Recordar» la guarda al conectar bien
                return PasswordAnswer(pending, True)
            answer = self.call_from_thread(self._ask_password, conn.name)
            if answer is None:
                raise PasswordCancelled("contraseña cancelada")
            return answer

        return prompt

    async def _ask(self, screen: Screen) -> Any:
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._futures.add(fut)

        def done(value: Any) -> None:
            self._futures.discard(fut)
            if not fut.done():
                fut.set_result(value)

        self.push_screen(screen, done)
        return await fut

    async def _ask_password(self, name: str) -> PasswordAnswer | None:
        return await self._ask(PasswordModal(name))

    def _connected(self, conn: Connection, session: Session) -> None:
        self.connecting.discard(conn.id)
        self.sessions[conn.id] = session
        if self.completion is not None:
            self.completion.attach(conn.id, session)
        self.current_conn = conn.id
        self.ctree.set_conn_state(conn.id, connected=True)
        ed = self.active_editor()
        if ed is not None and ed.conn_id is None:
            ed.conn_id = conn.id
            ed.set_engine(conn.engine)
        if ed is not None:
            self.schedule_target(ed)
        self.refresh_status()
        self.apply_env_style()
        self.notify(f"Conectado a {conn.name}")
        self.pin_consoles(conn.id)
        self.apply_saved_database(conn.id, session)
        self._load_databases(conn.id)
        self.focus_editor()
        self.connect_done(conn.id, True)

    def _connect_failed(self, conn: Connection, exc: BaseException) -> None:
        self.connecting.discard(conn.id)
        self.connect_done(conn.id, False)
        self.ctree.set_conn_state(conn.id, connected=False)
        self.refresh_status()
        cancelled = any(isinstance(e, ConnectCancelled | PasswordCancelled) for e in _chain(exc))
        if cancelled:
            self.notify(f"Conexión '{conn.name}' cancelada", severity="warning")
        else:
            self.notify(
                f"No se pudo conectar a {conn.name}: {describe_error(exc)}",
                severity="error",
                timeout=10,
            )

    # ------------------------------------------------------------ metadatos

    def _load_databases(self, conn_id: str) -> None:
        session = self.sessions.get(conn_id)
        if session is None:
            return

        def ok(dbs: list[str]) -> None:
            pg = session.connection.engine is Engine.POSTGRESQL
            active = getattr(session, "database", None)
            self.ctree.add_databases(conn_id, dbs, active, schemas=pg)
            self.notify(f"{len(dbs)} bases de datos cargadas")

        self.loads.submit(
            conn_id,
            ("dbs",),
            session.list_databases,
            ok,
            lambda e: self.notify(
                f"No se pudieron listar las bases: {describe_error(e)}", severity="error"
            ),
        )

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        data = event.node.data
        if data is not None and data.kind == "conn":
            self.current_conn = data.conn_id
            if data.conn_id in self.sessions:
                return
            self.connect(data.conn_id)

    # ---------------------------------------------------------------- estado

    def current_session(self) -> Session | None:
        ed = self.active_editor()
        conn_id = ed.conn_id if ed is not None else self.current_conn
        return self.sessions.get(conn_id) if conn_id else None

    def status_text(self) -> tuple[Text, str | None]:
        """Barra de estado con la insignia de no leídos al inicio (roja si hay errores)."""
        text, bg = self._status_core()
        count, errors = notes.unread(self.notifications_log)
        self._badge_width = 0
        if not count:
            return text, bg
        mark = f"{self.icon('inbox')} {count}"
        style = (
            "bold reverse" if bg else (f"bold {self.rich_color('tdb-bad')}" if errors else "bold")
        )
        out = Text(no_wrap=True, overflow="ellipsis")
        out.append(mark, style=style)
        out.append(" | ")
        out.append_text(text)
        self._badge_width = len(mark) + 1
        return out, bg

    def _status_core(self) -> tuple[Text, str | None]:
        ed = self.active_editor()
        conn_id = (ed.conn_id if ed else None) or self.current_conn
        conn = self.connection(conn_id)
        text = Text()
        if conn is None:
            text.append("sin conexión")
            text.append(f" | al fallar: {FAIL_LABEL[self.on_failure]}")
            return self.with_activity(text), None
        session = self.sessions.get(conn.id)
        env = next((e for e in self.config.environments if e.name == conn.environment), None)
        policy = self.policies.get(env.policy) if env else None
        color = self.env_tone(env, policy)
        prod = is_production(env, policy)
        text.append(conn.name, style="bold")
        text.append(f" [{conn.environment}]", style="bold" if prod else f"bold {color}")
        if conn.id in self.connecting:
            text.append(" | conectando…")
        elif session is None:
            text.append(" | desconectada")
        else:
            if self.run_state is None:  # con una ejecución, la barra de actividad ya lo dice
                text.append(f" | {session.state.value}")
            if session.in_transaction:
                text.append(" | TRANSACCIÓN ABIERTA", style="bold")
        db = self.console_database(ed, conn.id)
        if db:
            text.append(f" | {db}")
        run = self.run_state
        if run is not None:
            pass  # «ejecutando i/total» va en la barra de actividad
        elif ed is not None and ed.target is not None and ed.conn_id == conn.id:
            text.append(f" | Ejecutará: {ed.target.label}")
        if self.export_state is not None and self.export_state.conn_id == conn.id:
            text.append(f" | exportando {self.export_state.rows} filas")
        if self.last_elapsed is not None:
            text.append(f" | último: {self.last_elapsed:.3f} s")
        if self.last_rows is not None:
            text.append(f" | {self.last_rows} filas")
        text.append(f" | al fallar: {FAIL_LABEL[self.on_failure]}")
        if policy is not None and policy.read_only or (session is not None and session.read_only):
            text.append(" | SOLO LECTURA", style="bold reverse")
        return self.with_activity(text, prod), (self.env_badge(env, policy)[0] if prod else None)

    def database_of(self, conn_id: str | None) -> str | None:
        """Base activa: la de la sesión si existe, si no la última conocida o la de la conexión."""
        conn = self.connection(conn_id)
        if conn is None:
            return None
        session = self.sessions.get(conn.id)
        live = getattr(session, "database", None) if session is not None else None
        return live or self.current_db.get(conn.id, conn.database)

    def refresh_status(self) -> None:
        try:
            bar = self.query_one(StatusBar)
        except Exception:  # noqa: BLE001
            return
        text, bg = self.status_text()
        bar.show(text, bg, self.badge_text(bg) if bg else None)
        self.refresh_context_bar()
        self.refresh_tabs()
        self.poke()

    def _env_of(self, conn: Connection | None) -> tuple[Environment | None, Policy | None]:
        if conn is None:
            return None, None
        env = next((e for e in self.config.environments if e.name == conn.environment), None)
        return env, (self.policies.get(env.policy) if env else None)

    def refresh_context_bar(self) -> None:
        try:
            bar = self.query_one(ContextBar)
        except Exception:  # noqa: BLE001
            return
        ed = self.active_editor()
        conn = self.connection((ed.conn_id if ed else None) or self.current_conn)
        mode = ed.vim.label if ed is not None and ed.vim is not None else ""
        for footer in self.screen_stack[0].query(StatusFooter):
            footer.show_mode(mode)
        if conn is None:
            bar.show(BarInfo(muted=self.rich_color("tdb-muted") or "dim"))
            return
        env, policy = self._env_of(conn)
        badge_bg, badge_fg = self.env_badge(env, policy)
        session = self.sessions.get(conn.id)
        with suppress(Exception):  # el árbol puede no estar montado aún
            self.query_one(ConnectionTree).mark_in_use(conn.id, self.console_database(ed, conn.id))
        read_only = bool(policy is not None and policy.read_only) or bool(
            session is not None and session.read_only
        )
        bar.show(
            BarInfo(
                muted=self.rich_color("tdb-muted") or "dim",
                connection=conn.name,
                environment=conn.environment,
                color=badge_bg,
                text_color=badge_fg,
                database=self.console_database(ed, conn.id),
                connected=session is not None,
                read_only=read_only,
                running=self.stoppable(),
                run_icon=self.icon("run"),
                stop_icon=self.icon("block"),
                run_color=self.rich_color("tdb-ok"),
                stop_color=self.rich_color("tdb-bad"),
            )
        )

    def refresh_tabs(self) -> None:
        """Etiqueta de cada editor: icono, título, modificada, ambiente, motor y cierre."""
        try:
            tabs = self.editors
            panes = list(tabs.query(TabPane))
        except Exception:  # noqa: BLE001
            return
        close, quiet = self.icon("close") or "x", muted_style(self)
        active_tone: str | None = None
        for pane in panes:
            if not pane.id or not pane.id.startswith("tab-"):
                continue
            found = pane.query(SqlEditor)
            ed = found.first() if found else None
            conn = self.connection(ed.conn_id) if ed is not None else None
            tab = None
            with contextlib.suppress(Exception):
                tab = tabs.get_tab(pane.id)
            if tab is None:
                continue
            env, policy = self._env_of(conn)
            run = self.run_state
            spin = (
                self.spin_glyph() if run is not None and ed is not None and run.owner is ed else ""
            )
            info = TabInfo(
                tab_title(int(pane.id[4:]), conn),
                self.icon("console"),
                engine_tag(conn.engine) if conn else "",
                conn.environment if conn else "",
                self.env_badge(env, policy) if conn else None,
                bool(ed is not None and ed.modified),
                spin,
                pane.id in self.flashing,
            )
            if pane.id == tabs.active:
                active_tone = self.env_tone(env, policy) if conn else None
            sig = (replace(info, spin=""), bool(spin))
            label = tab_label(info, close, quiet, lead=" ", trail=" ")
            if self._tab_sig.get(pane.id) == sig:
                if spin and self._tab_glyph.get(pane.id) != spin:
                    # solo cambia el cuadro del spinner: sin `Relabelled`, que reanima el subrayado
                    self._tab_glyph[pane.id] = spin
                    Static.update(tab, label)
                continue
            self._tab_sig[pane.id] = sig
            self._tab_glyph[pane.id] = spin
            tab.label = label
        self._paint_underline(active_tone)

    def _paint_underline(self, tone: str | None) -> None:
        """Subrayado de la pestaña activa con el color del ambiente (primario sin conexión)."""
        with contextlib.suppress(Exception):
            underline = self.editors.query_one(Underline)
            inline = underline._component_styles["underline--bar"].inline
            if tone:
                inline.color = tone
            else:
                inline.clear_rule("color")
            underline._rich_style_cache.clear()
            underline.refresh()

    def on_click(self, event: events.Click) -> None:
        """Clic en la × de una pestaña de editor: la cierra (la de esa pestaña, no la activa)."""
        tab = event.widget
        if not isinstance(tab, ContentTab) or not tab.id:
            return
        pane_id = ContentTab.sans_prefix(tab.id)
        if event.screen_x >= tab.region.right - 3 and pane_id.startswith("tab-"):
            event.stop()
            self.run_worker(self.close_editor_pane(pane_id), exit_on_error=False)

    def apply_env_style(self) -> None:
        """Con el foco en el panel del editor, borde y cabecera toman el color del ambiente."""
        ed = self.active_editor()
        if ed is None:
            return
        conn = self.connection(ed.conn_id)
        if conn is None or self.focused_panel() != "editor":
            for side in ("top", "right", "bottom", "left"):
                ed.styles.clear_rule(f"border_{side}")
            ed.styles.clear_rule("border_title_color")
            return
        env = next((e for e in self.config.environments if e.name == conn.environment), None)
        policy = self.policies.get(env.policy) if env else None
        tone = self.env_tone(env, policy)
        ed.styles.border = ("round", tone)
        ed.styles.border_title_color = tone

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        self.refresh_panels()
        if event.tabbed_content.id == "editors":
            self.refresh_status()
            self.apply_env_style()
            if (ed := self.active_editor()) is not None:
                self.schedule_target(ed)

    # ---------------------------------------------------------- pestañas

    async def action_new_tab(
        self, text: str = "", conn_id: str | None = None, database: str | None = None
    ) -> SqlEditor:
        previous = self.active_editor()
        self._tab_seq += 1
        n = self._tab_seq
        if conn_id is None:
            ed = self.active_editor()
            conn_id = (ed.conn_id if ed else None) or self.current_conn
        editor = SqlEditor(text, conn_id, id=f"ed-{n}")
        if conn_id is not None:  # hereda la base de la consola desde la que se abre
            editor.database = database or self.console_database(previous, conn_id)
        conn = self.connection(conn_id)
        editor.set_engine(conn.engine if conn else None)
        await self.editors.add_pane(TabPane(f"Consulta {n}", editor, id=f"tab-{n}"))
        self.editors.active = f"tab-{n}"
        editor.focus()
        self.focus_editor(editor)
        self.refresh_panels()
        self.refresh_status()
        self.apply_env_style()
        return editor

    async def action_close_tab(self) -> None:
        focused = self.focused
        if focused is not None and self.data_panel in focused.ancestors_with_self:
            self.close_data_tab()
            return
        active = self.editors.active
        if active:
            await self.close_editor_pane(active)

    async def close_editor_pane(self, pane_id: str) -> None:
        await self.editors.remove_pane(pane_id)
        if self.editors.tab_count == 0:
            await self.action_new_tab()
        else:
            self.notify("Pestaña cerrada", routine=True)

    def action_next_tab(self) -> None:
        self._cycle_tabs(1)

    def action_prev_tab(self) -> None:
        self._cycle_tabs(-1)

    def _cycle_tabs(self, step: int) -> None:
        """Siguiente o anterior pestaña (circular) del panel con foco: datos, resultados y
        mensajes, o las del editor."""
        focused = self.focused
        panel = self.data_panel
        if focused is not None and panel in focused.ancestors_with_self and panel.tabs:
            panel.activate((panel.active + step) % len(panel.tabs))
            return
        if focused is not None and self.results in focused.ancestors_with_self:
            tabs = self.results.query_one("#res-tabs", TabbedContent)
            tabs.active = "res-pane" if tabs.active == "msg-pane" else "msg-pane"
            self.focus_panel("results")
            return
        ids = [p.id for p in self.editors.query(TabPane) if p.id]
        active = self.editors.active
        if len(ids) > 1 and active in ids:
            self.editors.active = ids[(ids.index(active) + step) % len(ids)]
            self.focus_editor()

    def action_move_tab_left(self) -> None:
        self._move_tab(-1)

    def action_move_tab_right(self) -> None:
        self._move_tab(1)

    def _move_tab(self, step: int) -> None:
        """Cambia de sitio la pestaña activa: la de datos con el foco en su panel, si no la
        consola. No desmonta nada: el editor conserva su texto, su deshacer y sus marcas."""
        focused = self.focused
        panel = self.data_panel
        if focused is not None and panel in focused.ancestors_with_self and panel.tabs:
            moved = panel.move_tab(step)
        else:
            moved = self._move_console(step)
        if not moved:
            self.notify("La pestaña ya está en ese extremo", timeout=2)

    def _move_console(self, step: int) -> bool:
        panes = [p for p in self.editors.query(TabPane) if p.id and p.id.startswith("tab-")]
        ids = [p.id for p in panes]
        if self.editors.active not in ids:
            return False
        here = ids.index(self.editors.active)
        there = here + step
        if not 0 <= there < len(panes):
            return False
        pane, other = panes[here], panes[there]
        tab = self.editors.get_tab(pane.id or "")
        neighbour = self.editors.get_tab(other.id or "")
        side = {"before": neighbour} if step < 0 else {"after": neighbour}
        tab.parent.move_child(tab, **side)  # type: ignore[union-attr]
        pane_side = {"before": other} if step < 0 else {"after": other}
        pane.parent.move_child(pane, **pane_side)  # type: ignore[union-attr]
        bar = self.editors.query_one(Tabs)
        self.call_after_refresh(bar._highlight_active, animate=False)  # el subrayado la sigue
        return True

    def action_toggle_sidebar(self) -> None:
        """Oculta o muestra el árbol. Al ocultarlo, el foco que estaba en él pasa al editor; al
        mostrarlo, vuelve al árbol."""
        show = not self.sidebar_visible
        focused = self._base_focus()
        stranded = focused is None or any(
            node.id in ("sidebar", "split-side", "side-rail")
            for node in focused.ancestors_with_self
        )
        if not show:
            self.pane_layout.set_sidebar_hidden(True)
            self.show_sidebar(False)
            if stranded and len(self.screen_stack) <= 1:
                self.focus_visible_editor()
        else:
            self.show_sidebar(True)
            self.pane_layout.set_sidebar_hidden(False)
            if len(self.screen_stack) <= 1:
                self.ctree.focus()
        self.call_after_refresh(self.pane_layout.apply)
        self.notify("Barra lateral " + ("visible" if show else "oculta"), timeout=2)

    def action_notifications(self) -> None:
        if isinstance(self.screen, NotificationsScreen):
            return
        self.push_screen(
            NotificationsScreen(self.notifications_log, self.copy_to_clipboard, self.refresh_bar)
        )

    def action_help(self) -> None:
        self.push_screen(HelpModal(self.keymap, self.keymap_error))

    def action_toggle_comment(self) -> None:
        if isinstance(self.focused, SqlEditor):
            self.toggle_comment_in(self.focused)

    def toggle_comment_in(self, ed: SqlEditor) -> None:
        conn = self.connection(ed.conn_id)
        ed.toggle_comment(conn.engine if conn else None)

    # ------------------------------------------------------------ ejecutar

    def action_execute(self) -> None:
        self._execute(all_=False)

    def action_execute_all(self) -> None:
        self._execute(all_=True)

    def _request(self, ed: SqlEditor, all_: bool) -> Request:
        start, end, cursor = ed.offsets()
        script = ed.text
        if all_:
            return Request(script, Scope.ALL, 0, None, cursor, self.on_failure)
        if start != end:
            return Request(script, Scope.SELECTION, start, end, cursor, self.on_failure)
        return Request(script, Scope.CURSOR, 0, None, cursor, self.on_failure)

    def _execute(self, all_: bool, request: Request | None = None) -> None:
        ed = self.active_editor()
        session = self.sessions.get(ed.conn_id) if ed and ed.conn_id else None
        if ed is not None and session is None and ed.conn_id and self.connection(ed.conn_id):
            self.after_connect(ed.conn_id, lambda: self._execute_connected(ed, all_))
            return
        if ed is None or session is None:
            self.notify(
                "No hay sesión para este editor: abre una conexión en el árbol (Enter)",
                severity="warning",
            )
            return
        if self.run_state is not None:
            self.notify("Ya hay una ejecución en curso", severity="warning")
            return
        if self.export_state is not None:
            self.notify(
                "Hay una exportación en curso: espera o cancélala (esc)", severity="warning"
            )
            return
        if self.pg_database_conflict(ed, session):
            return
        if request is None:
            request = self._request(ed, all_)
        self._launch(ed.conn_id, session, request=request, owner=ed)

    def _execute_connected(self, ed: SqlEditor, all_: bool) -> None:
        """La consola restaurada conectó al pedir ejecutar: sigue con lo que se pidió."""
        if self.active_editor() is ed:
            self._execute(all_)
        else:
            self.notify("Conectado: ejecuta de nuevo desde la consola", severity="warning")

    def _launch(
        self,
        conn_id: str,
        session: Session,
        *,
        request: Request | None = None,
        build: Callable[[], Request] | None = None,
        sink: RunSink | None = None,
        owner: SqlEditor | None = None,
    ) -> None:
        """Plan, guardia, confirmación y run en un worker; `sink` desvía el resultado."""
        run = self.run_state = RunState(conn_id, started=self.now(), sink=sink, owner=owner)
        if owner is not None and sink is None:
            owner.mark_saved()
        if owner is not None and sink is None and request is not None:
            owner.target = None
            if request.script == owner.text:
                run.marks = RunMarks(owner.sync_marks(), request.script)
        if sink is None:
            self.results.clear_messages()
        env_name = session.environment.name
        engine = session.connection.engine

        cat = self.completion.catalog_for(conn_id) if self.completion is not None else None
        database = self.database_to_apply(owner) if owner is not None and sink is None else None
        read_only_flow = sink is not None and sink.kind in ("data", "count")

        def confirm(plan: Any, gate: Gate) -> str | None:
            if read_only_flow:
                only_select(engine, plan)  # antes de molestar al usuario con la confirmación
            self.call_from_thread(self.marks_waiting, run, plan)
            return self.call_from_thread(self._ask_confirm, plan, gate, env_name)

        def launch(plan: Any, confirmation: Any) -> Any:
            if read_only_flow:
                only_select(engine, plan)
            return session.run(plan, confirmation, on_failure=OnFailure.STOP)

        def launch_editor(plan: Any, confirmation: Any) -> Any:
            # las marcas existen antes de que la sesión emita su primer evento
            self.call_from_thread(self.marks_ready, run, plan)
            return session.run(plan, confirmation, on_failure=request.on_failure)  # type: ignore[union-attr]

        def job():
            try:
                if cat is not None:
                    cat.wait_idle(3.0)
                self.loads.wait_idle(conn_id, 3.0)
                use_if_needed(session, database)
                req = build() if build is not None else request
                if sink is not None:
                    hook = launch
                else:
                    hook = launch_editor if run.marks is not None else None
                return run_flow(session, req, confirm, hook)
            except Exception as exc:  # noqa: BLE001
                return FlowResult(Outcome.FAILED, error=describe_error(exc))

        self.refresh_status()
        self._bg(job, self._flow_done, self._flow_crashed, name="execute")

    async def _ask_confirm(self, plan: Any, gate: Gate, env_name: str) -> str | None:
        env = next((e for e in self.config.environments if e.name == env_name), None)
        danger = gate.kind is GateKind.TYPING or is_production(
            env, self.policies.get(env.policy) if env else None
        )
        return await self._ask(ConfirmRunModal(plan, gate, env_name, danger))

    def _flow_crashed(self, exc: BaseException) -> None:
        sink = self.run_state.sink if self.run_state is not None else None
        if self.run_state is not None and self.run_state.marks is not None:
            self.run_state.marks.dismiss()
            self._repaint(self.run_state)
        self.run_state = None
        self.refresh_status()
        if sink is not None and sink.on_finish is not None:
            sink.on_finish(False, describe_error(exc))
            return
        self.notify(f"Error al ejecutar: {describe_error(exc)}", severity="error")

    def _flow_done(self, result: Any) -> None:
        out = result.outcome
        if self.run_state is not None:
            self.marks_flow_outcome(self.run_state, result)
        if out is Outcome.STARTED:
            run = self.run_state
            if run is None or run.finished:
                return
            run.handle = result.handle
            self._start_timer()
            self.notify("Ejecutando…", routine=True)
            if run.cancel_requested:
                self._send_cancel()
            return
        sink = run.sink if (run := self.run_state) is not None else None
        self.run_state = None
        self.refresh_status()
        if sink is None:
            self._notify_outcome(result, "ejecutar", "Ejecución", "se ejecutó")
            return
        self._notify_sink_outcome(sink, result)

    def _notify_sink_outcome(self, sink: RunSink, result: Any) -> None:
        """Una carga lateral que no llegó a ejecutarse: cuenta el motivo y avisa al panel."""
        if result.outcome is not Outcome.CANCELLED and result.outcome is not Outcome.EMPTY:
            self._notify_outcome(result, sink.verb, sink.noun, sink.did)
        else:
            self.notify(f"{sink.noun} cancelada: no {sink.did} nada", severity="warning")
        sink.reported = True
        if sink.on_finish is not None:
            sink.on_finish(False, result.error or result.outcome.value)

    def _notify_outcome(self, result: Any, verb: str, noun: str, did: str) -> None:
        out = result.outcome
        if out is Outcome.EMPTY:
            self.notify(f"Nada que {verb}", severity="warning")
        elif out is Outcome.BLOCKED:
            self.notify(
                f"{noun} bloqueada por la política: no {did} nada", severity="error", timeout=10
            )
            self.push_screen(BlockedModal(result.reasons))
        elif out is Outcome.CANCELLED:
            self.notify(f"{noun} cancelada: no {did} nada", severity="warning")
        elif out is Outcome.BUSY:
            self.notify(f"Sesión ocupada: {result.error}", severity="error")
        elif out is Outcome.REJECTED:
            self.notify(f"La sesión rechazó el plan: {result.error}", severity="error", timeout=10)
        else:
            self.notify(f"Error al {verb}: {result.error}", severity="error", timeout=10)

    # ------------------------------------------------------- eventos sesión

    def on_session_event_msg(self, msg: SessionEventMsg) -> None:
        ev = msg.event
        run = self.run_state
        if isinstance(ev, StateChanged):
            self._on_state(msg.conn_id, ev)
        elif isinstance(ev, DatabaseChanged):
            self._on_database(msg.conn_id, ev)
        elif isinstance(ev, SecretSaved):
            self.notify("Contraseña guardada en el llavero")
        elif isinstance(ev, SecretNotSaved):
            self.notify(
                f"No se guardó la contraseña en el llavero: {ev.reason}",
                severity="warning",
                timeout=10,
            )
        elif isinstance(ev, HistoryFailed):
            self._history_failed(ev)
        elif isinstance(ev, StoredPasswordRejected):
            self.notify(
                "La contraseña guardada fue rechazada: escribe la nueva",
                severity="warning",
                timeout=10,
            )
        elif isinstance(ev, ExportProgress):
            self._export_progress(msg.conn_id, ev)
        elif isinstance(ev, ExportFinished):
            self._export_finished(msg.conn_id, ev)
        elif isinstance(ev, TunnelEvent):
            bad = any(w in ev.kind.lower() for w in TUNNEL_BAD)
            self.notify(
                f"Túnel {ev.kind}: {ev.message}", severity="warning" if bad else "information"
            )
        elif run is None:
            return
        elif isinstance(ev, StatementStarted):
            run.index, run.total, run.dirty = ev.index + 1, ev.total, True
            run.sql = ev.statement.text
            self._log_started(run, ev, msg.at)
            self.marks_event(run, ev)
            self.poke()
        elif isinstance(ev, StatementFinished):
            self.marks_event(run, ev)
            self._on_finished(run, ev, msg.at)
        elif isinstance(ev, RunFinished):
            self.marks_event(run, ev)
            self._on_run_finished(run, ev)

    def _on_database(self, conn_id: str, ev: DatabaseChanged) -> None:
        self.current_db[conn_id] = ev.database or None
        run = self.run_state
        if run is not None and run.conn_id == conn_id:
            # el cambio previo de la consola o un `USE` de su script: la base es la de esa consola
            if run.owner is not None and run.sink is None:
                run.owner.database = ev.database  # desconocida: no se le impone ninguna
        else:
            ed = self.active_editor()
            moved = ed is not None and ed.database != ev.database  # igual: se repone la suya
            if moved and ed is not None and ed.conn_id == conn_id and ed.marks.marks:
                ed.marks.clear(terminal_only=True)
                ed.refresh()
        if self.completion is not None:
            self.completion.invalidate(conn_id)
        self._reload_pg_tree(conn_id, ev.database)
        self.refresh_status()

    def _reload_pg_tree(self, conn_id: str, active: str | None) -> None:
        """PostgreSQL ve una sola base por conexión: al cambiarla el árbol se rehace."""
        tree = self.ctree
        if not self._is_pg(conn_id) or conn_id not in tree.active_db:
            return
        if active is None or tree.active_db[conn_id] == active:
            return
        self.close_tabs_of(conn_id)
        tree.drop_cache(conn_id)
        self._load_databases(conn_id)

    def _on_state(self, conn_id: str, ev: StateChanged) -> None:
        self.refresh_status()
        conn = self.connection(conn_id)
        name = conn.name if conn else conn_id
        if ev.state is SessionState.LOST:
            self.notify(
                f"Conexión perdida con {name}: {ev.message}", severity="warning", timeout=10
            )
            if conn_id not in self._lost_prompt and not self._quitting:
                self._lost_prompt.add(conn_id)
                self.push_screen(
                    ChoiceModal(
                        "Conexión perdida",
                        f"Se perdió la conexión con {name}. ¿Reconectar ahora?",
                        "Reconectar",
                        "Ahora no",
                    ),
                    lambda yes: self._lost_answer(conn_id, bool(yes)),
                )
        elif ev.state is SessionState.READY:
            self._lost_prompt.discard(conn_id)
        elif ev.state is SessionState.CLOSED and conn_id in self.sessions:
            self.notify(f"Sesión de {name} cerrada")

    def _lost_answer(self, conn_id: str, yes: bool) -> None:
        self._lost_prompt.discard(conn_id)
        if yes:
            self.reconnect(conn_id)
        else:
            key = "alt+shift+r" if self.editor_mode == "vim" else "ctrl+r"
            self.notify(f"Sin reconectar: usa {key} cuando quieras", severity="warning")

    def _log_started(self, run: RunState, ev: StatementStarted, at: datetime) -> None:
        if run.sink is not None:
            return
        run.shown_sql, run.secret = masked(ev.statement.text)
        self.results.add_log(started_entry(at, self.database_of(run.conn_id), run.shown_sql))

    def _on_finished(self, run: RunState, ev: StatementFinished, at: datetime) -> None:
        run.index, run.total, run.dirty = ev.index + 1, ev.total, True
        rep = ev.report
        if rep.error:
            run.failures += 1
            run.error = str(rep.error)
        one = " ".join(run.shown_sql.split())[:80]
        rows = rep.rows_affected
        if rows is None and ev.result is not None:
            rows = ev.result.rowcount
        info = (
            f"ERROR: {rep.error}" if rep.error else f"OK {rows if rows is not None else '-'} filas"
        )
        if rep.warnings and not rep.error:
            info += f" | ADVERTENCIAS ({len(rep.warnings)}): " + "; ".join(rep.warnings)
        if run.sink is None:
            tag = f"[{ev.index + 1}/{ev.total}]"
            self.results.add_report(
                f"{tag} {info} | {rep.elapsed:.3f} s | {one}",
                finished_entry(
                    at,
                    tag,
                    rep.elapsed,
                    error=str(rep.error) if rep.error else None,
                    warnings=rep.warnings,
                    rows_affected=rep.rows_affected,
                    rows=rows,
                    cancelled=run.cancel_requested,
                    secret=run.secret,
                ),
            )
        if ev.result is not None:
            if run.last_cursor is not None:
                self._dispose(run.last_cursor)
            run.last_cursor = ev.result
            run.cursor_stmt = ev.index + 1
            run.cursor_sql = rep.statement.text

    def _on_run_finished(self, run: RunState, ev: RunFinished) -> None:
        run.finished = True
        self._stop_timer()
        self.run_state = None
        if run.sink is not None:
            self._sink_finished(run, ev)
            return
        elapsed = sum(r.elapsed for r in ev.reports) if ev.reports else self.now() - run.started
        self._flash_owner(run.owner)
        self.last_elapsed = elapsed
        self.last_rows = None
        done = len(ev.reports)
        label = RUN_LABEL[ev.status]
        summary = f"{done}/{run.total or done} sentencias en {elapsed:.3f} s"
        if ev.message:
            summary += f" ({ev.message})"
        self.results.add_messages([f"{label}: {summary}"])
        self._flush_loop()
        notice = f"Ejecución {label}: {summary}"
        if ev.status is RunStatus.COMPLETED:
            self.notify(notice, routine=True)
        elif ev.status is RunStatus.CANCELLED:
            self.notify(notice, severity="warning")
        else:
            self.notify(notice, severity="error", timeout=10)
        rows = [r.rows_affected for r in ev.reports if r.rows_affected is not None]
        self.last_rows = sum(rows) if rows else None
        cursor = run.last_cursor
        self.refresh_status()
        if cursor is not None and getattr(cursor, "closed", False):
            self.notify(
                f"El resultado de la sentencia {run.cursor_stmt} ya no está disponible: "
                "se ejecutaron más sentencias",
                severity="information",
            )
            self._tab_results("msg-pane")
        elif cursor is not None:
            self._show_cursor(
                cursor,
                run.cursor_stmt,
                (run.conn_id, run.cursor_sql, self.database_of(run.conn_id)),
            )
        else:
            self._tab_results("msg-pane")

    def _flash_owner(self, owner: SqlEditor | None) -> None:
        """Destello en la consola que ejecutó, si el usuario estaba en otra."""
        if owner is None:
            return
        pane = next((n for n in owner.ancestors if isinstance(n, TabPane)), None)
        if pane is not None and pane.id and pane.id != self.editors.active:
            self.flash_tab(pane.id)

    def _sink_finished(self, run: RunState, ev: RunFinished) -> None:
        """Cierre de una ejecución lateral (datos de tabla, conteo, DDL): nunca toca el editor."""
        sink = run.sink
        cursor = run.last_cursor
        self.refresh_status()
        if ev.status is not RunStatus.COMPLETED:
            if cursor is not None:
                self._dispose(cursor)
            reason = run.error or ev.message or RUN_LABEL[ev.status]
            if ev.status is RunStatus.CANCELLED:
                self.notify(f"{sink.noun} cancelada", severity="warning")
                sink.reported = True
            if sink.on_finish is not None:
                sink.on_finish(False, reason)
            return
        if cursor is not None and getattr(cursor, "closed", False):
            if sink.on_finish is not None:
                sink.on_finish(False, "el cursor se cerró antes de leerse")
        elif cursor is not None and sink.on_cursor is not None:
            sink.on_cursor(cursor)
        else:
            if cursor is not None:
                self._dispose(cursor)
            if sink.on_finish is not None:
                sink.on_finish(True, "")

    def _tab_results(self, pane: str) -> None:
        with contextlib.suppress(Exception):
            self.query_one("#res-tabs", TabbedContent).active = pane

    def _show_cursor(
        self, cursor: Any, stmt: int = 0, source: tuple[str, str, str | None] | None = None
    ) -> None:
        size = self.page_size

        def fail(exc: BaseException) -> None:
            if getattr(cursor, "closed", False):
                self.notify(
                    f"El resultado de la sentencia {stmt} ya no está disponible: "
                    "se ejecutaron más sentencias",
                    severity="information",
                )
                self._tab_results("msg-pane")
            else:
                self.notify(
                    f"No se pudo leer el resultado: {describe_error(exc)}", severity="error"
                )

        def ok(page: Any) -> None:
            old = self.results.cursor
            self.results.set_result(page.columns, list(page.rows), page.has_more, cursor)
            self.results.source = source
            if old is not None and old is not cursor:
                self._dispose(old)
            self.last_rows = len(page.rows)
            self.refresh_status()
            self._tab_results("res-pane")
            more = " (hay más: f8)" if page.has_more else ""
            self.notify(f"{len(page.rows)} filas cargadas{more}", routine=True)

        self._bg(
            lambda: cursor.fetch(size),
            ok,
            fail,
            name="fetch",
        )

    def action_next_page(self) -> None:
        panel = self.results
        if panel.cursor is None or not panel.has_more:
            self.notify("No hay más páginas", severity="information")
            return
        if self._fetching:
            self.notify("Ya se está cargando una página", severity="warning")
            return
        self._fetching = True
        cursor, size = panel.cursor, self.page_size

        def ok(page: Any) -> None:
            self._fetching = False
            panel.append_rows(list(page.rows), page.has_more)
            self.last_rows = len(panel.rows)
            self.refresh_status()
            self.notify(f"Página cargada: +{len(page.rows)} filas, {len(panel.rows)} en total")

        def fail(exc: BaseException) -> None:
            self._fetching = False
            self.notify(f"No se pudo cargar la página: {describe_error(exc)}", severity="error")

        self._bg(lambda: cursor.fetch(size), ok, fail, name="page")

    def _dispose(self, cursor: Any) -> None:
        self._to_close.append(cursor)
        if self._closing_cursors:
            return
        self._closing_cursors = True

        def job() -> None:
            while self._to_close:
                c = self._to_close.pop()
                with contextlib.suppress(Exception):
                    c.close()

        def done(_: Any) -> None:
            self._closing_cursors = False
            if self._to_close:
                self._dispose(self._to_close.pop())

        self._bg(job, done, done, name="close-cursor")

    # ------------------------------------------------------ progreso y log

    def _start_timer(self) -> None:
        if self._timer is None:
            self._timer = self.set_interval(TICK, self._tick)

    def _stop_timer(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    def _tick(self) -> None:
        run = self.run_state
        if run is not None and run.dirty:
            run.dirty = False
            self.refresh_status()
        with suppress(NoMatches):
            self.results.flush_messages()

    def _flush_loop(self) -> None:
        if self._flush_timer is None:
            self._flush_step()

    def _flush_step(self) -> None:
        self._flush_timer = None
        with suppress(NoMatches):
            if self.results.flush_messages():
                self._flush_timer = self.set_timer(TICK, self._flush_step)

    def on_message_log_shown(self) -> None:
        self._flush_loop()

    # ----------------------------------------------------------- cancelar

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "toggle_comment":
            ed = self.focused
            return (
                isinstance(ed, SqlEditor)
                and len(self.screen_stack) <= 1
                and (ed.vim is None or ed.vim.mode.value != "COMMAND")
            )
        if action == "cancel_run":
            busy = (
                self.run_state is not None
                or self.export_state is not None
                or self.applying_tab() is not None
            )
            return busy and len(self.screen_stack) <= 1 and not self.data_panel.editing
        if action in ("pick_database", "notifications", "toggle_sidebar"):
            return len(self.screen_stack) <= 1
        if action.startswith("focus_"):
            return self.check_focus_action(action)
        return True

    def action_cancel_run(self) -> None:
        run = self.run_state
        if run is None:
            if self.export_state is None and self.cancel_edits():
                return
            self._cancel_export()
            return
        run.cancel_requested = True
        if run.handle is None:
            self.notify("Cancelación pendiente: se enviará en cuanto arranque", severity="warning")
            return
        self._send_cancel()

    def _send_cancel(self) -> None:
        run = self.run_state
        if run is None:
            return
        handle = run.handle
        session = self.sessions.get(run.conn_id)

        def job() -> None:
            if handle is not None:
                handle.cancel()
            elif session is not None:
                session.cancel()

        self._bg(
            job,
            lambda _: self.notify("Cancelación enviada", severity="warning"),
            lambda e: self.notify(f"No se pudo cancelar: {describe_error(e)}", severity="error"),
            name="cancel",
        )

    def set_on_failure(self, policy: OnFailure) -> None:
        self.on_failure = policy
        self.refresh_status()
        self.notify(f"Al fallar: {FAIL_LABEL[policy]}")

    # ---------------------------------------------------- sesión: acciones

    def _session_call(self, label: str, name: str, done: str) -> None:
        session = self.current_session()
        if session is None:
            self.notify("No hay sesión activa en este editor", severity="warning")
            return
        self._bg(
            getattr(session, name),
            lambda _: (self.refresh_status(), self.notify(done)),
            lambda e: (
                self.refresh_status(),
                self.notify(f"{label} falló: {describe_error(e)}", severity="error"),
            ),
            name=name,
        )

    def action_begin(self) -> None:
        self._session_call("Begin", "begin", "Transacción iniciada")

    def action_commit(self) -> None:
        self._session_call("Commit", "commit", "Commit realizado")

    def action_rollback(self) -> None:
        self._session_call("Rollback", "rollback", "Rollback realizado")

    def action_reconnect(self) -> None:
        ed = self.active_editor()
        conn_id = (ed.conn_id if ed else None) or self.current_conn
        if conn_id is None or conn_id not in self.sessions:
            self.notify("No hay sesión para reconectar", severity="warning")
            return
        self.reconnect(conn_id)

    def reconnect(self, conn_id: str) -> None:
        session = self.sessions.get(conn_id)
        if session is None:
            return
        self.notify("Reconectando…")
        self._bg(
            session.reconnect,
            lambda _: (
                self.completion.invalidate(conn_id) if self.completion else None,
                self.clear_marks(conn_id),
                self.refresh_status(),
                self.notify("Reconectado"),
            ),
            lambda e: (
                self.refresh_status(),
                self.notify(
                    f"No se pudo reconectar: {describe_error(e)}", severity="error", timeout=10
                ),
            ),
            name="reconnect",
        )

    def action_switch_db(self) -> None:
        self.action_pick_database()

    def stoppable(self) -> bool:
        """Hay algo que `esc` puede detener: una ejecución, una exportación o un envío."""
        return (
            self.run_state is not None
            or self.export_state is not None
            or self.applying_tab() is not None
        )

    def sync_run_button(self) -> None:
        """Pone la barra en «Detener» o «Ejecutar» cuando cambia lo que hay en curso."""
        with suppress(Exception):
            bar = self.query_one(ContextBar)
            if bar.info.connection and bar.info.running != self.stoppable():
                self.refresh_context_bar()

    def on_context_bar_run_pressed(self, msg: ContextBar.RunPressed) -> None:
        if not msg.stop:
            self.action_execute()
        elif self.stoppable():
            self.action_cancel_run()
        else:
            self.notify("Ya no hay nada en curso", timeout=2)
            self.refresh_context_bar()

    def on_context_bar_pick_database(self, msg: ContextBar.PickDatabase) -> None:
        self.action_pick_database()

    def action_pick_database(self) -> None:
        """Desplegable con las bases de la sesión del editor activo (clic en la barra o f4)."""
        session = self.current_session()
        if session is None:
            self.notify("No hay sesión activa en este editor", severity="warning")
            return
        conn_id = session.connection.id
        bar = self.query_one(ContextBar)
        start = next((z[0] for z in bar.zones if z[2] == "db"), 0)
        anchor = (bar.region.x + 1 + start, bar.region.y + 1)

        def listed(dbs: list[str]) -> None:
            if not dbs:
                self.notify("La sesión no reporta bases de datos", severity="warning")
                return
            current = self.console_database(self.active_editor(), conn_id)
            items = [MenuItem(name, ("● " if name == current else "  ") + name) for name in dbs]
            self.push_screen(ContextMenu(items, *anchor, dropdown=True, current=current), pick)

        def pick(name: str | None) -> None:
            if name is None:
                self.notify("Cambio de base cancelado", severity="warning")
                return
            if name == self.database_of(conn_id):
                if name == self.console_database(self.active_editor(), conn_id):
                    self.notify(f"{name} ya es la base activa")
                else:  # la sesión ya está ahí: solo cambia la de esta consola
                    self.set_console_database(conn_id, name)
                    self.notify(f"Base activa: {name}")
                return

            def ok(_: Any) -> None:
                self.current_db[conn_id] = name
                self.set_console_database(conn_id, name)
                if self.completion is not None:
                    self.completion.invalidate(conn_id)
                self.refresh_status()
                self.notify(f"Base activa: {name}")

            def switch() -> None:
                self._bg(
                    lambda: session.use_database(name),
                    ok,
                    lambda e: self.notify(
                        f"No se pudo cambiar de base: {describe_error(e)}", severity="error"
                    ),
                    name="use-db",
                )

            self.confirm_db_change(conn_id, switch)

        self._bg(
            session.list_databases,
            listed,
            lambda e: self.notify(
                f"No se pudieron listar las bases: {describe_error(e)}", severity="error"
            ),
            name="list-dbs",
        )

    # --------------------------------------------------------- portapapeles

    @property
    def clipboard(self) -> str:  # type: ignore[override]
        return self._clip.text or super().clipboard

    def copy_to_clipboard(self, text: str) -> None:
        self._clipboard = text
        label = f"{len(text)} caracteres"
        if not self._clip.in_tmux:
            res = self._clip.copy(text, lambda t: App.copy_to_clipboard(self, t))
            self._copy_notice(res, label)
            return

        def osc52(t: str) -> None:
            self.call_from_thread(App.copy_to_clipboard, self, t)

        self._bg(
            lambda: self._clip.copy(text, osc52),
            lambda res: self._copy_notice(res, label),
            lambda e: self.notify(f"No se pudo copiar: {describe_error(e)}", severity="error"),
            name="copy",
        )

    def _copy_notice(self, res: Any, label: str) -> None:
        if not res.ok:
            self.notify(f"No se pudo copiar: {res.detail}", severity="error")
        elif res.detail:
            self.notify(f"Copiado ({label}) vía {res.method}: {res.detail}", severity="warning")
        else:
            self.notify(f"Copiado ({label}) vía {res.method}")

    def copy_cell(self) -> None:
        text = self.results.cell_text()
        if text is None:
            self.notify("No hay celda seleccionada", severity="warning")
        else:
            self.copy_to_clipboard(text)

    def copy_row(self) -> None:
        text = self.results.row_text()
        if text is None:
            self.notify("No hay fila seleccionada", severity="warning")
        else:
            self.copy_to_clipboard(text)

    def on_results_panel_request(self, msg: ResultsPanel.Request) -> None:
        if msg.action == "copy_cell":
            self.copy_cell()
        elif msg.action == "copy_row":
            self.copy_row()
        elif msg.action.startswith("sort:"):
            self.sort_results(int(msg.action[5:]))
        elif msg.action == "copy_format":
            self.open_copy_formats("#res-copy-fmt")

    def sort_results(self, column: int, descending: bool | None = None) -> None:
        if not self.results.rows:
            self.notify("No hay resultados que ordenar", severity="warning")
            return
        label = self.results.sort_by(column, descending)
        suffix = " (solo las filas cargadas)" if self.results.has_more else ""
        self.notify(f"Ordenado por {label}{suffix}", timeout=3)

    def action_copy_cell(self) -> None:
        self.copy_cell()

    def action_copy_row(self) -> None:
        self.copy_row()

    def action_sort_column(self) -> None:
        self.sort_results(self.results.table.cursor_column)

    # -------------------------------------------------------------- exportar

    def action_export_csv(self) -> None:
        if self.grid_focused():  # F2 en la cuadrícula de datos edita la celda
            self.edit_request("edit_cell")
            return
        self.export("csv")

    def action_export_json(self) -> None:
        self.export("json")

    def export(self, fmt: str) -> None:
        columns, rows = self.results.export_data()
        if not columns:
            self.notify("No hay resultados que exportar", severity="warning")
            return
        partial = self.results.has_more
        page = QueryResult(tuple(self.results.columns), tuple(tuple(r) for r in rows))
        directory, stem = self.export_dir, "resultado-" + stamp()

        def job() -> Any:
            directory.mkdir(parents=True, exist_ok=True)
            path = unique_path(directory, stem, fmt)
            return export_pages([page], path, fmt, formula_guard=fmt == "csv")

        def ok(rep: Any) -> None:
            more = " (solo lo cargado; quedan más filas)" if partial else ""
            self.notify(
                f"Exportado {rep.rows} filas a {rep.path} ({size_text(rep.bytes)}){more}",
                severity="information",
                timeout=10,
            )

        self._bg(
            job,
            ok,
            lambda e: self.notify(
                f"No se pudo exportar: {e if isinstance(e, ExportError) else describe_error(e)}",
                severity="error",
                timeout=10,
            ),
            name="export",
        )

    # ------------------------------------------------------- exportar todo

    def action_export_all(self) -> None:
        source = self.results.source
        if source is None or not self.results.columns:
            self.notify("No hay un resultado de consulta que exportar", severity="warning")
            return
        conn_id, sql, database = source
        conn = self.connection(conn_id)
        if conn is None or conn_id not in self.sessions:
            self.notify("La sesión que produjo el resultado ya no está abierta", severity="warning")
            return
        if self._busy_warning():
            return
        stem = f"{slug(conn.id)}-{stamp()}"
        self.push_screen(
            ExportAllModal(self.export_dir, stem, sql),
            lambda choice: self._export_all_chosen(choice, conn_id, sql, database),
        )

    def _busy_warning(self) -> bool:
        if self.run_state is not None:
            self.notify("Ya hay una ejecución en curso", severity="warning")
        elif self.export_state is not None:
            self.notify("Ya hay una exportación en curso", severity="warning")
        else:
            return False
        return True

    def _export_all_chosen(
        self, choice: ExportChoice | None, conn_id: str, sql: str, database: str | None = None
    ) -> None:
        if choice is None:
            self.notify("Exportación cancelada", severity="warning")
            return
        session = self.sessions.get(conn_id)
        if session is None:
            self.notify("La sesión que produjo el resultado ya no está abierta", severity="warning")
            return
        if self._busy_warning():
            return
        current = self.database_of(conn_id)
        pg = session.connection.engine is Engine.POSTGRESQL
        if pg and database and current and database != current:
            self.notify(
                f"El resultado salió de la base «{database}»: cambia a ella con f4 para exportar",
                severity="warning",
                timeout=10,
            )
            return
        self.export_state = ExportState(conn_id, choice.path, choice.fmt, started=self.now())
        self.refresh_status()
        env_name = session.environment.name

        def confirm(plan: Any, gate: Gate) -> str | None:
            return self.call_from_thread(self._ask_confirm, plan, gate, env_name)

        def launch(plan: Any, confirmation: Any) -> Any:
            return session.export(
                plan,
                confirmation,
                path=choice.path,
                fmt=ExportFormat(choice.fmt),
                overwrite=choice.overwrite,
            )

        def job() -> FlowResult:
            try:
                use_if_needed(session, database)
                return run_flow(session, Request(sql, Scope.ALL), confirm, launch)
            except Exception as exc:  # noqa: BLE001
                return FlowResult(Outcome.FAILED, error=describe_error(exc))

        self._bg(job, self._export_flow_done, self._export_flow_crashed, name="export-all")

    def _export_flow_crashed(self, exc: BaseException) -> None:
        self.export_state = None
        self.refresh_status()
        self.notify(f"Error al exportar: {describe_error(exc)}", severity="error")

    def _export_flow_done(self, result: Any) -> None:
        state = self.export_state
        if result.outcome is Outcome.STARTED:
            if state is None or state.finished:
                return
            state.handle = result.handle
            self.notify(f"Exportando a {state.path}…")
            if state.cancel_requested:
                self._cancel_export()
            return
        self.export_state = None
        self.refresh_status()
        self._notify_outcome(result, "exportar", "Exportación", "se exportó")

    def _export_progress(self, conn_id: str, ev: ExportProgress) -> None:
        state = self.export_state
        if state is not None and state.conn_id == conn_id:
            state.rows = ev.rows
            self.refresh_status()

    def _export_finished(self, conn_id: str, ev: ExportFinished) -> None:
        state = self.export_state
        if state is not None and state.conn_id == conn_id:
            state.finished = True
            self.export_state = None
        self.refresh_status()
        if ev.error:
            if state is not None and state.cancel_requested:
                self.notify("Exportación cancelada: no quedó archivo", severity="warning")
            else:
                self.notify(f"No se pudo exportar: {ev.error}", severity="error", timeout=10)
            return
        self.notify(
            f"Exportado {ev.rows} filas a {ev.path} ({size_text(ev.bytes)}, {ev.seconds:.1f} s)",
            timeout=10,
        )

    def _cancel_export(self) -> None:
        state = self.export_state
        if state is None:
            return
        state.cancel_requested = True
        if state.handle is None:
            self.notify("Cancelación pendiente: se enviará en cuanto arranque", severity="warning")
            return
        handle = state.handle
        self._bg(
            handle.cancel,
            lambda _: self.notify("Cancelación de la exportación enviada", severity="warning"),
            lambda e: self.notify(f"No se pudo cancelar: {describe_error(e)}", severity="error"),
            name="cancel-export",
        )

    # ------------------------------------------------------------- EXPLAIN

    def action_explain(self) -> None:
        self._explain(analyze=False)

    def action_explain_analyze(self) -> None:
        self._explain(analyze=True)

    def _explain(self, *, analyze: bool) -> None:
        ed = self.active_editor()
        session = self.sessions.get(ed.conn_id) if ed and ed.conn_id else None
        if ed is None or session is None:
            self.notify(
                "No hay sesión para este editor: abre una conexión en el árbol (Enter)",
                severity="warning",
            )
            return
        engine = session.connection.engine
        start, end, cursor = ed.offsets()
        if is_mongo(engine):
            self._explain_mongo(session, ed.text, (start, end, cursor), analyze)
            return
        pick = pick_statement(ed.text, start, end, cursor, engine)
        if pick.error:
            self.notify(f"EXPLAIN no aplica: {pick.error}", severity="warning")
            return
        word = first_word(pick.text)
        if word not in EXPLAINABLE:
            self.notify(
                f"EXPLAIN no aplica a {word.upper() or 'esta sentencia'}: "
                "solo SELECT, INSERT, UPDATE y DELETE",
                severity="warning",
            )
            return
        self._explain_go(explain_text(engine, pick.text, analyze=analyze), pick.text, analyze)

    def _explain_mongo(
        self, session: Session, script: str, where: tuple[int, int, int], analyze: bool
    ) -> None:
        start, end, cursor = where

        def job() -> Any:
            return mongo_explain(session, script, start, end, cursor, analyze=analyze)

        def done(pick: Any) -> None:
            if pick.error:
                self.notify(f"EXPLAIN no aplica: {pick.error}", severity="warning", timeout=8)
                return
            self._explain_go(pick.text, pick.text, analyze)

        self._bg(
            job,
            done,
            lambda e: self.notify(f"EXPLAIN falló: {describe_error(e)}", severity="error"),
            name="explain-mongo",
        )

    def _explain_go(self, text: str, shown: str, analyze: bool) -> None:
        def go() -> None:
            if self.run_state is not None or self.export_state is not None:
                self._busy_warning()
                return
            self._execute(False, Request(text, Scope.ALL, 0, None, 0, self.on_failure))

        if not analyze:
            go()
            return
        self.push_screen(
            ChoiceModal(
                "EXPLAIN ANALYZE ejecuta la sentencia",
                "ANALYZE corre la sentencia de verdad (con sus efectos y su costo) para medir el "
                "plan. La política del ambiente se aplica igual.\n\n"
                + " ".join(shown.split())[:300],
                "Continuar",
                "Cancelar",
            ),
            lambda yes: (
                go() if yes else self.notify("EXPLAIN ANALYZE cancelado", severity="warning")
            ),
        )

    # ------------------------------------------------------------ historial

    def _history_failed(self, ev: HistoryFailed) -> None:
        if ev.reason == self._history_reason:
            return
        self._history_reason = ev.reason
        self.notify(
            f"No se pudo escribir en el historial: {ev.reason}", severity="warning", timeout=10
        )

    def action_history(self) -> None:
        store = self.history_store
        if store is None:
            self.notify("El historial no está disponible", severity="warning")
            return
        self.push_screen(
            HistoryScreen(
                store,
                lambda fn, ok, err: self._bg(fn, ok, err, name="history"),
                self.notify,
                self.copy_to_clipboard,
                {c.id: c.name for c in self.config.connections},
                [e.name for e in self.config.environments],
                page_size=self.history_page_size,
            ),
            self._history_insert,
        )

    def _history_insert(self, text: str | None) -> None:
        if text is None:
            return
        ed = self.active_editor()
        if ed is None:
            return
        start, end = sorted(ed.selection)
        if (result := ed.replace(text, start, end)) is not None:
            ed.move_cursor(result.end_location)
        ed.focus()
        if "'***'" in text:
            self.notify(
                "La sentencia tiene secretos redactados ('***'): complétalos antes de ejecutar",
                severity="warning",
            )
        self.notify(f"Sentencia insertada en el editor ({len(text)} caracteres): no se ejecutó")

    # --------------------------------------------------------- autocompletar

    def action_complete(self) -> None:
        ed = self.active_editor()
        if ed is None or self.completion is None:
            return
        ed.focus()
        self.completion.request(ed)

    # --------------------------------------------- contraseña guardada que rota

    def _active_connection(self) -> Connection | None:
        ed = self.active_editor()
        conn = self.connection((ed.conn_id if ed else None) or self.current_conn)
        if conn is None:
            node = self.ctree.cursor_node
            if node is not None and node.data is not None and node.data.kind == "conn":
                conn = self.connection(node.data.conn_id)
        return conn

    def action_forget_password(self) -> None:
        conn = self._active_connection()
        if conn is None:
            self.notify("Elige una conexión (árbol o editor)", severity="warning")
            return
        self.forget_password_of(conn)

    def forget_password_of(self, conn: Connection) -> None:
        self.push_screen(
            ChoiceModal(
                "Olvidar contraseña guardada",
                f"Se borra del llavero la contraseña de {conn.name}. "
                "La próxima conexión la pedirá otra vez.",
                "Olvidar",
                "Cancelar",
            ),
            lambda yes: (
                self._forget_confirmed(conn)
                if yes
                else self.notify("Contraseña guardada intacta", severity="warning")
            ),
        )

    def _forget_confirmed(self, conn: Connection) -> None:
        self._pending_pw.pop(conn.id, None)
        fn = self._forget
        if fn is None:
            try:
                from tdb_session import forget_password as fn  # noqa: PLC0415
            except ImportError:
                self.notify(
                    "tdb_session.forget_password no está disponible", severity="error", timeout=10
                )
                return

        def ok(found: Any) -> None:
            if found:
                self.notify(f"Contraseña guardada de {conn.name} olvidada")
            else:
                self.notify(f"{conn.name} no tenía contraseña guardada", severity="warning")

        self._bg(
            lambda: fn(conn),
            ok,
            lambda e: self.notify(
                f"No se pudo olvidar la contraseña: {describe_error(e)}",
                severity="error",
                timeout=10,
            ),
            name="forget-password",
        )

    # ------------------------------------------------------ comparar esquemas

    def action_schema_diff(self) -> None:
        ed = self.active_editor()
        active = self.sessions.get((ed.conn_id if ed else None) or self.current_conn or "")
        if active is not None and is_mongo(active.connection.engine):
            self.notify(NO_DIFF_MONGO, severity="warning")
            return
        opts = [
            (f"{s.connection.name} [{s.connection.engine.value}]", cid)
            for cid, s in self.sessions.items()
            if not is_mongo(s.connection.engine)
        ]
        if not opts:
            self.notify(
                NO_DIFF_MONGO
                if self.sessions
                else "Abre al menos una conexión para comparar esquemas",
                severity="warning",
            )
            return
        self.push_screen(
            SchemaPickModal(opts, (ed.conn_id if ed else None) or self.current_conn),
            self._diff_chosen,
        )

    def _diff_chosen(self, choice: Any) -> None:
        if choice is None:
            self.notify("Comparación cancelada", severity="warning")
            return
        left, right = self.sessions.get(choice.left), self.sessions.get(choice.right)
        if left is None or right is None:
            self.notify("Una de las conexiones ya no está abierta", severity="error")
            return
        if is_mongo(left.connection.engine) or is_mongo(right.connection.engine):
            self.notify(NO_DIFF_MONGO, severity="warning")
            return
        if left.connection.engine != right.connection.engine:
            self.notify(
                "No se pueden comparar motores distintos: "
                f"{left.connection.name} es {left.connection.engine.value} y "
                f"{right.connection.name} es {right.connection.engine.value}",
                severity="error",
                timeout=10,
            )
            return
        self.notify("Leyendo los esquemas…")
        got: dict[str, Any] = {}
        failed: list[bool] = []

        def arrived(side: str, snap: Any) -> None:
            got[side] = snap
            if len(got) == 2 and not failed:
                self._diff_compute(left, right, got["left"], got["right"])

        def fail(side: str, exc: BaseException) -> None:
            if failed:
                return
            failed.append(True)
            name = (left if side == "left" else right).connection.name
            self.notify(
                f"No se pudo leer el esquema de {name}: {describe_error(exc)}",
                severity="error",
                timeout=10,
            )

        if left is right:
            self._bg(
                lambda: (
                    left.schema_snapshot(choice.left_db),
                    right.schema_snapshot(choice.right_db),
                ),
                lambda pair: (arrived("left", pair[0]), arrived("right", pair[1])),
                lambda e: fail("left", e),
                name="schema-snapshot",
            )
            return
        for side, session, db in (
            ("left", left, choice.left_db),
            ("right", right, choice.right_db),
        ):
            self._bg(
                lambda session=session, db=db: session.schema_snapshot(db),
                lambda snap, side=side: arrived(side, snap),
                lambda e, side=side: fail(side, e),
                name=f"schema-snapshot:{side}",
            )

    def _diff_compute(self, left: Session, right: Session, lsnap: Any, rsnap: Any) -> None:
        llabel = f"{left.connection.name} ({lsnap.database})"
        rlabel = f"{right.connection.name} ({rsnap.database})"

        def job() -> tuple[str, str, int]:
            diff = diff_snapshots(lsnap, rsnap, left_label=llabel, right_label=rlabel)
            counts = summarize(diff)
            summary = ", ".join(f"{n} {SUMMARY_LABEL.get(k, k)}" for k, n in counts.items() if n)
            return render_text(diff), summary, len(diff.changes)

        def ok(result: tuple[str, str, int]) -> None:
            report, summary, total = result
            if total == 0:
                self.notify(f"Sin diferencias entre {llabel} y {rlabel}")
                return
            self.notify(f"{total} diferencias entre {llabel} y {rlabel}")
            self.push_screen(
                SchemaDiffScreen(
                    report,
                    f"{llabel}  vs  {rlabel}\n{total} cambios: {summary}",
                    self.copy_to_clipboard,
                    self._save_diff,
                )
            )

        def err(exc: BaseException) -> None:
            if isinstance(exc, SchemaDiffError):
                self.notify(f"No se pueden comparar: {exc}", severity="error", timeout=10)
            else:
                self.notify(f"No se pudo comparar: {describe_error(exc)}", severity="error")

        self._bg(job, ok, err, name="schema-diff")

    def _save_diff(self, report: str) -> None:
        directory, name = self.export_dir, f"esquema-{stamp()}"
        self._bg(
            lambda: write_text_unique(directory, name, "txt", report),
            lambda path: self.notify(f"Informe guardado en {path}", timeout=10),
            lambda e: self.notify(
                f"No se pudo guardar el informe: {describe_error(e)}", severity="error", timeout=10
            ),
            name="save-diff",
        )

    # -------------------------------------------------------- menú contextual

    def grid_keymap(self) -> dict[str, tuple[str, ...]]:
        """Atajos que muestran los menús de las cuadrículas: en modo vim cambian copiar y
        ordenar."""
        if self.editor_mode != "vim":
            return self.keymap
        vim = {"copy_cell": ("y",), "copy_row": ("yy",), "sort_column": ("s",)}
        return {**self.keymap, **vim}

    def menu_model(
        self,
        kind: str,
        data: NodeData | None = None,
        engine: Engine | None = None,
    ) -> list[MenuItem]:
        if kind == "editor":
            return editor_items(self.keymap, engine)
        if kind == "results":
            res = self.results
            return results_items(
                self.grid_keymap(),
                has_rows=bool(res.rows),
                has_more=res.has_more,
                copy_label=LABELS[self.theme_state.copy.format],
                numeric=self.selection_stats(res.table) is not None,
            )
        session = self.sessions.get(data.conn_id) if data is not None else None
        can_truncate, can_drop = self.can_quote(session, data) if data is not None else (True, True)
        items = tree_items(
            data.kind if data is not None else "folder",
            connected=data is not None and data.conn_id in self.sessions,
            engine=engine,
            can_truncate=can_truncate,
            can_drop=can_drop,
            active=data is not None and data.database == self.database_of(data.conn_id),
        )
        return items + hide_tree_items(self.keymap, self.icon("side-hide"))

    @staticmethod
    def menu_items(
        kind: str, data: NodeData | None = None, engine: Engine | None = None
    ) -> list[tuple[str, str]]:
        """Pares (clave, texto) de todos los ítems del menú con los atajos de fábrica."""
        if kind == "editor":
            items = editor_items(KEYMAP, engine)
        elif kind == "results":
            items = results_items(KEYMAP)
        else:
            items = tree_items(data.kind if data is not None else "folder", engine=engine)
        return [(i.key, i.label) for i in flatten(items)]

    async def _menu_choice(
        self, kind: str, choice: str | None, target: Any, data: NodeData | None
    ) -> None:
        if choice is None:
            return
        if kind == "editor":
            self._editor_choice(choice, target)
        elif kind == "results":
            self._results_choice(choice)
        elif kind == "data":
            self._data_choice(choice)
        elif data is not None:
            await self._tree_choice(choice, data)

    def _editor_choice(self, choice: str, ed: SqlEditor) -> None:
        ed.focus()
        simple: dict[str, Callable[[], Any]] = {
            "copy": ed.action_copy,
            "cut": ed.action_cut,
            "paste": ed.action_paste,
            "select_all": ed.action_select_all,
            "toggle_comment": lambda: self.toggle_comment_in(ed),
            "execute": self.action_execute,
            "execute_all": self.action_execute_all,
            "explain": self.action_explain,
            "explain_analyze": self.action_explain_analyze,
            "history": self.action_history,
            "export_csv": self.action_export_csv,
            "export_json": self.action_export_json,
            "export_all": self.action_export_all,
        }
        simple["exec_sel"] = simple["execute"]
        simple[choice]()

    def _results_choice(self, choice: str) -> None:
        res = self.results
        simple: dict[str, Callable[[], Any]] = {
            "copy_cell": self.copy_cell,
            "copy_row": self.copy_row,
            "copy_column": self.copy_column,
            **self.copy_choices("results"),
            "sort_asc": lambda: self.sort_results(res.cursor_column(), descending=False),
            "sort_desc": lambda: self.sort_results(res.cursor_column(), descending=True),
            "next_page": self.action_next_page,
            "export_csv": self.action_export_csv,
            "export_json": self.action_export_json,
            "export_all": self.action_export_all,
        }
        simple[choice]()

    def copy_column(self) -> None:
        text = self.results.column_text()
        if text is None:
            self.notify("No hay columna seleccionada", severity="warning")
        else:
            self.copy_to_clipboard(text)

    def copy_loaded(self, fmt: str) -> None:
        """Copia lo cargado con el mismo serializador de Exportar (CSV o JSON)."""
        columns, rows = self.results.export_data()
        if not columns:
            self.notify("No hay resultados que copiar", severity="warning")
            return
        page = QueryResult(tuple(self.results.columns), tuple(tuple(r) for r in rows))

        def job() -> str:
            with tempfile.TemporaryDirectory(prefix="tdb-copia-") as tmp:
                path = unique_path(Path(tmp), "copia", fmt)
                export_pages([page], path, fmt, formula_guard=fmt == "csv")
                return path.read_text(encoding="utf-8")

        def ok(text: str) -> None:
            self.notify(f"{len(rows)} filas como {fmt.upper()}", timeout=2)
            self.copy_to_clipboard(text)

        self._bg(
            job,
            ok,
            lambda e: self.notify(f"No se pudo copiar: {describe_error(e)}", severity="error"),
            name="copy-loaded",
        )

    async def _tree_choice(self, choice: str, data: NodeData) -> None:
        tree = self.ctree
        conn = self.connection(data.conn_id)
        if choice == "hide_tree":
            self.action_toggle_sidebar()
            return
        if self.manager_choice(choice, data, tree.cursor_node):
            return
        if await self._table_choice(choice, data):
            return
        if choice == "copy_name":
            self.copy_to_clipboard(data.name)
        elif choice == "open":
            node = tree.cursor_node
            if data.kind == "conn":
                self.connect(data.conn_id)
            elif node is not None:
                node.toggle()
                self.notify(
                    f"{data.name}: " + ("expandido" if node.is_expanded else "contraído"), timeout=2
                )
        elif choice == "select100":
            if conn is None:
                return
            await self.action_new_tab(
                select_100(conn, data.name, data.database),
                data.conn_id,
                None if conn.engine is Engine.POSTGRESQL else data.database,
            )
            self.notify(f"Editor creado para {data.name}")
        elif choice == "new_console":
            if conn is None:
                return
            pg = conn.engine is Engine.POSTGRESQL
            await self.action_new_tab(
                "", data.conn_id, data.database if data.kind == "db" and not pg else None
            )
            self.notify(f"Consola nueva en {conn.name}")
        elif choice == "disconnect":
            self.disconnect(data.conn_id)
        elif choice == "reconnect":
            self.reconnect(data.conn_id)
        elif choice == "refresh":
            self.refresh_node(tree.cursor_node, data)
        elif choice == "forget" and conn is not None:
            self.forget_password_of(conn)

    def disconnect(self, conn_id: str) -> None:
        conn = self.connection(conn_id)
        session = self.sessions.get(conn_id)
        if conn is None or session is None:
            self.notify("La conexión no está abierta", severity="warning")
            return
        busy = self.run_state is not None or self.export_state is not None
        if busy:
            self.notify(
                "Hay una ejecución o exportación en curso: cancélala antes de desconectar",
                severity="warning",
            )
            return
        applying = self.applying_tab()
        if applying is not None and applying.conn_id == conn_id:
            self.notify(
                "Se están enviando cambios: espera o cancélalos (esc) antes de desconectar",
                severity="warning",
            )
            return
        risks = []
        if session.in_transaction:
            risks.append(f"{conn.name} tiene una transacción abierta que se descartará.")
        if lost := self.pending_warning(conn_id):
            risks.append(lost)
        if risks:
            self.push_screen(
                ChoiceModal(
                    "Desconectar",
                    " ".join(risks),
                    "Desconectar",
                    "Cancelar",
                    danger=True,
                ),
                lambda yes: (
                    self._disconnect_now(conn_id)
                    if yes
                    else self.notify("Desconexión cancelada", severity="warning")
                ),
            )
            return
        self._disconnect_now(conn_id)

    def _disconnect_now(self, conn_id: str) -> None:
        session = self.sessions.pop(conn_id, None)
        conn = self.connection(conn_id)
        if session is None or conn is None:
            return
        if self.completion is not None:
            self.completion.detach(conn_id)
        self.current_db.pop(conn_id, None)
        self.loads.invalidate(conn_id)
        self.clear_marks(conn_id)
        self.close_tabs_of(conn_id)
        self.ctree.set_conn_state(conn_id, connected=False)
        if self.current_conn == conn_id:
            self.current_conn = None
        self.refresh_status()
        self.apply_env_style()

        def closed(_: Any) -> None:
            self.notify(f"Desconectado de {conn.name}")

        self._bg(
            session.close,
            closed,
            lambda e: self.notify(
                f"{conn.name}: error al cerrar la sesión: {describe_error(e)}", severity="warning"
            ),
            name=f"close:{conn_id}",
        )

    # -------------------------------------------------------- menú contextual (apertura)

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button != 3 or len(self.screen_stack) > 1:
            return
        widget, _ = self.screen.get_widget_at(event.screen_x, event.screen_y)
        kind, target = None, None
        for node in widget.ancestors_with_self:
            if isinstance(node, SqlEditor):
                kind, target = "editor", node
            elif isinstance(node, ResultsPanel):
                kind, target = "results", node
            elif isinstance(node, DataPanel):
                kind, target = "data", node
            elif isinstance(node, ConnectionTree):
                kind, target = "tree", node
            if kind:
                break
        if kind is None:
            return
        event.stop()
        node_data: NodeData | None = None
        if kind == "tree":
            line = event.screen_y - target.region.y + target.scroll_offset.y
            tnode = target.node_at_line(line)
            if tnode is not None:
                target.cursor_line = line
                node_data = tnode.data
            if node_data is None:
                blank = tree_items("blank") + hide_tree_items(self.keymap, self.icon("side-hide"))
                self.push_screen(
                    ContextMenu(blank, event.screen_x, event.screen_y), self._blank_choice
                )
                return
        elif kind in ("results", "data"):
            meta = event.style.meta
            grid = self.grid_of(kind)
            if "row" in meta and "column" in meta:
                if not grid.contains(meta["row"], meta["column"]):  # el menú actúa sobre ella
                    target.move_cursor_to(meta["row"], meta["column"])
        if kind == "data":
            self._data_menu(event.screen_x, event.screen_y)
            return
        conn = self.connection(node_data.conn_id) if node_data is not None else None
        if conn is None and kind in ("editor", "results"):
            ed = self.active_editor()
            conn = self.connection(ed.conn_id) if ed else None
        items = self.menu_model(kind, node_data, conn.engine if conn else None)
        self.push_screen(
            ContextMenu(items, event.screen_x, event.screen_y),
            lambda choice: self._menu_choice(kind, choice, target, node_data),
        )

    def _blank_choice(self, choice: str | None) -> None:
        if choice == "hide_tree":
            self.action_toggle_sidebar()
        elif choice:
            self.manager_choice(choice, None, None)

    # ----------------------------------------------------------------- paleta

    def action_toggle_statement_highlight(self) -> None:
        self.statement_highlight = not self.statement_highlight
        for ed in self.query(SqlEditor):
            ed.refresh()
        estado = "activado" if self.statement_highlight else "desactivado"
        self.notify(f"Resalte de la sentencia {estado}", timeout=2)

    def get_system_commands(self, screen: Screen) -> Iterable[SystemCommand]:
        yield from (c for c in super().get_system_commands(screen) if c.title != "Theme")
        for title, help_text, callback in self.palette_commands():
            yield SystemCommand(title, help_text, callback)

    def palette_commands(self) -> list[tuple[str, str, Callable[[], Any]]]:
        return [
            ("Ejecutar", "Selección o sentencia bajo el cursor", self.action_execute),
            ("Ejecutar todo", "Todo el script", self.action_execute_all),
            ("Cancelar ejecución", "Cancela la ejecución en curso", self.action_cancel_run),
            (
                "Mover pestaña a la izquierda",
                "Consola o pestaña de datos",
                self.action_move_tab_left,
            ),
            (
                "Mover pestaña a la derecha",
                "Consola o pestaña de datos",
                self.action_move_tab_right,
            ),
            (
                "Al fallar: parar",
                "Detiene el script en el primer error",
                lambda: self.set_on_failure(OnFailure.STOP),
            ),
            (
                "Al fallar: continuar",
                "Sigue con la siguiente sentencia",
                lambda: self.set_on_failure(OnFailure.CONTINUE),
            ),
            (
                "Al fallar: rollback",
                "Revierte y detiene",
                lambda: self.set_on_failure(OnFailure.ROLLBACK),
            ),
            (
                "Centro de notificaciones",
                "Historial de avisos con filtros por severidad",
                self.action_notifications,
            ),
            ("Nueva pestaña", "Abre un editor vacío", self.action_new_tab),
            ("Cerrar pestaña", "Cierra el editor activo", self.action_close_tab),
            (
                "Recargar configuración",
                "Relee connections.toml, policies.toml y keymap.toml",
                self.action_reload_config,
            ),
            ("Cambiar tema", "Elige el tema con vista previa en vivo", self.action_change_theme),
            (
                "Gestor de conexiones",
                "Crea, edita, duplica, mueve y elimina conexiones",
                self.action_connections,
            ),
            ("Nueva conexión", "Abre el formulario de una conexión nueva", self.new_connection),
            (
                "Editar conexión",
                "Edita la conexión activa o la seleccionada en el árbol",
                self.action_edit_connection,
            ),
            (
                "Ambientes y políticas",
                "Ambientes, colores y plantillas de política",
                self.open_environments,
            ),
            (
                "Importar de DataGrip",
                "Ensayo y aplicar desde la carpeta .idea de DataGrip",
                self.show_import_info,
            ),
            (
                "Olvidar estado guardado",
                "Borra session.toml y deja de guardar el estado en esta sesión",
                self.action_forget_state,
            ),
            ("Reconectar", "Reconecta la sesión activa", self.action_reconnect),
            ("Exportar CSV", "Exporta las filas cargadas", self.action_export_csv),
            ("Exportar JSON", "Exporta las filas cargadas", self.action_export_json),
            (
                "Exportar todo el resultado…",
                "Re-ejecuta la sentencia y exporta todas las filas (csv, json, ndjson)",
                self.action_export_all,
            ),
            ("Historial", "Busca, filtra e inserta sentencias pasadas", self.action_history),
            ("EXPLAIN", "Plan de la sentencia bajo el cursor", self.action_explain),
            (
                "EXPLAIN ANALYZE",
                "Plan medido: EJECUTA la sentencia",
                self.action_explain_analyze,
            ),
            (
                "Comparar esquemas…",
                "Diferencias entre dos conexiones abiertas",
                self.action_schema_diff,
            ),
            ("Autocompletar", "Sugerencias en el cursor", self.action_complete),
            (
                "Alternar editor vim/normal",
                "Cambia el modo de edición de todas las consolas (alt+v)",
                self.action_toggle_editor_mode,
            ),
            (
                "Olvidar contraseña guardada",
                "Borra la contraseña del llavero de esta conexión",
                self.action_forget_password,
            ),
            (
                "Mostrar u ocultar árbol",
                f"{self.icon('side-hide')} Oculta o muestra la barra lateral (ctrl+b)",
                self.action_toggle_sidebar,
            ),
            (
                "Mostrar u ocultar panel de datos",
                "Alterna el panel de datos de tabla",
                self.action_toggle_data_panel,
            ),
            (
                "Resaltar la sentencia a ejecutar",
                "Alterna el fondo de la sentencia bajo el cursor (apagado por defecto)",
                self.action_toggle_statement_highlight,
            ),
            (
                "Restablecer diseño",
                "Vuelve a los tamaños de fábrica de los paneles",
                self.action_reset_layout,
            ),
            ("Cambiar de base de datos", "Elige una base de la sesión", self.action_switch_db),
            ("Begin", "Inicia una transacción", self.action_begin),
            ("Commit", "Confirma la transacción", self.action_commit),
            ("Rollback", "Revierte la transacción", self.action_rollback),
            ("Ayuda de atajos", "Lista de teclas", self.action_help),
        ]

    # ------------------------------------------------------------------ salir

    async def action_quit(self) -> None:
        if self._quitting:
            return
        risky = []
        if self.run_state is not None:
            risky.append("hay una ejecución en curso")
        if self.export_state is not None:
            risky.append("hay una exportación en curso")
        tx = [s.connection.name for s in self.sessions.values() if s.in_transaction]
        if tx:
            risky.append("transacción abierta en " + ", ".join(tx))
        if lost := self.unsaved_pending():
            risky.append(
                "se perderán los cambios pendientes sin guardar de "
                + ", ".join(t.title for t in lost)
            )
        if not risky:
            self._do_shutdown()
            return
        self.push_screen(
            ChoiceModal(
                "¿Salir de tdb?",
                ("Se cerrarán las sesiones: " if self.sessions else "Al salir: ")
                + "; ".join(risky)
                + ".",
                "Salir",
                "Quedarme",
            ),
            lambda yes: self._do_shutdown() if yes else self.notify("Salida cancelada"),
        )

    def _do_shutdown(self) -> None:
        self.save_state_now()
        self._quitting = True
        sessions = list(self.sessions.values())
        run = self.run_state
        export = self.export_state
        if not sessions:
            self.exit()
            return
        self.notify(f"Cerrando {len(sessions)} sesión(es)…")

        def job() -> int:
            for state in (run, export):
                if state is not None and state.handle is not None:
                    with contextlib.suppress(Exception):
                        state.handle.cancel()
            n = 0
            for s in sessions:
                with contextlib.suppress(Exception):
                    s.close()
                    n += 1
            return n

        def finish(_: Any) -> None:
            self.sessions.clear()
            self.exit()

        self._bg(job, finish, finish, name="shutdown")

    def on_unmount(self) -> None:
        self.stop_anim()
        self.stop_state_timer()
        if self.history_store is not None and self._history_opt is _DEFAULT:
            with contextlib.suppress(Exception):
                self.history_store.close()
        for fut in list(self._futures):
            if not fut.done():
                fut.set_result(None)
        for s in list(self.sessions.values()):
            if getattr(s, "state", None) is not SessionState.CLOSED:
                with contextlib.suppress(Exception):
                    s.close()


def size_text(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _chain(exc: BaseException | None) -> Iterable[BaseException]:
    seen = 0
    while exc is not None and seen < 10:
        yield exc
        exc = exc.__cause__ or exc.__context__
        seen += 1

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Autocompletado de la tui: catálogo con caché por conexión, ventana flotante y teclas.
from __future__ import annotations

import re
import threading
from collections.abc import Callable
from typing import Any

from rich.text import Text
from tdb_completion import Completion, CompletionKind, complete
from tdb_contracts import Engine
from tdb_session import SessionBusy
from textual import events
from textual.geometry import Offset
from textual.widgets import OptionList
from textual.widgets.option_list import Option

from tdb_tui.flow import describe_error

DELAY = 0.15
MIN_CHARS = 2
MAX_ROWS = 8
IDENT_END = re.compile(r"[\w$]*$")
KIND_MARK = {
    CompletionKind.KEYWORD: "k",
    CompletionKind.DATABASE: "b",
    CompletionKind.TABLE: "t",
    CompletionKind.COLUMN: "c",
    CompletionKind.FUNCTION: "f",
}
NAV_KEYS = frozenset({"left", "right", "home", "end", "pageup", "pagedown"})
Spawn = Callable[[Callable[[], Any], Callable[[Any], None], Callable[[BaseException], None]], None]


class SessionCatalog:
    """Catálogo para `tdb_completion` con caché: consultar nunca espera E/S.

    Lo que falta se pide en un worker (`spawn`) y al llegar se llama `on_loaded`. `invalidate`
    descarta la caché y las cargas en vuelo (por generación).
    """

    def __init__(
        self,
        session: Any,
        spawn: Spawn,
        on_loaded: Callable[[], None],
        on_error: Callable[[str], None],
        paused: Callable[[], bool] | None = None,
    ) -> None:
        self._session = session
        self._paused = paused or (lambda: False)
        self._idle = threading.Event()
        self._idle.set()
        self._spawn = spawn
        self._on_loaded = on_loaded
        self._on_error = on_error
        self._dbs: list[str] | None = None
        self._tables: dict[str | None, list[str]] = {}
        self._cols: dict[tuple[str | None, str], list[str]] = {}
        self._pending: set[tuple[Any, ...]] = set()
        self._failed: set[tuple[Any, ...]] = set()
        self._queue: list[tuple[tuple[Any, ...], Callable[[], Any], Callable[[Any], None]]] = []
        self._inflight = False
        self.generation = 0
        self.misses = 0
        self.busy_skips = 0

    def invalidate(self) -> None:
        self.generation += 1
        self._dbs = None
        self._tables.clear()
        self._cols.clear()
        self._pending.clear()
        self._failed.clear()
        self._queue.clear()
        self._inflight = False
        self._idle.set()

    def wait_idle(self, timeout: float) -> bool:
        """Bloquea (desde un worker) hasta que no haya carga en vuelo; la ejecución lo usa."""
        return self._idle.wait(timeout)

    @property
    def loading(self) -> bool:
        return bool(self._pending)

    def _load(
        self, key: tuple[Any, ...], fn: Callable[[], Any], store: Callable[[Any], None]
    ) -> None:
        self.misses += 1
        if key in self._pending or key in self._failed or self._paused():
            return
        self._pending.add(key)
        self._queue.append((key, fn, store))
        self._pump()

    def _pump(self) -> None:
        """Una carga a la vez: la sesión rechaza operaciones concurrentes con SessionBusy."""
        if self._inflight or not self._queue:
            return
        if self._paused():
            for key, _fn, _store in self._queue:
                self._pending.discard(key)
            self._queue.clear()
            self._idle.set()
            return
        key, fn, store = self._queue.pop(0)
        self._inflight = True
        self._idle.clear()
        gen = self.generation

        def done() -> None:
            self._inflight = False
            if not self._queue:
                self._idle.set()
            self._pump()

        def ok(value: Any) -> None:
            if gen != self.generation:
                return
            self._pending.discard(key)
            store(value)
            done()
            self._on_loaded()

        def err(exc: BaseException) -> None:
            if gen != self.generation:
                return
            self._pending.discard(key)
            if isinstance(exc, SessionBusy):
                self.busy_skips += 1
            else:
                self._failed.add(key)
                self._on_error(describe_error(exc))
            done()

        self._spawn(fn, ok, err)

    def _is_pg(self) -> bool:
        engine = getattr(getattr(self._session, "connection", None), "engine", None)
        return engine is Engine.POSTGRESQL

    def databases(self) -> list[str]:
        """Bases (MySQL/MariaDB/Mongo) o esquemas de la base activa (PostgreSQL).

        En PostgreSQL no se consulta otra base desde la conexión: el nivel que se califica en el
        SQL (`esquema.tabla`) es el esquema, que `tables`/`columns` reciben como `database`.
        """
        if self._dbs is None:
            fn = self._session.list_schemas if self._is_pg() else self._session.list_databases
            self._load(("db",), fn, lambda v: self._set_dbs(v))
            return []
        return self._dbs

    def _set_dbs(self, value: Any) -> None:
        self._dbs = [str(v) for v in value]

    def _tables_and_views(self, database: str | None) -> list[str]:
        """Tablas y vistas en una sola carga serializada (MongoDB no tiene vistas SQL)."""
        names = list(self._session.list_tables(database))
        engine = getattr(getattr(self._session, "connection", None), "engine", None)
        views = getattr(self._session, "list_views", None)
        if views is None or engine is Engine.MONGODB:
            return names
        try:
            extra = list(views(database))
        except (AttributeError, NotImplementedError):
            return names
        return names + [v for v in extra if v not in names]

    def tables(self, database: str | None = None) -> list[str]:
        if database not in self._tables:
            self._load(
                ("t", database),
                lambda: self._tables_and_views(database),
                lambda v: self._tables.__setitem__(database, [str(x) for x in v]),
            )
            return []
        return self._tables[database]

    def columns(self, table: str, database: str | None = None) -> list[str]:
        key = (database, table)
        if key not in self._cols:
            self._load(
                ("c", *key),
                lambda: self._session.describe(table, database),
                lambda v: self._cols.__setitem__(key, [str(getattr(c, "name", c)) for c in v]),
            )
            return []
        return self._cols[key]


class _NoCatalog:
    def databases(self) -> list[str]:
        return []

    def tables(self, database: str | None = None) -> list[str]:
        return []

    def columns(self, table: str, database: str | None = None) -> list[str]:
        return []


class CompletionPopup(OptionList):
    """Lista flotante junto al cursor; no toma el foco (el editor sigue recibiendo teclas)."""

    can_focus = False
    DEFAULT_CSS = """
    CompletionPopup { layer: overlay; display: none; width: 44; height: auto; max-height: 10;
        border: round $primary; background: $surface; padding: 0; }
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.items: list[Completion] = []

    def fill(self, items: list[Completion]) -> None:
        self.items = items
        self.clear_options()
        self.add_options([Option(_row(c), id=str(i)) for i, c in enumerate(items)])
        self.highlighted = 0

    def move(self, step: int) -> None:
        if self.items:
            self.highlighted = ((self.highlighted or 0) + step) % len(self.items)

    @property
    def current(self) -> Completion | None:
        i = self.highlighted
        return self.items[i] if i is not None and 0 <= i < len(self.items) else None


def _row(c: Completion) -> Text:
    row = Text(f"{KIND_MARK[c.kind]} ")
    row.append(c.label)
    if c.detail:
        row.append(f"  {c.detail}", style="italic")
    return row


class CompletionController:
    """Une editor, catálogo y ventana. Todo lo que toca la red va por `SessionCatalog` y workers."""

    def __init__(self, app: Any, popup: CompletionPopup) -> None:
        self.app = app
        self.popup = popup
        self.delay = DELAY
        self.catalogs: dict[str, SessionCatalog] = {}
        self.editor: Any = None
        self.replace_start = 0
        self._token = 0
        self._timer: Any = None
        self._awaiting: tuple[Any, ...] | None = None
        self.expected: int | None = None

    @property
    def is_open(self) -> bool:
        return bool(self.popup.display)

    # ------------------------------------------------------------------ catálogo

    def catalog_for(self, conn_id: str | None) -> SessionCatalog | None:
        return self.catalogs.get(conn_id) if conn_id else None

    def attach(self, conn_id: str, session: Any) -> SessionCatalog:
        cat = SessionCatalog(
            session,
            lambda fn, ok, err: self.app._bg(fn, ok, err, name=f"catalog:{conn_id}"),
            self._catalog_loaded,
            lambda msg: self.app.notify(
                f"No se pudieron cargar sugerencias: {msg}", severity="warning", timeout=8
            ),
            paused=lambda: self.app.run_state is not None or self.app.export_state is not None,
        )
        self.catalogs[conn_id] = cat
        return cat

    def detach(self, conn_id: str) -> None:
        self.catalogs.pop(conn_id, None)

    def invalidate(self, conn_id: str | None = None) -> None:
        for cid, cat in list(self.catalogs.items()):
            if conn_id in (None, cid):
                cat.invalidate()

    def _catalog_loaded(self) -> None:
        ed = self.editor if self.is_open else self.app.active_editor()
        if ed is None or self._awaiting is None:
            return
        if self._awaiting == self._context(ed):
            self.refresh(ed, manual=False, quiet=True)

    # --------------------------------------------------------------- cálculo

    def _context(self, ed: Any) -> tuple[Any, ...]:
        return (id(ed), ed.text, ed.offsets()[2])

    def engine_of(self, ed: Any) -> Engine:
        conn = self.app.connection(ed.conn_id)
        return conn.engine if conn is not None else Engine.MYSQL

    def compute(self, ed: Any) -> list[Completion]:
        cat = self.catalog_for(ed.conn_id) if ed.conn_id in self.app.sessions else None
        before = cat.misses if cat else 0
        text, cursor = ed.text, ed.offsets()[2]
        try:
            items = complete(text, cursor, cat or _NoCatalog(), self.engine_of(ed))
        except Exception:  # noqa: BLE001
            items = []
        self._awaiting = self._context(ed) if cat and cat.misses > before else None
        return items

    def refresh(self, ed: Any, *, manual: bool, quiet: bool = False) -> None:
        items = self.compute(ed)
        if items:
            self.show(ed, items)
            return
        self.close()
        if not manual or quiet:
            return
        if self._awaiting is not None:
            self.app.notify("Cargando metadatos para las sugerencias…")
        else:
            self.app.notify("Sin sugerencias en esta posición")

    # ----------------------------------------------------------------- ventana

    def show(self, ed: Any, items: list[Completion]) -> None:
        if len(self.app.screen_stack) > 1 or getattr(ed, "completion_blocked", False):
            return
        self.editor = ed
        self.replace_start = items[0].replace_start
        self.popup.fill(items)
        width = min(60, max(24, max(len(c.label) + len(c.detail) + 6 for c in items)))
        rows = min(len(items), MAX_ROWS) + 2
        screen = self.app.screen.size
        at = ed.cursor_screen_offset
        x = max(0, min(at.x, screen.width - width - 1))
        y = at.y + 1
        if y + rows > screen.height - 1:
            y = max(0, at.y - rows)
        self.popup.styles.width = width
        self.popup.styles.offset = Offset(x, y)
        self.popup.display = True

    def close(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        self._token += 1
        if self.popup.display:
            self.popup.display = False
        self.editor = None

    def request(self, ed: Any) -> None:
        if getattr(ed, "completion_blocked", False):
            self.app.notify("En modo vim se autocompleta en Insert", severity="warning")
            return
        self.refresh(ed, manual=True)

    # ------------------------------------------------------------------- teclas

    def handle_key(self, ed: Any, event: events.Key) -> bool:
        """True si la ventana abierta consumió la tecla. Cerrada nunca consume nada."""
        if not self.is_open or self.editor is not ed:
            return False
        key = event.key
        if key == "escape":
            self.close()
            return True
        if key in ("tab", "enter"):
            if self.popup.current is None:
                self.close()
                return False
            self.accept(ed)
            return True
        if key in ("up", "down"):
            self.popup.move(-1 if key == "up" else 1)
            return True
        if key in NAV_KEYS:
            self.close()
        return False

    def accept(self, ed: Any) -> None:
        item = self.popup.current
        if item is None:
            self.close()
            return
        doc = ed.document
        cursor = ed.offsets()[2]
        start = min(item.replace_start, cursor)
        result = ed.replace(
            item.insert, doc.get_location_from_index(start), doc.get_location_from_index(cursor)
        )
        if result is not None:
            ed.move_cursor(result.end_location)
        self.expected = ed.offsets()[2]
        self.close()

    def after_delete(self, ed: Any) -> None:
        self.expected = ed.offsets()[2]
        if self.is_open and self.editor is ed:
            self.refresh(ed, manual=False, quiet=True)

    def after_key(self, ed: Any, event: events.Key) -> None:
        typed = bool(event.is_printable and event.character)
        if not typed:
            return
        self.expected = ed.offsets()[2]
        ch = event.character or ""
        ident = ch.isalnum() or ch in "._$"
        if not ident:
            self.close()
        elif self.is_open and self.editor is ed:
            self.refresh(ed, manual=False, quiet=True)
        else:
            self._schedule(ed, dotted=ch == ".")

    def _schedule(self, ed: Any, *, dotted: bool) -> None:
        if self._timer is not None:
            self._timer.stop()
        self._token += 1
        token = self._token
        self._timer = self.app.set_timer(self.delay, lambda: self._fire(ed, token, dotted))

    def _fire(self, ed: Any, token: int, dotted: bool) -> None:
        self._timer = None
        if token != self._token or self.app.active_editor() is not ed:
            return
        text, cursor = ed.text, ed.offsets()[2]
        prefix = IDENT_END.search(text[:cursor])
        if not dotted and (prefix is None or len(prefix.group(0)) < MIN_CHARS):
            return
        self.refresh(ed, manual=False, quiet=True)

    def navigate(self, ed: Any, step: int) -> bool:
        if not self.is_open or self.editor is not ed:
            return False
        self.popup.move(step)
        return True

    def on_selection(self, ed: Any) -> None:
        if self.is_open and self.editor is ed and ed.offsets()[2] != self.expected:
            self.close()

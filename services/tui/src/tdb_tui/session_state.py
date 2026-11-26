# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modelo puro de session.toml: árbol, consolas y pestañas de datos, con lectura y escritura.
"""Estado que la tui recuerda entre ejecuciones (P3).

Sin Textual: dataclasses, `parse_state`/`dump_state` (TOML versionado) y `load_state`/`save_state`
(escritura atómica 0600 por `files.write_atomic`). Un archivo ilegible, de otra versión o con tipos
incorrectos nunca lanza: `load_state` devuelve el estado limpio y el motivo.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tdb_tui.files import write_atomic

SESSION_FILE = "session.toml"
VERSION = 1
Path_ = tuple[str, ...]


MAX_MARKS = 500  # por consola
MAX_TEXT = 2000  # de cada mensaje guardado


@dataclass(frozen=True)
class SavedMark:
    """Marca de una sentencia ya ejecutada; sin tiempos, que al reabrir engañarían."""

    start: int
    end: int
    fp: str
    state: str
    detail: str = ""
    message: str = ""
    warnings: tuple[str, ...] = ()
    rows: int | None = None
    where: str = ""


@dataclass(frozen=True)
class SavedNotice:
    message: str
    severity: str
    title: str = ""
    at: float = 0.0
    conn: str = ""


@dataclass(frozen=True)
class ConsoleState:
    conn: str | None = None
    text: str = ""
    row: int = 0
    col: int = 0
    database: str | None = None
    marks: tuple[SavedMark, ...] = ()


@dataclass(frozen=True)
class DataTabState:
    conn: str
    table: str
    database: str | None = None
    is_view: bool = False
    where: str = ""
    order_by: str = ""
    page: int = 0
    page_size: int = 200
    pending: str = ""


@dataclass(frozen=True)
class SessionState:
    expanded: tuple[Path_, ...] = ()
    has_tree: bool = False
    selected: Path_ | None = None
    consoles: tuple[ConsoleState, ...] = ()
    active_console: int = 0
    data_tabs: tuple[DataTabState, ...] = ()
    active_data: int = 0
    data_visible: bool = False
    notices: tuple[SavedNotice, ...] = ()

    @property
    def empty(self) -> bool:
        return not (self.has_tree or self.consoles or self.data_tabs or self.notices)


def _str(raw: dict[str, Any], key: str, default: str = "") -> str:
    value = raw.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"{key}: se esperaba texto")
    return value


def _opt(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{key}: se esperaba texto")
    return value or None


def _int(raw: dict[str, Any], key: str, default: int, low: int = 0) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value < 10**9:
        raise ValueError(f"{key}: se esperaba un entero válido")
    return value


def _path(value: Any, key: str) -> Path_:
    if not isinstance(value, list) or not all(isinstance(p, str) and p for p in value):
        raise ValueError(f"{key}: se esperaba una lista de textos")
    return tuple(value)


def _tables(raw: dict[str, Any], key: str) -> list[dict[str, Any]]:
    items = raw.get(key, [])
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise ValueError(f"{key}: se esperaba una lista de tablas")
    return items


def _marks(raw: Any) -> tuple[SavedMark, ...]:
    """Lo dañado se descarta solo: perder una marca nunca cuesta las consolas."""
    found = []
    for item in raw if isinstance(raw, list) else []:
        try:
            warnings = item.get("warnings", [])
            rows = item.get("rows")
            if not all(isinstance(w, str) for w in warnings):
                continue
            found.append(
                SavedMark(
                    _int(item, "start", 0),
                    _int(item, "end", 0),
                    _str(item, "fp"),
                    _str(item, "state"),
                    _str(item, "detail"),
                    _str(item, "message"),
                    tuple(warnings),
                    rows if isinstance(rows, int) and not isinstance(rows, bool) else None,
                    _str(item, "where"),
                )
            )
        except (ValueError, TypeError, AttributeError):
            continue
    return tuple(found[:MAX_MARKS])


def _notices(raw: Any) -> tuple[SavedNotice, ...]:
    found = []
    for item in raw if isinstance(raw, list) else []:
        try:
            at = item.get("at", 0.0)
            found.append(
                SavedNotice(
                    _str(item, "message"),
                    _str(item, "severity"),
                    _str(item, "title"),
                    float(at) if isinstance(at, (int, float)) else 0.0,
                    _str(item, "conn"),
                )
            )
        except (ValueError, TypeError, AttributeError):
            continue
    return tuple(found)


def parse_state(text: str) -> SessionState:
    """TOML -> estado; ante cualquier defecto lanza `ValueError` (las claves nuevas se ignoran)."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"TOML inválido: {exc}") from exc
    if raw.get("version") != VERSION:
        raise ValueError(f"versión {raw.get('version')!r} no soportada (esta tui lee {VERSION})")
    tree = raw.get("tree", {})
    if not isinstance(tree, dict):
        raise ValueError("tree: se esperaba una tabla")
    expanded = tree.get("expanded", [])
    if not isinstance(expanded, list):
        raise ValueError("tree.expanded: se esperaba una lista")
    selected = tree.get("selected")
    consoles = tuple(
        ConsoleState(
            _opt(c, "conn"),
            _str(c, "text"),
            _int(c, "row", 0),
            _int(c, "col", 0),
            _opt(c, "database"),
            _marks(c.get("marks")),
        )
        for c in _tables(raw, "consoles")
    )
    tabs = []
    for t in _tables(raw, "data_tabs"):
        table = _str(t, "table")
        conn = _str(t, "conn")
        if not table or not conn:
            raise ValueError("data_tabs: faltan conn o table")
        flag = t.get("is_view", False)
        if not isinstance(flag, bool):
            raise ValueError("is_view: se esperaba true o false")
        tabs.append(
            DataTabState(
                conn,
                table,
                _opt(t, "database"),
                flag,
                _str(t, "where"),
                _str(t, "order_by"),
                _int(t, "page", 0),
                _int(t, "page_size", 200, 1),
                t["pending"] if isinstance(t.get("pending"), str) else "",
            )
        )
    visible = raw.get("data_visible", False)
    if not isinstance(visible, bool):
        raise ValueError("data_visible: se esperaba true o false")
    return SessionState(
        expanded=tuple(_path(p, "tree.expanded") for p in expanded),
        has_tree="tree" in raw,
        selected=_path(selected, "tree.selected") if selected is not None else None,
        consoles=consoles,
        active_console=_int(raw, "active_console", 0),
        data_tabs=tuple(tabs),
        active_data=_int(raw, "active_data", 0),
        data_visible=visible,
        notices=_notices(raw.get("notices")),
    )


def quote(value: str) -> str:
    """Texto TOML básico: escapa `\\`, `"`, controles y U+007F; sustitutos sueltos se cambian."""
    out = ['"']
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\u{code:04x}")
        elif 0xD800 <= code <= 0xDFFF:
            out.append("\\ufffd")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _list(items: list[str]) -> str:
    return "[" + ", ".join(quote(i) for i in items) + "]"


def dump_state(state: SessionState) -> str:
    lines = [f"version = {VERSION}"]
    lines.append(f"active_console = {state.active_console}")
    lines.append(f"active_data = {state.active_data}")
    lines.append(f"data_visible = {'true' if state.data_visible else 'false'}")
    lines.append("")
    lines.append("[tree]")
    if state.selected is not None:
        lines.append(f"selected = {_list(list(state.selected))}")
    lines.append("expanded = [")
    lines += [f"  {_list(list(p))}," for p in state.expanded]
    lines.append("]")
    for c in state.consoles:
        lines += ["", "[[consoles]]"]
        if c.conn:
            lines.append(f"conn = {quote(c.conn)}")
        if c.database:
            lines.append(f"database = {quote(c.database)}")
        lines += [f"row = {c.row}", f"col = {c.col}", f"text = {quote(c.text)}"]
        for m in c.marks:
            lines += ["[[consoles.marks]]", f"start = {m.start}", f"end = {m.end}"]
            lines += [f"fp = {quote(m.fp)}", f"state = {quote(m.state)}"]
            lines += [f"detail = {quote(m.detail)}", f"message = {quote(m.message)}"]
            lines += [f"warnings = {_list(list(m.warnings))}", f"where = {quote(m.where)}"]
            if m.rows is not None:
                lines.append(f"rows = {m.rows}")
    for t in state.data_tabs:
        lines += ["", "[[data_tabs]]", f"conn = {quote(t.conn)}", f"table = {quote(t.table)}"]
        if t.database:
            lines.append(f"database = {quote(t.database)}")
        lines += [
            f"is_view = {'true' if t.is_view else 'false'}",
            f"where = {quote(t.where)}",
            f"order_by = {quote(t.order_by)}",
            f"page = {t.page}",
            f"page_size = {t.page_size}",
        ]
        if t.pending:
            lines.append(f"pending = {quote(t.pending)}")
    for n in state.notices:
        lines += ["", "[[notices]]", f"at = {n.at!r}", f"severity = {quote(n.severity)}"]
        lines += [f"title = {quote(n.title)}", f"conn = {quote(n.conn)}"]
        lines.append(f"message = {quote(n.message)}")
    return "\n".join(lines) + "\n"


def load_state(path: Path) -> tuple[SessionState, str | None]:
    """(estado, error). Sin archivo: limpio sin error; ilegible o inválido: limpio y motivo."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return SessionState(), None
    except (OSError, UnicodeDecodeError) as exc:
        return SessionState(), f"{SESSION_FILE}: no se pudo leer ({exc})"
    try:
        return parse_state(text), None
    except (ValueError, RecursionError) as exc:
        return SessionState(), f"{SESSION_FILE}: {exc}"


def save_state(path: Path, state: SessionState) -> str | None:
    try:
        write_atomic(path, dump_state(state))
    except (OSError, ValueError) as exc:
        return f"no se pudo escribir {SESSION_FILE}: {exc}"
    return None


def forget_state(path: Path) -> str | None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        return f"no se pudo borrar {SESSION_FILE}: {exc}"
    return None

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modo vim del editor: puente entre VimEngine y el TextArea (teclas, reflejo y cambios externos).
"""El motor manda sobre texto, cursor, selección y modo; el TextArea los refleja con ediciones
mínimas. Lo que cambia por fuera (ratón, historial, pegado, autocompletado, saltos entre marcas)
se traduce a teclas del motor en `adopt`, así `u` también lo deshace. El motor no tiene API para
fijar texto ni cursor: si la traducción no reproduce el texto, se crea un motor nuevo.
"""

from __future__ import annotations

from typing import Any

from rich.segment import Segment
from rich.style import Style
from tdb_contracts import Engine
from tdb_vimedit import (
    Beep,
    Event,
    ExecuteRequested,
    Mode,
    QuitRequested,
    SaveRequested,
    VimEngine,
)
from textual import events
from textual.content import Content
from textual.strip import Strip
from textual.widgets.text_area import Selection

from tdb_tui.comment import apply_edits, toggle_edits, type_edits
from tdb_tui.layout import focus_skipping_bars

Pos = tuple[int, int]

LABELS = {
    Mode.NORMAL: "NORMAL",
    Mode.INSERT: "INSERT",
    Mode.VISUAL: "VISUAL",
    Mode.VISUAL_LINE: "V-LINE",
    Mode.REPLACE: "REPLACE",
    Mode.COMMAND: "COMMAND",
}
VISUAL = (Mode.VISUAL, Mode.VISUAL_LINE)
TYPING = (Mode.INSERT, Mode.REPLACE)
MODIFIERS = ("ctrl+", "alt+", "super+", "meta+", "hyper+")
ENGINE_KEYS = frozenset(
    {"escape", "enter", "backspace", "tab", "left", "right", "up", "down"}
    | {"ctrl+r", "ctrl+w", "ctrl+u", "ctrl+v", "ctrl+h", "ctrl+j", "ctrl+m", "ctrl+i", "ctrl+["}
)
TEXTAREA_HISTORY = frozenset({"ctrl+z", "ctrl+y", "super+z", "super+y"})
TEXTAREA_DELETES = frozenset(
    {"ctrl+d", "ctrl+k", "ctrl+shift+k", "alt+delete", "alt+backspace", "ctrl+backspace"}
    | {"super+backspace"}
)
CLOSES_POPUP = frozenset({"escape", "left", "right", "home", "end", "pageup", "pagedown"})
REPLAY_LIMIT = 50_000
BEEP_SECONDS = 0.25


def _prefix(a: str, b: str, limit: int) -> int:
    lo, hi = 0, limit
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if a[lo:mid] == b[lo:mid]:
            lo = mid
        else:
            hi = mid - 1
    return lo


def changed_range(old: str, new: str) -> tuple[int, int, str]:
    """(inicio, fin en `old`, texto nuevo) del único tramo que convierte `old` en `new`."""
    limit = min(len(old), len(new))
    start = _prefix(old, new, limit)
    tail = _prefix(old[::-1], new[::-1], limit - start)
    return start, len(old) - tail, new[start : len(new) - tail]


def location(text: str, offset: int) -> Pos:
    row = text.count("\n", 0, offset)
    return row, offset - (text.rfind("\n", 0, offset) + 1)


def offset_of(text: str, pos: Pos) -> int:
    start = 0
    for _ in range(pos[0]):
        start = text.index("\n", start) + 1
    return start + pos[1]


class VimBridge:
    """Un motor por editor. `shown` es lo último reflejado: si el widget difiere, fue externo."""

    def __init__(self, editor: Any) -> None:
        self.ed = editor
        self.engine = VimEngine()
        self.shown: tuple[str, Selection] = ("", Selection.cursor((0, 0)))
        self._mode: Mode | None = None
        self._range: tuple[int, int] | None = None
        self._warn = ""
        self._timer: Any = None

    # ------------------------------------------------------------------ estado

    @property
    def mode(self) -> Mode:
        return self.engine.mode

    @property
    def visual(self) -> bool:
        return self.engine.mode in VISUAL

    @property
    def label(self) -> str:
        return LABELS[self.engine.mode]

    def claims(self, key: str) -> bool:
        """Teclas que en este estado son del editor aunque la app tenga un atajo prioritario."""
        mode = self.engine.mode
        if key == "ctrl+r":
            return True
        if key == "ctrl+w":
            return mode in TYPING or mode is Mode.COMMAND
        if key == "escape":
            return mode is not Mode.NORMAL or bool(self.engine.pending)
        return False

    def reset(self) -> None:
        """Motor nuevo en Normal sobre lo que muestra el widget (sin tocar el texto)."""
        self.engine = VimEngine(self._widget_text(), self.ed.selection.end)
        self._range = None
        self.apply()

    def close(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        self.ed.remove_class("-beep")
        self.ed.border_subtitle = None

    def _widget_text(self) -> str:
        return "\n".join(self.ed.document.lines)

    # ------------------------------------------------------------------ teclas

    def _token(self, event: events.Key) -> str | None:
        key, mode = event.key, self.engine.mode
        if event.is_printable and event.character and not any(m in key for m in MODIFIERS):
            return event.character
        if key in ENGINE_KEYS:
            return key
        if key in ("home", "end"):
            if mode in TYPING:
                return key
            return None if mode is Mode.COMMAND else ("0" if key == "home" else "$")
        if key == "delete" and (mode is Mode.NORMAL or mode in VISUAL):
            return "x"
        return None

    def handle_key(self, event: events.Key) -> None:
        """Consume la tecla o la deja burbujear a los atajos; TextArea nunca escribe solo."""
        self.adopt()
        ed, key, mode = self.ed, event.key, self.engine.mode
        event.prevent_default()
        ctl = ed.completer
        inserting = mode is Mode.INSERT
        if ctl is not None and ctl.is_open:
            if inserting and key in ("tab", "enter", "up", "down") and ctl.handle_key(ed, event):
                event.stop()
                self.adopt()
                return
            if key in CLOSES_POPUP:
                ctl.close()
        idle = not self.engine.pending and (mode is Mode.NORMAL or mode in VISUAL)
        if key in ("tab", "shift+tab") and idle:
            event.stop()
            focus_skipping_bars(ed.screen, forward=key == "tab")
            return
        if key in TEXTAREA_HISTORY:
            event.stop()
            self.flash("En vim: u deshace y ctrl+r rehace (modo Normal)")
            return
        if key in TEXTAREA_DELETES and (mode is Mode.NORMAL or mode in VISUAL):
            event.stop()
            self.flash()
            return
        token = self._token(event)
        if token is None:
            if mode is Mode.COMMAND:  # un atajo de TextArea editaría con la línea abierta
                event.stop()
            return
        event.stop()
        self.feed(token)
        if ctl is None:
            return
        if self.engine.mode is not Mode.INSERT:
            ctl.close()
        elif inserting:
            if event.is_printable and token == event.character:
                ctl.after_key(ed, event)
            elif key in ("backspace", "ctrl+h", "ctrl+w", "ctrl+u"):
                ctl.after_delete(ed)

    def paste_command(self, text: str) -> None:
        """Pegado del terminal con la línea de comandos abierta: entra su primera línea."""
        for ch in text.split("\n", 1)[0]:
            if ch.isprintable():
                self.feed(ch)

    def feed(self, key: str) -> None:
        visual = self.visual
        selected = self.ed.offsets()[:2] if visual else None
        command = self.engine.cmdline if self.engine.mode is Mode.COMMAND else ""
        result = self.engine.feed(key)
        if self.engine.mode is Mode.COMMAND:
            if visual:
                self._range = selected
            elif not self.engine.cmdline.startswith("'<,'>"):
                self._range = None
        self._warn = ""
        self.apply()
        self._dispatch(result, command)
        if self.engine.mode is not Mode.COMMAND:
            self._range = None

    def _dispatch(self, result: list[Event], command: str) -> None:
        app: Any = self.ed.app
        for item in result:
            if isinstance(item, SaveRequested):
                app.vim_save(self.ed)
            elif isinstance(item, QuitRequested):
                app.vim_quit(self.ed, item.force)
            elif isinstance(item, ExecuteRequested):
                app.vim_run(self.ed, self._range if command.startswith("'<,'>") else None)
            elif isinstance(item, Beep):
                self.flash()

    # ------------------------------------------------------------------ motor -> widget

    def _selection(self) -> Selection:
        engine = self.engine
        cursor, marked = engine.cursor, engine.selection
        if marked is None:
            return Selection.cursor(cursor)
        first, last = marked
        lines = self.ed.document.lines
        if engine.mode is Mode.VISUAL_LINE:
            start, end = (first[0], 0), (last[0], len(lines[last[0]]))
            forward = cursor[0] == last[0]
        else:
            start = first
            row, col = last
            if col < len(lines[row]):
                end = (row, col + 1)
            else:
                end = (row + 1, 0) if row + 1 < len(lines) else last
            forward = cursor == last
        return Selection(start, end) if forward else Selection(end, start)

    def apply(self) -> None:
        """Refleja texto (solo el tramo cambiado), selección, modo e indicadores."""
        ed = self.ed
        old, new = self._widget_text(), self.engine.text
        if old != new:
            start, end, insert = changed_range(old, new)
            ed.history.checkpoint()
            ed.replace(
                insert, location(old, start), location(old, end), maintain_selection_offset=False
            )
            if self._widget_text() != new:  # saltos de línea que el widget separa de otro modo
                self.engine = VimEngine(self._widget_text(), ed.selection.end)
        selection = self._selection()
        if ed.selection != selection:
            ed.selection = selection
        self.shown = (self._widget_text(), ed.selection)
        self._chrome()

    def _chrome(self) -> None:
        ed, engine = self.ed, self.engine
        if engine.mode is not self._mode:
            self._mode = engine.mode
            ed.apply_app_theme()
            refresh = getattr(ed.app, "refresh_context_bar", None)
            if refresh is not None:
                refresh()
        if engine.mode is Mode.COMMAND:
            text = f"{engine.cmdkind}{engine.cmdline}▏"
            room = max(ed.size.width - 6, 12)
            if len(text) > room:
                text = "…" + text[-(room - 1) :]
        else:
            parts = [self._warn or engine.message]
            if engine.recording:
                parts.append(f"grabando @{engine.recording}")
            parts.append(engine.pending)
            text = "  ".join(p for p in parts if p)
        ed.border_subtitle = Content(text) if text else None
        if ed.visual_cursor_moved(engine.cursor if self.visual else None):
            ed.refresh()

    def flash(self, message: str = "") -> None:
        """Aviso sin sonido: mensaje al pie del editor y un parpadeo breve."""
        self._warn = message or self.engine.message or "Tecla sin efecto en vim"
        self._chrome()
        self.ed.add_class("-beep")
        if self._timer is not None:
            self._timer.stop()
        self._timer = self.ed.set_timer(BEEP_SECONDS, lambda: self.ed.remove_class("-beep"))

    # ------------------------------------------------------------------ widget -> motor

    def adopt(self) -> None:
        """Lleva al motor lo que cambió en el widget sin pasar por él."""
        if self.ed.mouse_selecting:
            return
        text, selection = self._widget_text(), self.ed.selection
        if (text, selection) == self.shown:
            return
        if text != self.engine.text:
            typing = self.engine.mode in TYPING
            self._replay_text(text)
            if typing and self.engine.mode is Mode.NORMAL and selection.is_empty:
                self._insert_at(*selection.end)  # editar por fuera no saca de Insert
        self._place(selection)
        self.apply()

    def _keys(self, *keys: str) -> None:
        for key in keys:
            self.engine.feed(key)

    def _rebuild(self, text: str) -> None:
        """Último recurso: motor nuevo (se pierden deshacer y registros)."""
        self.engine = VimEngine(text, self.ed.selection.end)

    def _to_normal(self) -> None:
        for _ in range(3):
            if self.engine.mode is Mode.NORMAL and not self.engine.pending:
                return
            self._keys("escape")

    def _goto(self, row: int, col: int) -> None:
        self._keys(*f"{row + 1}G", *f"{col + 1}|")

    def _insert_at(self, row: int, col: int) -> None:
        length = len(self.engine.text.split("\n")[row])
        if col >= length:
            self._goto(row, max(length - 1, 0))
            self._keys("A")
        else:
            self._goto(row, col)
            self._keys("i")

    def _pending_edit(self, target: str) -> tuple[int, Pos, str]:
        """(inicio, posición donde termina el tramo viejo, texto a poner) hacia `target`."""
        old = self.engine.text
        start, end, insert = changed_range(old, target)
        if "\n" in insert:  # Enter recorta la sangría del resto de la línea: se reescribe
            stop = old.find("\n", end)
            stop = len(old) if stop < 0 else stop
            insert += old[end:stop]
            end = stop
        return start, location(old, end), insert

    def _replay_text(self, target: str) -> None:
        """Teclea en el motor la edición externa: borrar hacia atrás y escribir lo nuevo.

        En Insert y con el cursor al final del tramo (autocompletado) sigue la misma sesión.
        """
        start, end, insert = self._pending_edit(target)
        if len(insert) + abs(len(target) - len(self.engine.text)) > REPLAY_LIMIT:
            self._rebuild(target)
            return
        own = self.engine.mode is not Mode.INSERT or self.engine.cursor != end
        if own:
            self._to_normal()
            start, end, insert = self._pending_edit(target)
            self._insert_at(*end)
        goal = location(self.engine.text, start)
        budget = REPLAY_LIMIT
        while self.engine.cursor > goal and budget:
            before = self.engine.cursor
            self._keys("backspace")
            budget -= 1
            if self.engine.cursor == before:
                break
        at = offset_of(self.engine.text, self.engine.cursor)
        if at > start or not budget:
            self._rebuild(target)
            return
        for ch in target[at : start + len(insert)]:
            if ch == "\n":
                self._keys("enter")
                while self.engine.cursor[1] > 0:
                    self._keys("backspace")
            elif ch.isprintable():
                self._keys(ch)
            else:
                self._keys("ctrl+v", ch)
        if own:
            self._keys("escape")
        if self.engine.text != target:
            self._rebuild(target)

    def _place(self, selection: Selection) -> None:
        """Cursor o selección del widget (ratón, saltos, historial) como cursor o Visual."""
        engine = self.engine
        anchor, head = selection
        if anchor == head:
            if engine.cursor == head and (
                engine.mode is Mode.INSERT or (engine.mode is Mode.NORMAL and not engine.pending)
            ):
                return
            typing = engine.mode in TYPING
            self._to_normal()
            if typing:
                self._insert_at(*head)
            else:
                self._goto(*head)
            return
        if engine.mode in VISUAL and self._selection() == selection:
            return
        self._to_normal()
        lines = self.engine.text.split("\n")
        low, high = sorted(selection)
        if high[1] > 0:
            high = (high[0], high[1] - 1)
        else:
            high = (high[0] - 1, len(lines[high[0] - 1]))
        first, second = (low, high) if anchor < head else (high, low)
        swap = first[1] >= len(lines[first[0]]) > 0 and second[1] < len(lines[second[0]])
        if swap:  # `v` no puede empezar sobre el salto de línea: se ancla desde el otro extremo
            first, second = second, first
        self._goto(*first)
        self._keys("v", *f"{second[0] + 1}G")
        if second[1] >= len(lines[second[0]]) > 0:
            self._keys("$")
        else:
            self._keys(*f"{second[1] + 1}|")
        if swap:
            self._keys("o")

    # ------------------------------------------------------------------ comentar

    def toggle_comment(self, db: Engine | None) -> None:
        """ctrl+/: un solo `u` lo deshace. Normal baja una línea, Insert baja y sigue en
        Insert, y Visual vuelve a Normal en la primera línea del tramo."""
        self.adopt()
        mode = self.engine.mode
        (row, col), marked = self.engine.cursor, self.engine.selection
        first, last = (marked[0][0], marked[1][0]) if marked else (row, row)
        self._to_normal()
        lines = self.engine.text.split("\n")
        edits = toggle_edits(lines, first, last, db)
        type_edits(self.engine, edits)
        lines = apply_edits(lines, edits)
        if self.engine.text != (target := "\n".join(lines)):
            self._rebuild(target)
        if marked:
            row, col = first, len(lines[first]) - len(lines[first].lstrip())
        else:
            row = min(row + 1, len(lines) - 1)
        if mode is Mode.INSERT:
            self._insert_at(row, col)
        else:
            self._goto(row, col)
            if mode is Mode.REPLACE:
                self._keys("R")
        self.apply()

    # ------------------------------------------------------------------ cursor en Visual

    def paint_cursor(self, strip: Strip, y: int, style: Style) -> Strip:
        """En Visual el cursor va sobre el carácter (TextArea lo pondría uno a la derecha)."""
        ed = self.ed
        offset = ed.wrapped_document.location_to_offset(self.engine.cursor)
        if offset.y - ed.scroll_offset.y != y:
            return strip
        x = ed.gutter_width + offset.x - ed.scroll_offset.x
        if not ed.gutter_width <= x < strip.cell_length:
            return strip
        cell = [Segment(s.text, (s.style or Style()) + style) for s in strip.crop(x, x + 1)]
        return Strip.join([strip.crop(0, x), Strip(cell, 1), strip.crop(x + 1, strip.cell_length)])

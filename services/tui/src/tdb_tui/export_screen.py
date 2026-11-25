# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modal de «Exportar todo el resultado»: formato, ruta y confirmación al sobrescribir.
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, Label, RadioSet, Static

from tdb_tui.screens import BaseModal, ChoiceModal
from tdb_tui.ui import KEY_ENTER, KEY_ESC, ActionButton, Choice, title_text

FORMATS = ("csv", "json", "ndjson")


@dataclass(frozen=True)
class ExportChoice:
    fmt: str
    path: Path
    overwrite: bool


def with_extension(path: str, fmt: str) -> str:
    """Cambia la extensión conocida (csv/json/ndjson) por la del formato; otra queda igual."""
    head, dot, ext = path.rpartition(".")
    if dot and ext.lower() in FORMATS and "/" not in ext:
        return f"{head}.{fmt}"
    return path


class ExportAllModal(BaseModal):
    """Pide formato y ruta; `dismiss(ExportChoice)` o `None` si se cancela."""

    DEFAULT_CSS = """
    ExportAllModal #ea-error { color: $tdb-bad; height: auto; }
    ExportAllModal #ea-sql { height: auto; max-height: 6; padding: 0 1; background: $background;
        border-left: thick $primary; margin-bottom: 1; }
    ExportAllModal RadioSet { layout: horizontal; height: auto; border: none; }
    ExportAllModal RadioSet:focus { border: none; }

    """

    def __init__(self, directory: Path, name_for: str, sql: str, fmt: str = "csv") -> None:
        super().__init__()
        self._dir = directory
        self._stem = name_for
        self._sql = sql
        self._fmt = fmt if fmt in FORMATS else "csv"
        self._auto = self._default(self._fmt)

    def _default(self, fmt: str) -> str:
        return str(self._dir / f"{self._stem}.{fmt}")

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(
                title_text(self, "export", "Exportar todo el resultado"),
                classes="title",
                markup=False,
            )
            yield Static(" ".join(self._sql.split())[:200], id="ea-sql", markup=False)
            with RadioSet(id="ea-fmt"):
                for f in FORMATS:
                    yield Choice(f, value=f == self._fmt, id=f"ea-{f}")
            yield Input(self._auto, id="ea-path")
            yield Static("", id="ea-error", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Cancelar", KEY_ESC, id="ea-cancel")
                yield ActionButton("Exportar", KEY_ENTER, id="ea-ok", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#ea-path", Input).focus()

    @property
    def fmt(self) -> str:
        return self._fmt

    @on(RadioSet.Changed, "#ea-fmt")
    def _fmt_changed(self, event: RadioSet.Changed) -> None:
        fmt = str(event.pressed.label)
        if fmt == self._fmt:
            return
        box = self.query_one("#ea-path", Input)
        box.value = with_extension(box.value, fmt)
        self._fmt = fmt

    def _error(self, text: str) -> None:
        self.query_one("#ea-error", Static).update(text)

    @on(Input.Submitted, "#ea-path")
    @on(Button.Pressed, "#ea-ok")
    def submit(self) -> None:
        raw = self.query_one("#ea-path", Input).value.strip()
        if not raw:
            self._error("Escribe una ruta de archivo")
            return
        path = Path(raw).expanduser()
        if path.is_dir():
            self._error("La ruta es un directorio: añade el nombre del archivo")
            return
        if path.exists() or path.is_symlink():
            self.app.push_screen(
                ChoiceModal(
                    "El archivo ya existe",
                    f"{path}\n¿Sobrescribirlo?",
                    "Sobrescribir",
                    "Cancelar",
                ),
                lambda yes: self._overwrite_answer(path, bool(yes)),
            )
            return
        self.dismiss(ExportChoice(self._fmt, path, False))

    def _overwrite_answer(self, path: Path, yes: bool) -> None:
        if yes:
            self.dismiss(ExportChoice(self._fmt, path, True))

    @on(Button.Pressed, "#ea-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)

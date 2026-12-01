# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pantallas modales de la tui: contraseña, confirmación, bloqueo, elección y ayuda.
from __future__ import annotations

from collections.abc import Mapping, Sequence

from rich.text import Text
from tdb_session.api import PasswordAnswer
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, Static

from tdb_tui.flow import Gate, GateKind, accepts
from tdb_tui.keymap import KEYMAP, help_rows
from tdb_tui.ui import KEY_ENTER, KEY_ESC, ActionButton, Check, muted, sql_block, title_text

MAX_LISTED = 15


class BaseModal(ModalScreen):
    """Tarjeta centrada: borde redondeado, título con icono, cuerpo con scroll y botones planos."""

    DEFAULT_CSS = """
    BaseModal { align: center middle; background: $background 70%; }
    BaseModal > Vertical { width: 76; max-width: 100%; height: auto; max-height: 100%;
        border: round $primary; background: $surface; padding: 1 2; overflow-y: auto; }
    BaseModal .title { width: 100%; text-style: bold; color: $tdb-info; margin-bottom: 1; }
    BaseModal .body { height: auto; max-height: 40vh; }
    BaseModal .buttons { dock: bottom; height: 2; padding-top: 1; align-horizontal: right; }
    BaseModal .buttons Button { margin-left: 1; }
    BaseModal .muted { color: $tdb-muted; }
    BaseModal #keymap-error { color: $tdb-bad; margin-bottom: 1; }
    """
    BINDINGS = [Binding("escape", "cancel", "Cancelar")]

    def action_cancel(self) -> None:
        self.dismiss(None)


class PasswordModal(BaseModal):
    """Contraseña con campo oculto y casilla «Recordar»; el valor no se guarda ni se muestra."""

    def __init__(self, connection_name: str) -> None:
        super().__init__()
        self._conn_name = connection_name

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(
                title_text(self, "lock", f"Contraseña para {self._conn_name}"),
                classes="title",
                markup=False,
            )
            yield Input(password=True, id="pw", placeholder="contraseña")
            yield Check("Recordar en el llavero", False, id="remember")
            with Horizontal(classes="buttons"):
                yield ActionButton("Cancelar", KEY_ESC, id="cancel")
                yield ActionButton("Conectar", KEY_ENTER, id="ok", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#pw", Input).focus()

    def _finish(self, ok: bool) -> None:
        box = self.query_one("#pw", Input)
        answer = (
            PasswordAnswer(box.value, self.query_one("#remember", Checkbox).value) if ok else None
        )
        box.value = ""
        self.dismiss(answer)

    @on(Input.Submitted, "#pw")
    def _submitted(self) -> None:
        self._finish(True)

    @on(Button.Pressed, "#ok")
    def _ok(self) -> None:
        self._finish(True)

    @on(Button.Pressed, "#cancel")
    def _cancel(self) -> None:
        self._finish(False)

    def action_cancel(self) -> None:
        self._finish(False)


SEVERITY_CLASS = {
    GateKind.ALLOW: "sev-allow",
    GateKind.CONFIRM: "sev-confirm",
    GateKind.TYPING: "sev-typing",
    GateKind.BLOCK: "sev-block",
}


class ConfirmRunModal(BaseModal):
    """Lista las sentencias y riesgos; con texto de confirmación exige teclearlo exacto."""

    DEFAULT_CSS = """
    ConfirmRunModal #stmts { height: auto; max-height: 30vh; background: $background;
        border-left: thick $primary; padding: 0 1; }
    ConfirmRunModal .reason { height: auto; margin-top: 1; padding: 0 1; background: $background;
        border-left: thick $tdb-warn; color: $tdb-warn; }
    ConfirmRunModal .sev-allow { border-left: thick $tdb-ok; color: $tdb-ok; }
    ConfirmRunModal .sev-typing { border-left: thick $tdb-orange; color: $tdb-orange; }
    ConfirmRunModal .sev-block { border-left: thick $tdb-bad; color: $tdb-bad; }
    ConfirmRunModal #prompt { margin-top: 1; }
    """

    def __init__(self, plan, gate: Gate, env_name: str = "", danger: bool | None = None) -> None:
        super().__init__()
        self._plan = plan
        self._gate = gate
        self._env = env_name
        self.danger = gate.kind is GateKind.TYPING if danger is None else danger

    def compose(self) -> ComposeResult:
        typing = self._gate.kind is GateKind.TYPING
        lines = Text()
        for i, st in enumerate(self._plan.statements[:MAX_LISTED], 1):
            risks = ",".join(r.value for r in st.risks) or "-"
            if i > 1:
                lines.append("\n")
            lines.append(f"{i}. ", style=muted(self))
            lines.append(f"[{st.kind.value}] ", style="bold")
            lines.append(f"({risks}) ", style=muted(self))
            lines.append_text(sql_block(self, st.text, limit=90))
        extra = len(self._plan.statements) - MAX_LISTED
        if extra > 0:
            lines.append(f"\n... y {extra} más", style=muted(self))
        severity = SEVERITY_CLASS.get(self._gate.kind, "sev-confirm")
        with Vertical():
            where = f" en {self._env}" if self._env else ""
            glyph = "block" if self.danger else "warn"
            yield Label(
                title_text(self, glyph, f"Confirmar ejecución{where}"),
                classes="title",
                markup=False,
            )
            with VerticalScroll(id="stmts"):
                yield Static(lines, id="list", markup=False)
            for reason in self._gate.reasons:
                yield Static(f"Motivo: {reason}", classes=f"reason {severity}", markup=False)
            if typing:
                yield Static(f"Escribe exactamente: {self._gate.text}", id="prompt", markup=False)
                yield Input(id="typed", placeholder=self._gate.text or "")
            with Horizontal(classes="buttons"):
                yield ActionButton("Cancelar", KEY_ESC, id="cancel")
                yield ActionButton(
                    "Ejecutar",
                    KEY_ENTER,
                    id="confirm",
                    variant="error" if self.danger else "primary",
                    disabled=typing,
                )

    def on_mount(self) -> None:
        if self._gate.kind is GateKind.TYPING:
            self.query_one("#typed", Input).focus()
        else:
            self.query_one("#confirm", Button).focus()

    def _typed(self) -> str | None:
        if self._gate.kind is not GateKind.TYPING:
            return ""
        return self.query_one("#typed", Input).value

    @on(Input.Changed, "#typed")
    def _changed(self, event: Input.Changed) -> None:
        self.query_one("#confirm", Button).disabled = not accepts(self._gate, event.value)

    @on(Input.Submitted, "#typed")
    def _submitted(self, event: Input.Submitted) -> None:
        if accepts(self._gate, event.value):
            self.dismiss(event.value)

    @on(Button.Pressed, "#confirm")
    def _confirm(self) -> None:
        typed = self._typed()
        if accepts(self._gate, typed):
            self.dismiss(typed)

    @on(Button.Pressed, "#cancel")
    def _cancel(self) -> None:
        self.dismiss(None)


class BlockedModal(BaseModal):
    DEFAULT_CSS = """
    BlockedModal #reasons { height: auto; padding: 0 1; background: $background;
        border-left: thick $tdb-bad; color: $tdb-bad; }
    """

    def __init__(self, reasons: Sequence[str]) -> None:
        super().__init__()
        self._reasons = tuple(reasons) or ("sin motivo informado",)

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(
                title_text(self, "block", "Ejecución bloqueada por la política"),
                classes="title",
                markup=False,
            )
            with VerticalScroll(classes="body", can_focus=False):
                yield Static("\n".join(f"- {r}" for r in self._reasons), id="reasons", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Cerrar", KEY_ESC, id="close", variant="primary")

    @on(Button.Pressed, "#close")
    def _close(self) -> None:
        self.dismiss(None)


class ChoiceModal(BaseModal):
    """Pregunta Sí/No; con `danger` el botón de confirmar es rojo y el foco queda en «No»."""

    def __init__(
        self, title: str, message: str, yes: str = "Sí", no: str = "No", *, danger: bool = False
    ) -> None:
        super().__init__()
        self._title, self._message, self._yes, self._no = title, message, yes, no
        self._danger = danger

    def on_mount(self) -> None:
        if self._danger:
            self.query_one("#no", Button).focus()

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title_text(self, "ask", self._title), classes="title", markup=False)
            with VerticalScroll(classes="body", can_focus=False):
                yield Static(self._message, id="msg", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton(self._no, KEY_ESC, id="no")
                yield ActionButton(
                    self._yes, id="yes", variant="error" if self._danger else "primary"
                )

    def action_cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#yes")
    def _yes_pressed(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#no")
    def _no_pressed(self) -> None:
        self.dismiss(False)


class HelpModal(BaseModal):
    DEFAULT_CSS = """
    HelpModal .body { max-height: 55vh; }
    HelpModal #note { color: $tdb-muted; margin-top: 1; }
    """
    BINDINGS = [
        *BaseModal.BINDINGS,
        Binding("up", "scroll('up')", show=False),
        Binding("down", "scroll('down')", show=False),
        Binding("pageup", "scroll('page_up')", show=False),
        Binding("pagedown", "scroll('page_down')", show=False),
    ]

    def on_mount(self) -> None:
        self.query_one("#close", Button).focus()

    def action_scroll(self, how: str) -> None:
        body = self.query_one(".body", VerticalScroll)
        {
            "up": body.scroll_up,
            "down": body.scroll_down,
            "page_up": body.scroll_page_up,
            "page_down": body.scroll_page_down,
        }[how]()

    def __init__(
        self, keymap: Mapping[str, tuple[str, ...]] | None = None, error: str | None = None
    ) -> None:
        super().__init__()
        self._keymap = keymap if keymap is not None else KEYMAP
        self._error = error

    def compose(self) -> ComposeResult:
        rows = "\n".join(f"{desc:<28}{keys}" for keys, desc in help_rows(self._keymap))
        note = (
            "ctrl+enter y cmd+enter dependen de la terminal; f5 y ctrl+e funcionan siempre.\n"
            "Paleta de comandos: ctrl+p. Clic derecho: menú contextual.\n"
            "Comentar: ctrl+/ alterna -- (// en MongoDB) en la línea o la selección, también\n"
            "  en vim (u lo deshace). Si tu terminal no lo envía, usa el clic derecho.\n"
            "Menús: flechas, Enter, Esc, derecha/izquierda para submenús y la letra subrayada.\n"
            "Base activa: clic en la barra sobre el editor o f4 (escribe una letra para saltar).\n"
            "Árbol: Enter o doble clic abre una tabla; / o ctrl+f busca (en modo normal "
            "basta escribir).\n"
            "  ⇤ en su cabecera, clic derecho o ctrl+b lo ocultan; la tira ⇥ lo muestra.\n"
            "Paneles: el color del borde y ▌ marcan el foco; tab o alt+h/j/k/l saltan entre\n"
            "  ellos (en Datos, alt+k y alt+j van a los filtros y a la cuadrícula).\n"
            "Modo vim (alt+v), por panel (el editor sigue las teclas de vim):\n"
            "  Árbol       j k bajar y subir, h colapsar o ir al padre, l expandir o entrar,\n"
            "              enter u o abrir, gg G, ctrl+d ctrl+u, contadores (5j);\n"
            "              / o ctrl+f buscar, Enter vuelve al árbol, n N, esc cierra.\n"
            "  Resultados  h j k l, gg G, 0 ^ $, ctrl+d ctrl+u, contadores, y celda, yy fila,\n"
            "              s ordenar (c y C siguen copiando). Solo lectura.\n"
            "  Datos       las de Resultados sin s; i a enter editar, u deshacer la celda,\n"
            "              dd borrar la fila (otra vez la recupera), o insertar; ctrl+s envía.\n"
            "Conexiones: alt+c abre el gestor; clic derecho en el árbol edita, duplica y elimina.\n"
            "Datos: F2, Enter o doble clic edita; Enter confirma, Esc cancela, ctrl+0 NULL.\n"
            "  Submit (ctrl+s) envía tras la vista previa; Revert (ctrl+z) descarta.\n"
            "  Solo lectura: sin clave primaria, vistas, ambiente read_only y valores anidados.\n"
            "Buscador: flechas recorren, Enter abre, alt+m modo, alt+l carga la base activa.\n"
            "Divisores: arrastra con el ratón; con foco, flechas, shift+flechas y Home.\n"
            "Autocompletado: esquemas de PostgreSQL, subconsultas y CTE son mejor esfuerzo.\n"
            "Se ejecuta lo resaltado (selección o sentencia del cursor).\n"
            "Margen: spinner corriendo, ● en cola, ⚠ confirmar, advertencias o 0 filas, ✓ bien, "
            "✗ error, ⊘ cancelada, 🛡 bloqueada.\n"
            "  alt+n y alt+p saltan a la siguiente o anterior sentencia con ✗ o ⚠ (cíclico); "
            "alt+i abre\n"
            "  el detalle de la marca (mensaje, advertencias, filas, tiempo, conexión y base). "
            "]/[ y ctrl+k\n"
            "  no se usan: escriben texto o borran hasta el fin de línea en el editor."
        )
        with Vertical():
            yield Label(title_text(self, "help", "Atajos"), classes="title", markup=False)
            if self._error:
                yield Static(
                    f"Error en keymap.toml, se usan los atajos de fábrica:\n{self._error}",
                    id="keymap-error",
                    markup=False,
                )
            with VerticalScroll(classes="body", can_focus=False):
                yield Static(rows, id="keys", markup=False)
                yield Static(note, id="note", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Cerrar", KEY_ESC, id="close", variant="primary")

    @on(Button.Pressed, "#close")
    def _close(self) -> None:
        self.dismiss(None)

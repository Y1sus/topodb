# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Gestor de conexiones, ambientes y políticas y sus diálogos (nombre, eliminar, importar).
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from rich.text import Text
from tdb_config import folder_tree, policy_templates
from tdb_contracts import Connection
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.suggester import SuggestFromList
from textual.widgets import Button, Checkbox, Input, Label, OptionList, Select, Static, Tree
from textual.widgets.option_list import Option

from tdb_tui.conn_model import (
    EnvRequest,
    below_floor,
    rules_lines,
    summary_lines,
)
from tdb_tui.screens import BaseModal, ChoiceModal
from tdb_tui.ui import KEY_ENTER, KEY_ESC, ActionButton, Check, title_text

NEW_POLICY = "__new__"
NO_TEMPLATE = "__none__"
TEMPLATE_LABEL = {
    "open": "open (sin reglas)",
    "strict": "strict (bloquea lo destructivo)",
    "read_only": "read_only (solo lectura)",
}


class PromptModal(BaseModal):
    """Pide un texto (nombre, carpeta); `dismiss(texto)` o `None`. `check` devuelve el error."""

    DEFAULT_CSS = """
    PromptModal #pm-error { color: $tdb-bad; height: 1; }
    PromptModal #pm-hint { color: $tdb-muted; height: auto; }
    """

    def __init__(
        self,
        title: str,
        label: str,
        value: str = "",
        *,
        suggestions: Sequence[str] = (),
        hint: str = "",
        ok: str = "Aceptar",
        check: Callable[[str], str | None] | None = None,
        allow_empty: bool = False,
    ) -> None:
        super().__init__()
        self._title, self._label, self._value = title, label, value
        self._suggestions = list(suggestions)
        self._hint, self._ok, self._check = hint, ok, check
        self._allow_empty = allow_empty

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title_text(self, "ask", self._title), classes="title", markup=False)
            yield Label(self._label, markup=False)
            yield Input(
                self._value,
                id="pm-input",
                suggester=(
                    SuggestFromList(self._suggestions, case_sensitive=False)
                    if self._suggestions
                    else None
                ),
            )
            yield Static("", id="pm-error", markup=False)
            if self._hint:
                yield Static(self._hint, id="pm-hint", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Cancelar", KEY_ESC, id="pm-cancel")
                yield ActionButton(self._ok, KEY_ENTER, id="pm-ok", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#pm-input", Input).focus()

    @on(Input.Submitted, "#pm-input")
    @on(Button.Pressed, "#pm-ok")
    def _submit(self) -> None:
        text = self.query_one("#pm-input", Input).value.strip()
        error = None
        if not text and not self._allow_empty:
            error = "obligatorio"
        elif self._check is not None:
            error = self._check(text)
        if error:
            self.query_one("#pm-error", Static).update(error)
            return
        self.dismiss(text)

    @on(Button.Pressed, "#pm-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)


@dataclass(frozen=True)
class DeleteChoice:
    forget_password: bool


class DeleteModal(BaseModal):
    """Confirma eliminar una conexión; en producción exige escribir su nombre exacto."""

    DEFAULT_CSS = """
    DeleteModal #dm-prompt { margin-top: 1; }
    DeleteModal #dm-body { height: auto; max-height: 14; }
    """

    def __init__(
        self, conn: Connection, lines: Sequence[str], *, need_name: bool, can_forget: bool
    ) -> None:
        super().__init__()
        self._conn = conn
        self._lines = list(lines)
        self._need_name = need_name
        self._can_forget = can_forget

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(
                title_text(self, "warn", f"Eliminar «{self._conn.name}»"),
                classes="title",
                markup=False,
            )
            with VerticalScroll(id="dm-body", can_focus=False):
                yield Static("\n".join(self._lines), markup=False)
            if self._can_forget:
                yield Check(
                    "Borrar también la contraseña guardada del llavero", True, id="dm-forget"
                )
            if self._need_name:
                yield Static(
                    f"Producción: escribe exactamente el nombre: {self._conn.name}",
                    id="dm-prompt",
                    markup=False,
                )
                yield Input(id="dm-typed", placeholder=self._conn.name)
            with Horizontal(classes="buttons"):
                yield ActionButton("Cancelar", KEY_ESC, id="dm-cancel")
                yield ActionButton(
                    "Eliminar", id="dm-ok", variant="error", disabled=self._need_name
                )

    def on_mount(self) -> None:
        if self._need_name:
            self.query_one("#dm-typed", Input).focus()
        else:
            self.query_one("#dm-cancel", Button).focus()

    @on(Input.Changed, "#dm-typed")
    def _typed(self, event: Input.Changed) -> None:
        self.query_one("#dm-ok", Button).disabled = event.value != self._conn.name

    def _confirm(self) -> None:
        if self._need_name and self.query_one("#dm-typed", Input).value != self._conn.name:
            return
        forget = self._can_forget and self.query_one("#dm-forget", Checkbox).value
        self.dismiss(DeleteChoice(bool(forget)))

    @on(Input.Submitted, "#dm-typed")
    def _submitted(self) -> None:
        self._confirm()

    @on(Button.Pressed, "#dm-ok")
    def _ok(self) -> None:
        self._confirm()

    @on(Button.Pressed, "#dm-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)


class InfoModal(BaseModal):
    DEFAULT_CSS = "InfoModal .body { max-height: 30; }"

    def __init__(self, title: str, message: str, icon: str = "info") -> None:
        super().__init__()
        self._title, self._message, self._icon = title, message, icon

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(title_text(self, self._icon, self._title), classes="title", markup=False)
            with VerticalScroll(classes="body", can_focus=False):
                yield Static(self._message, id="info", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Cerrar", KEY_ESC, id="info-close", variant="primary")

    @on(Button.Pressed, "#info-close")
    def _close(self) -> None:
        self.dismiss(None)


class ConnectionManager(BaseModal):
    """Gestor: carpetas y conexiones a la izquierda, detalle y acciones a la derecha."""

    DEFAULT_CSS = """
    ConnectionManager > Vertical { width: 100%; height: 100%; }
    ConnectionManager #cm-main { height: 1fr; }
    ConnectionManager #cm-tree { width: 40; height: 100%; border: round $panel; }
    ConnectionManager #cm-tree:focus { border: round $primary; }
    ConnectionManager #cm-detail {
        width: 1fr; height: 100%; border: round $panel; padding: 0 1;
    }
    ConnectionManager #cm-actions {
        layout: grid; height: 3; grid-size: 3; grid-gutter: 0 1; margin-top: 1;
    }
    ConnectionManager #cm-actions Button { width: 100%; }
    """

    def __init__(self, app_ops: Any) -> None:
        super().__init__()
        self.ops = app_ops

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(
                title_text(self, "db", "Gestor de conexiones"), classes="title", markup=False
            )
            with Horizontal(id="cm-main"):
                yield Tree("conexiones", id="cm-tree")
                with VerticalScroll(id="cm-detail"):
                    yield Static("", id="cm-info", markup=False)
            with Horizontal(id="cm-actions"):
                yield ActionButton("Nueva conexión", id="cm-new", variant="primary")
                yield ActionButton("Editar", id="cm-edit")
                yield ActionButton("Duplicar", id="cm-dup")
                yield ActionButton("Eliminar", id="cm-del")
                yield ActionButton("Mover…", id="cm-move")
                yield ActionButton("Renombrar carpeta", id="cm-rename")
                yield ActionButton("Ambientes…", id="cm-envs")
                yield ActionButton("Importar DataGrip…", id="cm-import")
                yield ActionButton("Cerrar", KEY_ESC, id="cm-close")

    def on_mount(self) -> None:
        tree = self.query_one("#cm-tree", Tree)
        tree.show_root = False
        tree.guide_depth = 3
        self.refresh_data()
        tree.focus()

    # ----------------------------------------------------------------- datos

    def refresh_data(self, select: str | None = None) -> None:
        """Reconstruye el árbol desde la configuración vigente del app y conserva la selección."""
        tree = self.query_one("#cm-tree", Tree)
        keep = select or self.selected_conn_id()
        cfg = self.ops.config
        envs = {e.name: e for e in cfg.environments}
        tree.clear()
        found = None

        def add(parent: Any, node: Any) -> None:
            nonlocal found
            for sub in node.folders:
                child = parent.add(Text(sub.name), ("folder", sub.path), expand=True)
                add(child, sub)
            for conn in node.connections:
                env = envs.get(conn.environment)
                pol = self.ops.policies.get(env.policy) if env else None
                tone = self.ops.env_tone(env, pol)
                label = Text.assemble(
                    ("● ", tone), conn.name, (f"  {conn.environment}", f"italic {tone}")
                )
                leaf = parent.add_leaf(label, ("conn", conn.id))
                if conn.id == keep:
                    found = leaf

        add(tree.root, folder_tree(cfg.connections))
        if found is not None:
            tree.move_cursor(found)
        elif tree.root.children:
            tree.move_cursor(tree.root.children[0])
        self._show_detail()

    def selected(self) -> tuple[str, str] | None:
        node = self.query_one("#cm-tree", Tree).cursor_node
        return node.data if node is not None and node.data is not None else None

    def selected_conn_id(self) -> str | None:
        sel = self.selected()
        return sel[1] if sel and sel[0] == "conn" else None

    def selected_conn(self) -> Connection | None:
        return self.ops.connection(self.selected_conn_id())

    def selected_folder(self) -> str:
        sel = self.selected()
        if sel is None:
            return ""
        if sel[0] == "folder":
            return sel[1]
        conn = self.selected_conn()
        return conn.folder if conn else ""

    @on(Tree.NodeHighlighted, "#cm-tree")
    def _highlighted(self) -> None:
        self._show_detail()

    def _show_detail(self) -> None:
        box = self.query_one("#cm-info", Static)
        conn = self.selected_conn()
        if conn is not None:
            env = next(
                (e for e in self.ops.config.environments if e.name == conn.environment), None
            )
            pol = self.ops.policies.get(env.policy) if env else None
            box.update("\n".join(summary_lines(conn, policy=pol)))
            return
        sel = self.selected()
        if sel and sel[0] == "folder":
            n = sum(
                1
                for c in self.ops.config.connections
                if c.folder == sel[1] or c.folder.startswith(sel[1] + "/")
            )
            box.update(f"Carpeta: {sel[1]}\nConexiones: {n}")
        else:
            box.update("Sin conexiones. «Nueva conexión» crea la primera.")

    # --------------------------------------------------------------- acciones

    def _need_conn(self) -> Connection | None:
        conn = self.selected_conn()
        if conn is None:
            self.app.notify("Elige una conexión de la lista", severity="warning")
        return conn

    @on(Button.Pressed, "#cm-new")
    def _new(self) -> None:
        self.ops.new_connection(self.selected_folder())

    @on(Button.Pressed, "#cm-edit")
    def _edit(self) -> None:
        if (conn := self._need_conn()) is not None:
            self.ops.edit_connection(conn)

    @on(Button.Pressed, "#cm-dup")
    def _dup(self) -> None:
        if (conn := self._need_conn()) is not None:
            self.ops.duplicate_connection_prompt(conn)

    @on(Button.Pressed, "#cm-del")
    def _del(self) -> None:
        if (conn := self._need_conn()) is not None:
            self.ops.delete_connection_prompt(conn)

    @on(Button.Pressed, "#cm-move")
    def _move(self) -> None:
        if (conn := self._need_conn()) is not None:
            self.ops.move_connection_prompt(conn)

    @on(Button.Pressed, "#cm-rename")
    def _rename(self) -> None:
        sel = self.selected_folder()
        if not sel:
            self.app.notify("Elige una carpeta (o una conexión dentro de ella)", severity="warning")
            return
        self.ops.rename_folder_prompt(sel)

    @on(Button.Pressed, "#cm-envs")
    def _envs(self) -> None:
        self.ops.open_environments()

    @on(Button.Pressed, "#cm-import")
    def _import(self) -> None:
        self.ops.show_import_info()

    @on(Button.Pressed, "#cm-close")
    def _close(self) -> None:
        self.dismiss(None)


class EnvironmentsModal(BaseModal):
    """Ambientes (nombre, color, política) y plantillas `open`, `strict` y `read_only`."""

    BINDINGS = [*BaseModal.BINDINGS, Binding("ctrl+s", "save", "Guardar", show=False)]

    def __init__(self, app_ops: Any, select: str | None = None) -> None:
        super().__init__()
        self.ops = app_ops
        self._current: str | None = select
        self._busy = False

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(
                title_text(self, "lock", "Ambientes y políticas"), classes="title", markup=False
            )
            with Horizontal(id="ev-main"):
                yield OptionList(id="ev-list")
                with VerticalScroll(id="ev-form"):
                    with Horizontal(classes="row"):
                        yield Label("Nombre", classes="lbl", markup=False)
                        yield Input(id="ev-name", placeholder="develop")
                    with Horizontal(classes="row"):
                        yield Label("Color", classes="lbl", markup=False)
                        yield Input(id="ev-color", placeholder="#rrggbb o un nombre (green)")
                    with Horizontal(classes="row"):
                        yield Label("Política", classes="lbl", markup=False)
                        yield Select([], id="ev-policy", allow_blank=True, prompt="(elige)")
                    with Horizontal(classes="row"):
                        yield Label("Plantilla", classes="lbl", markup=False)
                        yield Select(
                            [
                                ("Sin plantilla (no tocar las reglas)", NO_TEMPLATE),
                                *[(TEMPLATE_LABEL[k], k) for k in policy_templates()],
                            ],
                            id="ev-template",
                            allow_blank=False,
                            value=NO_TEMPLATE,
                        )
                    yield Static("", id="ev-rules", markup=False)
                    yield Static("", id="ev-error", markup=False)
            with Horizontal(id="ev-actions"):
                yield ActionButton("Nuevo ambiente", id="ev-new")
                yield ActionButton("Guardar", "ctrl+s", id="ev-save", variant="primary")
                yield ActionButton("Eliminar", id="ev-del")
                yield ActionButton("Cerrar", KEY_ESC, id="ev-close")

    def on_mount(self) -> None:
        self.reload()
        self.query_one("#ev-list", OptionList).focus()

    # ----------------------------------------------------------------- datos

    def _policy_options(self) -> list[tuple[str, str]]:
        return [(f"Nueva política «{self._name_or('…')}»", NEW_POLICY)] + [
            (name, name) for name in self.ops.policies
        ]

    def _name_or(self, default: str) -> str:
        return self.query_one("#ev-name", Input).value.strip() or default

    def reload(self) -> None:
        """Vuelve a leer ambientes y políticas del app y recoloca la selección."""
        lst = self.query_one("#ev-list", OptionList)
        lst.clear_options()
        envs = self.ops.config.environments
        for env in envs:
            tone = self.ops.env_tone(env, self.ops.policies.get(env.policy))
            lst.add_option(
                Option(Text.assemble(("● ", tone), env.name, (f"  → {env.policy}", "italic"))),
            )
        if self._current is not None and not any(e.name == self._current for e in envs):
            self._current = None
        self._load(self._current)
        if self._current is not None:
            names = [e.name for e in envs]
            lst.highlighted = names.index(self._current)

    def _load(self, name: str | None) -> None:
        self._current = name
        env = next((e for e in self.ops.config.environments if e.name == name), None)
        box = self.query_one("#ev-name", Input)
        box.value = env.name if env else ""
        box.disabled = env is not None
        self.query_one("#ev-color", Input).value = env.color if env else "yellow"
        pol = self.query_one("#ev-policy", Select)
        pol.set_options(self._policy_options())
        pol.value = env.policy if env else NEW_POLICY
        self.query_one("#ev-template", Select).value = NO_TEMPLATE if env else "strict"
        self.query_one("#ev-error", Static).update("")
        self._refresh_rules()
        self.query_one("#ev-del").disabled = env is None

    def _refresh_rules(self) -> None:
        policy_sel = self.query_one("#ev-policy", Select).value
        template = self.query_one("#ev-template", Select).value
        policy = None
        if template not in (NO_TEMPLATE, Select.BLANK):
            policy = policy_templates()[str(template)]
            head = f"Reglas de la plantilla {template}:"
        elif policy_sel not in (NEW_POLICY, Select.BLANK):
            policy = self.ops.policies.get(str(policy_sel))
            head = f"Reglas de {policy_sel}:"
        else:
            self.query_one("#ev-rules", Static).update(
                "Elige una plantilla para la política nueva."
            )
            return
        self.query_one("#ev-rules", Static).update("\n".join([head, *rules_lines(policy)]))

    @on(OptionList.OptionHighlighted, "#ev-list")
    def _picked(self, event: OptionList.OptionHighlighted) -> None:
        names = [e.name for e in self.ops.config.environments]
        if 0 <= event.option_index < len(names) and names[event.option_index] != self._current:
            self._load(names[event.option_index])

    @on(Select.Changed, "#ev-policy")
    @on(Select.Changed, "#ev-template")
    def _select_changed(self) -> None:
        self._refresh_rules()

    @on(Input.Changed, "#ev-name")
    def _name_changed(self) -> None:
        if self._current is None:
            pol = self.query_one("#ev-policy", Select)
            if pol.value == NEW_POLICY:
                keep = pol.value
                pol.set_options(self._policy_options())
                pol.value = keep

    # --------------------------------------------------------------- acciones

    def _error(self, text: str) -> None:
        self.query_one("#ev-error", Static).update(text)

    @on(Button.Pressed, "#ev-new")
    def _new(self) -> None:
        self._load(None)
        self.query_one("#ev-name", Input).focus()

    def _request(self) -> EnvRequest | None:
        name = self.query_one("#ev-name", Input).value.strip()
        color = self.query_one("#ev-color", Input).value.strip()
        policy = self.query_one("#ev-policy", Select).value
        template = self.query_one("#ev-template", Select).value
        is_new = self._current is None
        if not name:
            self._error("El nombre es obligatorio")
            return None
        tpl = None if template in (NO_TEMPLATE, Select.BLANK) else str(template)
        if policy in (NEW_POLICY, Select.BLANK):
            tpl = tpl or "strict"
            policy_name = name
        else:
            policy_name = str(policy)
        return EnvRequest(name, color, policy_name, tpl, is_new)

    @on(Button.Pressed, "#ev-save")
    def _save(self) -> None:
        if self._busy:
            return
        req = self._request()
        if req is None:
            return
        final = (
            policy_templates()[req.template] if req.template else self.ops.policies.get(req.policy)
        )
        shared = [
            e.name
            for e in self.ops.config.environments
            if e.policy == req.policy and e.name != req.name
        ]
        warn: list[str] = []
        if req.is_new and below_floor(final):
            warn.append(
                "El ambiente nuevo quedaría con una política más laxa que el piso seguro "
                "(strict): no bloquea lo destructivo."
            )
        if req.template and req.policy in self.ops.policies and shared:
            warn.append(
                f"La plantilla {req.template} reescribe la política {req.policy}, que también "
                f"usan: {', '.join(shared)}."
            )
        elif req.template and req.policy in self.ops.policies and not req.is_new:
            warn.append(f"La plantilla {req.template} reescribe las reglas de {req.policy}.")
        if warn:
            self.app.push_screen(
                ChoiceModal(
                    "Confirmar política", "\n\n".join(warn), "Continuar", "Cancelar", danger=True
                ),
                lambda yes: self._commit(req) if yes else None,
            )
            return
        self._commit(req)

    def _commit(self, req: EnvRequest) -> None:
        self._busy = True
        self.ops.save_environment(req, self._saved)

    def _saved(self, ok: bool, message: str = "") -> None:
        self._busy = False
        if not self.is_attached:
            return
        if not ok:
            self._error(message)
            return
        self._current = self._current or next(
            (
                e.name
                for e in self.ops.config.environments
                if e.name == self.query_one("#ev-name", Input).value.strip()
            ),
            None,
        )
        self.reload()

    @on(Button.Pressed, "#ev-del")
    def _delete(self) -> None:
        name = self._current
        if name is None or self._busy:
            return
        self.app.push_screen(
            ChoiceModal(
                "Eliminar ambiente",
                f"Se elimina el ambiente {name}. La política y las conexiones no se tocan; "
                "un ambiente con conexiones no se puede eliminar.",
                "Eliminar",
                "Cancelar",
                danger=True,
            ),
            lambda yes: self._do_delete(name) if yes else None,
        )

    def _do_delete(self, name: str) -> None:
        self._busy = True
        self.ops.delete_environment(name, self._saved)

    @on(Button.Pressed, "#ev-close")
    def _close(self) -> None:
        self.dismiss(None)

    def action_save(self) -> None:
        self._save()

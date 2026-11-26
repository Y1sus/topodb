# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Formulario con pestañas para crear y editar una conexión, con validación en vivo y «Probar».
from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import fields
from typing import Any

from tdb_config import Config, slugify_id
from tdb_contracts import Connection, Policy
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.suggester import SuggestFromList
from textual.widgets import (
    Button,
    Checkbox,
    Input,
    Label,
    RadioSet,
    Select,
    Static,
    TabbedContent,
    TabPane,
)

from tdb_tui.conn_model import (
    DEFAULT_PROXY_PORT,
    ENGINE_LABEL,
    ENGINES,
    FORM_KEY,
    TAB_OF,
    TLS_MODES,
    TUNNEL_KINDS,
    TUNNEL_LABEL,
    ConnForm,
    Refs,
    SaveRequest,
    build_connection,
    default_environment,
    folder_choices,
    port_for_engine,
    proxy_ref_for,
    refs_in_use,
    rules_lines,
    secret_ref_for,
    validate_form,
)
from tdb_tui.flow import describe_error
from tdb_tui.screens import BaseModal
from tdb_tui.theme import spinner_frame
from tdb_tui.ui import KEY_ESC, ActionButton, Check, Choice, title_text

TAB_IDS = ("general", "tunnel", "security", "advanced")
TAB_TITLES = {
    "general": "General",
    "tunnel": "Túnel",
    "security": "Seguridad",
    "advanced": "Avanzado",
}
PLACEHOLDER = {
    "name": "Prod MySQL",
    "folder": "Production/Clientes",
    "host": "10.0.0.5 o db.ejemplo.com",
    "port": "3306",
    "user": "usuario",
    "database": "(opcional)",
    "ssh_host": "bastion.ejemplo.com",
    "ssh_port": "22",
    "ssh_user": "(opcional)",
    "ssh_key": "~/.ssh/id_ed25519 (opcional)",
    "ssh_jump": "[usuario@]host[:puerto], IPv6 entre corchetes",
    "proxy_host": "127.0.0.1",
    "proxy_port": "1080",
    "proxy_user": "(opcional, con contraseña)",
    "tls_ca": "/ruta/ca.pem",
    "tls_cert": "/ruta/cliente.pem (opcional)",
    "tls_key": "/ruta/cliente.key (opcional)",
    "auth_source": "admin (solo MongoDB)",
}
LABEL = {
    "name": "Nombre",
    "folder": "Carpeta",
    "engine": "Motor",
    "host": "Host",
    "port": "Puerto",
    "user": "Usuario",
    "database": "Base",
    "environment": "Ambiente",
    "tunnel_kind": "Túnel",
    "ssh_host": "Host SSH",
    "ssh_port": "Puerto SSH",
    "ssh_user": "Usuario SSH",
    "ssh_key": "Llave",
    "ssh_jump": "Salto",
    "proxy_host": "Host proxy",
    "proxy_port": "Puerto proxy",
    "proxy_user": "Usuario proxy",
    "tls_mode": "TLS",
    "tls_ca": "CA",
    "tls_cert": "Certificado",
    "tls_key": "Llave cliente",
    "auth_source": "authSource",
}
TLS_HELP = (
    "disabled: no exige TLS · required: cifra sin verificar · "
    "verify_ca: verifica la CA · verify_full: CA y nombre del host"
)
PROBE_TICK = 0.1


def scrub(text: str, *secrets: str | None) -> str:
    """Quita de `text` cada secreto no vacío (la contraseña tecleada nunca se muestra)."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


class ConnectionForm(BaseModal):
    """Modal grande con cuatro pestañas. `dismiss(True)` solo tras guardar bien."""

    BINDINGS = [*BaseModal.BINDINGS, Binding("ctrl+s", "save", "Guardar", show=False)]

    def __init__(
        self,
        *,
        config: Config,
        policies: dict[str, Policy],
        original: Connection | None = None,
        folder: str = "",
        on_save: Callable[[SaveRequest, Callable[..., None]], None],
        on_test: Callable[..., None],
        on_forget: Callable[[Connection], None] | None = None,
    ) -> None:
        super().__init__()
        self._config = config
        self._policies = policies
        self.original = original
        self._on_save = on_save
        self._on_test = on_test
        self._on_forget = on_forget
        self._envs = [e.name for e in config.environments]
        self._probe_secrets: tuple[str, str] = ("", "")
        self.form = (
            ConnForm.from_connection(original)
            if original is not None
            else ConnForm(
                folder=folder,
                environment=default_environment(config, policies),
            )
        )
        if self._envs and self.form.environment not in self._envs:
            self.form.environment = self._envs[0]
        self._remember = original.secret_ref is not None if original is not None else True
        self._touched: set[str] = set()
        self._show_all = False
        self._ready = False
        self._busy = False
        self._probing = False
        self._tick = 0
        self._probe_timer: Any = None
        self.errors: dict[str, str] = {}

    # ------------------------------------------------------------ composición

    def _row(self, key: str, *, password: bool = False, id: str | None = None) -> ComposeResult:
        with Horizontal(classes="row"):
            yield Label(LABEL.get(key, key), classes="lbl", markup=False)
            yield Input(
                getattr(self.form, key, ""),
                placeholder=PLACEHOLDER.get(key, ""),
                password=password,
                id=id or f"f-{key}",
                suggester=(
                    SuggestFromList(folder_choices(self._config), case_sensitive=False)
                    if key == "folder"
                    else None
                ),
            )
        yield Static("", id=f"e-{key}", classes="err", markup=False)

    def _radio(
        self, key: str, options: tuple[str, ...], labels: dict[str, str] | None = None
    ) -> ComposeResult:
        current = getattr(self.form, key)
        with Horizontal(classes="row"):
            yield Label(LABEL[key], classes="lbl", markup=False)
            with RadioSet(id=f"f-{key}"):
                for opt in options:
                    yield Choice(
                        (labels or {}).get(opt, opt), value=opt == current, id=f"{key}-{opt}"
                    )
        yield Static("", id=f"e-{key}", classes="err", markup=False)

    def compose(self) -> ComposeResult:
        editing = self.original is not None
        head = f"Editar «{self.original.name}»" if self.original else "Nueva conexión"
        with Vertical():
            yield Label(title_text(self, "db", head), classes="title", markup=False)
            with TabbedContent(id="tabs", initial="general"):
                with TabPane(TAB_TITLES["general"], id="general"):
                    with VerticalScroll(classes="pane"):
                        yield from self._general(editing)
                with TabPane(TAB_TITLES["tunnel"], id="tunnel"):
                    with VerticalScroll(classes="pane"):
                        yield from self._tunnel()
                with TabPane(TAB_TITLES["security"], id="security"):
                    with VerticalScroll(classes="pane"):
                        yield Static("", id="sec", markup=False)
                        yield Static(
                            "La política sale del ambiente. Para cambiar sus reglas o el modo "
                            "solo lectura usa «Ambientes…» en el gestor de conexiones.",
                            classes="hint",
                            markup=False,
                        )
                with TabPane(TAB_TITLES["advanced"], id="advanced"):
                    with VerticalScroll(classes="pane"):
                        yield from self._advanced()
            yield Static("", id="probe", markup=False)
            with Horizontal(classes="buttons"):
                yield ActionButton("Probar conexión", id="test")
                yield Static("", classes="grow")
                yield ActionButton("Cancelar", KEY_ESC, id="cancel")
                yield ActionButton("Guardar", "ctrl+s", id="save", variant="primary")

    def _general(self, editing: bool) -> ComposeResult:
        yield from self._row("name")
        yield from self._row("folder")
        yield from self._radio("engine", ENGINES, ENGINE_LABEL)
        yield from self._row("host")
        yield from self._row("port")
        yield from self._row("user")
        yield from self._row("database")
        with Horizontal(classes="row"):
            yield Label(LABEL["environment"], classes="lbl", markup=False)
            yield Select(
                [(n, n) for n in self._envs],
                allow_blank=not self._envs,
                prompt="(sin ambientes)",
                value=self.form.environment if self._envs else Select.BLANK,
                id="f-environment",
            )
        yield Static("", id="e-environment", classes="err", markup=False)
        yield Label("Credenciales", classes="section", markup=False)
        has_ref = self.original is not None and self.original.secret_ref is not None
        with Horizontal(classes="row"):
            yield Label("Contraseña", classes="lbl", markup=False)
            yield Input(
                "",
                password=True,
                placeholder="vacío = no cambiar" if has_ref else "contraseña",
                id="f-password",
            )
        yield Static("", classes="err", markup=False)
        with Horizontal(classes="checks"):
            yield Check("Recordar en el llavero", self._remember, id="c-remember", compact=True)
            yield Check("Pedir siempre", not self._remember, id="c-ask", compact=True)
        yield Static("", id="pw-hint", classes="hint", markup=False)
        yield ActionButton("Olvidar contraseña guardada", id="forget", disabled=not has_ref)

    def _tunnel(self) -> ComposeResult:
        yield from self._radio("tunnel_kind", TUNNEL_KINDS, TUNNEL_LABEL)
        with Vertical(id="blk-ssh", classes="blk"):
            for key in ("ssh_host", "ssh_port", "ssh_user", "ssh_key", "ssh_jump"):
                yield from self._row(key)
        with Vertical(id="blk-proxy", classes="blk"):
            for key in ("proxy_host", "proxy_port", "proxy_user"):
                yield from self._row(key)
            with Horizontal(classes="row"):
                yield Label("Contraseña proxy", classes="lbl", markup=False)
                yield Input(
                    "",
                    password=True,
                    placeholder="vacío = no cambiar",
                    id="f-proxy_password",
                )
            yield Static("", classes="err", markup=False)

    def _advanced(self) -> ComposeResult:
        yield from self._radio("tls_mode", TLS_MODES)
        yield Static(TLS_HELP, classes="hint", markup=False)
        yield from self._row("tls_ca")
        yield from self._row("tls_cert")
        yield from self._row("tls_key")
        yield Label("MongoDB", classes="section", markup=False)
        yield from self._row("auth_source")

    def on_mount(self) -> None:
        self._sync_visibility()
        self._refresh_security()
        self._refresh_hint()
        self.query_one("#f-name", Input).focus()
        self.call_after_refresh(self._arm)

    def _arm(self) -> None:
        self._ready = True
        self._revalidate()

    # ----------------------------------------------------------------- estado

    def _sync_visibility(self) -> None:
        self.query_one("#blk-ssh").display = self.form.tunnel_kind == "ssh"
        self.query_one("#blk-proxy").display = self.form.tunnel_kind == "proxy"
        mode = self.form.tls_mode
        verifies = mode in ("verify_ca", "verify_full")
        self.query_one("#f-tls_ca", Input).disabled = not verifies
        for key in ("tls_cert", "tls_key"):
            self.query_one(f"#f-{key}", Input).disabled = mode == "disabled"
        self.query_one("#f-auth_source", Input).disabled = self.form.engine != "mongodb"

    def _set_value(self, key: str, value: str) -> None:
        setattr(self.form, key, value)
        box = self.query_one(f"#f-{key}", Input)
        if box.value != value:
            box.value = value

    def _policy(self) -> Policy | None:
        env = next((e for e in self._config.environments if e.name == self.form.environment), None)
        return self._policies.get(env.policy) if env else None

    def _refresh_security(self) -> None:
        env = next((e for e in self._config.environments if e.name == self.form.environment), None)
        if env is None:
            text = "Sin ambiente: crea uno en «Ambientes…» del gestor."
        else:
            policy = self._policies.get(env.policy)
            lines = [f"Ambiente: {env.name} ({env.color})", f"Política: {env.policy}"]
            lines += [f"  {line}" for line in rules_lines(policy)]
            text = "\n".join(lines)
        self.query_one("#sec", Static).update(text)

    def _refresh_hint(self) -> None:
        stored = self.original is not None and self.original.secret_ref is not None
        ask = not self.query_one("#c-remember", Checkbox).value
        hint = ""
        if ask and stored:
            hint = "Al guardar se borra la contraseña guardada en el llavero."
        elif not ask:
            hint = "Se guarda en el llavero del sistema, nunca en connections.toml."
        self.query_one("#pw-hint", Static).update(hint)

    def _refs(self, conn_id: str) -> tuple[Refs, str | None, str | None]:
        """Referencias definitivas y las que hay que olvidar (solo si nadie más las usa)."""
        orig = self.original
        used = refs_in_use(self._config, orig.id if orig else None)
        remember = self.query_one("#c-remember", Checkbox).value
        old_secret = orig.secret_ref.ref if orig and orig.secret_ref else None
        secret = None
        if remember:
            secret = old_secret or secret_ref_for(conn_id, used)
        old_px = None
        if orig and orig.tunnel.proxy and orig.tunnel.proxy.secret_ref:
            old_px = orig.tunnel.proxy.secret_ref.ref
        proxy = None
        if self.form.tunnel_kind == "proxy" and self.form.proxy_user.strip():
            proxy = (
                old_px
                if old_px and old_px not in used
                else proxy_ref_for(conn_id, used | {secret or ""})
            )
        refs = Refs(secret, proxy)
        forget_secret = (
            old_secret if old_secret and secret is None and old_secret not in used else None
        )
        forget_proxy = old_px if old_px and proxy != old_px and old_px not in used else None
        return refs, forget_secret, forget_proxy

    def _revalidate(self) -> None:
        refs, _, _ = self._refs(self.original.id if self.original else "x")
        self.errors = validate_form(
            self.form, self.original.id if self.original else "x", refs, self._envs
        )
        if not self._envs:
            self.errors["environment"] = "crea un ambiente en «Ambientes…»"
        general = self.errors.get(FORM_KEY, "")
        for f in fields(ConnForm):
            key = f.name
            with contextlib.suppress(Exception):
                shown = self.errors.get(key, "") if (self._show_all or key in self._touched) else ""
                if key == "name" and not shown and general:
                    shown = general
                self.query_one(f"#e-{key}", Static).update(shown)

    # ---------------------------------------------------------------- eventos

    @on(Input.Changed)
    def _input_changed(self, event: Input.Changed) -> None:
        wid = event.input.id or ""
        if not wid.startswith("f-") or wid in ("f-password", "f-proxy_password"):
            return
        key = wid[2:]
        setattr(self.form, key, event.value)
        if self._ready:
            self._touched.add(key)
            self._revalidate()

    @on(Select.Changed, "#f-environment")
    def _env_changed(self, event: Select.Changed) -> None:
        self.form.environment = "" if event.value == Select.BLANK else str(event.value)
        self._refresh_security()
        if self._ready:
            self._touched.add("environment")
            self._revalidate()

    @on(RadioSet.Changed, "#f-engine")
    def _engine_changed(self, event: RadioSet.Changed) -> None:
        old, new = self.form.engine, str(event.pressed.id).removeprefix("engine-")
        if old == new:
            return
        self.form.engine = new
        self._set_value("port", port_for_engine(old, new, self.form.port))
        if new != "mongodb":
            self._set_value("auth_source", "")
        self._sync_visibility()
        self._revalidate()

    @on(RadioSet.Changed, "#f-tunnel_kind")
    def _tunnel_changed(self, event: RadioSet.Changed) -> None:
        self.form.tunnel_kind = str(event.pressed.id).removeprefix("tunnel_kind-")
        if self.form.tunnel_kind == "proxy" and not self.form.proxy_port.strip():
            self._set_value("proxy_port", str(DEFAULT_PROXY_PORT))
        self._sync_visibility()
        self._revalidate()

    @on(RadioSet.Changed, "#f-tls_mode")
    def _tls_changed(self, event: RadioSet.Changed) -> None:
        mode = str(event.pressed.id).removeprefix("tls_mode-")
        self.form.tls_mode = mode
        if mode == "disabled":
            for key in ("tls_ca", "tls_cert", "tls_key"):
                self._set_value(key, "")
        elif mode == "required":
            self._set_value("tls_ca", "")
        self._sync_visibility()
        self._revalidate()

    @on(Checkbox.Changed, "#c-remember")
    def _remember_changed(self, event: Checkbox.Changed) -> None:
        ask = self.query_one("#c-ask", Checkbox)
        if event.value == ask.value:
            ask.value = not event.value
        self._refresh_hint()
        self._revalidate()

    @on(Checkbox.Changed, "#c-ask")
    def _ask_changed(self, event: Checkbox.Changed) -> None:
        remember = self.query_one("#c-remember", Checkbox)
        if event.value == remember.value:
            remember.value = not event.value

    # ---------------------------------------------------------------- acciones

    def _conn_id(self) -> str:
        if self.original is not None:
            return self.original.id
        return slugify_id(self.form.name, {c.id for c in self._config.connections})

    def _first_error_tab(self) -> str | None:
        for key in self.errors:
            if key in TAB_OF:
                return TAB_OF[key]
        return "general" if self.errors else None

    def _reveal(self) -> None:
        self._show_all = True
        self._revalidate()
        tab = self._first_error_tab()
        if tab:
            self.query_one("#tabs", TabbedContent).active = tab

    def _passwords(self) -> tuple[str, str]:
        return (
            self.query_one("#f-password", Input).value,
            self.query_one("#f-proxy_password", Input).value,
        )

    def action_save(self) -> None:
        self._save()

    @on(Button.Pressed, "#save")
    def _save(self) -> None:
        if self._busy:
            return
        self._revalidate()
        if self.errors:
            self._reveal()
            self.app.notify(
                f"Corrige {len(self.errors)} campo(s) antes de guardar", severity="warning"
            )
            return
        conn_id = self._conn_id()
        refs, forget_secret, forget_proxy = self._refs(conn_id)
        try:
            conn = build_connection(self.form, conn_id, refs)
        except ValueError as exc:
            self.errors = {FORM_KEY: str(exc)}
            self._reveal()
            return
        password, proxy_password = self._passwords()
        remember = refs.secret is not None
        request = SaveRequest(
            connection=conn,
            original=self.original,
            password=password if remember and password else None,
            proxy_password=proxy_password if refs.proxy and proxy_password else None,
            forget_secret=forget_secret,
            forget_proxy=forget_proxy,
        )
        self._set_busy(True)
        self._on_save(request, self._saved)

    def _saved(self, ok: bool, message: str = "") -> None:
        if not self.is_attached:
            return
        if ok:
            self.query_one("#f-password", Input).value = ""
            self.query_one("#f-proxy_password", Input).value = ""
            self.dismiss(True)
        else:
            self._set_busy(False)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for wid in ("#save", "#test"):
            self.query_one(wid, Button).disabled = busy

    @on(Button.Pressed, "#cancel")
    def _cancel(self) -> None:
        self.action_cancel()

    def action_cancel(self) -> None:
        self._stop_probe()
        self.dismiss(False)

    @on(Button.Pressed, "#forget")
    def _forget(self) -> None:
        if self.original is not None and self._on_forget is not None:
            self._on_forget(self.original)

    # ------------------------------------------------------------------ probar

    @on(Button.Pressed, "#test")
    def _test(self) -> None:
        if self._busy or self._probing:
            return
        self._revalidate()
        if self.errors:
            self._reveal()
            self._probe_text("Corrige los campos marcados antes de probar.", "bad")
            return
        conn_id = self._conn_id()
        refs, _, _ = self._refs(conn_id)
        try:
            conn = build_connection(self.form, conn_id, refs)
        except ValueError as exc:
            self._probe_text(str(exc), "bad")
            return
        typed, proxy_typed = self._passwords()
        stored = self.original is not None and self.original.secret_ref is not None
        remember = refs.secret is not None
        password: str | None = typed or (None if stored and remember else "")
        policy = self._policy()
        self._probing = True
        self._probe_secrets = (typed, proxy_typed)
        self._set_busy(True)
        self._tick = 0
        self._probe_timer = self.set_interval(PROBE_TICK, self._spin)
        self._spin()
        self._on_test(
            conn,
            password,
            proxy_typed or None,
            bool(policy and policy.read_only),
            self._probed,
        )

    def _spin(self) -> None:
        mode = getattr(self.app, "icon_mode", "unicode")
        self._tick += 1
        self._probe_text(f"{spinner_frame(self._tick, mode)} Probando conexión…", "busy")

    def _stop_probe(self) -> None:
        self._probing = False
        if self._probe_timer is not None:
            self._probe_timer.stop()
            self._probe_timer = None

    def _probe_text(self, text: str, kind: str) -> None:
        if not self.is_attached:
            return
        box = self.query_one("#probe", Static)
        box.update(text)
        box.set_classes(f"-{kind}")

    def _probed(self, result: Any, error: BaseException | None) -> None:
        self._stop_probe()
        if not self.is_attached:
            return
        typed, proxy_typed = self._probe_secrets
        self._set_busy(False)
        if error is not None:
            text = scrub(f"No se pudo probar: {describe_error(error)}", typed, proxy_typed)
            self._probe_text(text, "bad")
            return
        if result.ok:
            lat = f"{result.latency_ms:.0f} ms" if result.latency_ms is not None else "-"
            text = f"Conexión correcta · {result.version or '-'} · {lat} · TLS: {result.tls or '—'}"
            self._probe_text(scrub(text, typed, proxy_typed), "ok")
        else:
            text = scrub(f"Falló: {result.error or 'sin detalle'}", typed, proxy_typed)
            self._probe_text(text, "bad")

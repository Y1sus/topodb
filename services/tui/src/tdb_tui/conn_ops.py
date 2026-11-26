# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Mixin de la app para el gestor de conexiones: guardar, duplicar, eliminar, ambientes y probar.
from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from tdb_config import (
    Config,
    ConfigChanged,
    ConfigError,
    add_connection,
    add_environment,
    apply_policy_template,
    connections_path,
    duplicate_connection,
    fingerprint,
    move_connection,
    policies_path,
    remove_connection,
    remove_environment,
    rename_folder,
    update,
    update_connection,
    update_environment,
    update_policies,
)
from tdb_contracts import Connection, Environment, Policy, SecretRef
from tdb_importer import ImporterError, apply_import, import_datagrip
from textual.widgets import TabPane

from tdb_tui.conn_form import ConnectionForm, scrub
from tdb_tui.conn_manager import (
    ConnectionManager,
    DeleteChoice,
    DeleteModal,
    EnvironmentsModal,
    PromptModal,
)
from tdb_tui.conn_model import (
    EnvRequest,
    SaveRequest,
    conn_refs,
    folder_choices,
    import_summary,
    needs_reconnect,
    refs_in_use,
    secret_ref_for,
    with_ref,
)
from tdb_tui.flow import describe_error
from tdb_tui.import_screen import ImportModal
from tdb_tui.model import is_production
from tdb_tui.screens import ChoiceModal
from tdb_tui.widgets import SqlEditor

Finished = Callable[..., None]


def _session_store_password() -> Callable[[str, str], Any] | None:
    """`tdb_session.store_password(ref, valor)` si la sesión ya lo ofrece (hoy no existe)."""
    try:
        from tdb_session import store_password  # type: ignore[attr-defined]  # noqa: PLC0415
    except ImportError:
        return None
    return store_password  # type: ignore[no-any-return]


class ConnOps:
    """Operaciones del gestor sobre la configuración en disco (siempre con huella y `.bak`)."""

    config: Config
    policies: dict[str, Policy]
    config_path: Any

    def init_conn_ops(
        self,
        store_password: Callable[[str, str], Any] | None,
        connection_tester: Callable[..., Any] | None,
    ) -> None:
        self._store_password = store_password
        self._tester = connection_tester
        self._fp: tuple[str, str] = ("", "")
        self._cfg_busy = False
        self._manager: ConnectionManager | None = None
        self._pending_pw: dict[str, str] = {}

    # --------------------------------------------------------------- huellas

    def stamp_fingerprints(self) -> None:
        """Huella de ambos archivos, tomada antes de leerlos."""
        try:
            self._fp = (
                fingerprint(connections_path(self.config_path)),
                fingerprint(policies_path(self.config_path)),
            )
        except ConfigError:
            self._fp = ("", "")

    # ------------------------------------------------------------ navegación

    def action_connections(self) -> None:
        if self._manager is not None and self._manager.is_attached:
            return
        manager = ConnectionManager(self)
        self._manager = manager
        self.push_screen(manager, lambda _: self._manager_closed())  # type: ignore[attr-defined]

    def action_edit_connection(self) -> None:
        conn = self._active_connection()  # type: ignore[attr-defined]
        if conn is None:
            self.notify("Elige una conexión (árbol o editor)", severity="warning")  # type: ignore[attr-defined]
            return
        self.edit_connection(conn)

    def _manager_closed(self) -> None:
        self._manager = None
        self.refresh_status()  # type: ignore[attr-defined]

    def _refresh_manager(self, select: str | None = None) -> None:
        mgr = self._manager
        if mgr is not None and mgr.is_attached:
            mgr.refresh_data(select)

    def _config_ready(self) -> bool:
        if getattr(self, "config_error", None) is not None:
            self.notify(  # type: ignore[attr-defined]
                "Corrige la configuración inválida antes de editar conexiones",
                severity="error",
                timeout=10,
            )
            return False
        return True

    def new_connection(self, folder: str = "") -> None:
        if self._config_ready():
            self._open_form(None, folder)

    def edit_connection(self, conn: Connection) -> None:
        if self._config_ready():
            self._open_form(conn, "")

    def _open_form(self, original: Connection | None, folder: str) -> None:
        form = ConnectionForm(
            config=self.config,
            policies=self.policies,
            original=original,
            folder=folder,
            on_save=self.save_connection,
            on_test=self.probe_connection,
            on_forget=self.forget_password_of,  # type: ignore[attr-defined]
        )
        self.push_screen(form)  # type: ignore[attr-defined]

    def open_environments(self, select: str | None = None) -> None:
        if self._config_ready():
            self.push_screen(EnvironmentsModal(self, select))  # type: ignore[attr-defined]

    def show_import_info(self) -> None:
        if self._config_ready():
            self.push_screen(ImportModal(self))  # type: ignore[attr-defined]

    # ------------------------------------------------------ importar de DataGrip

    def import_new_count(self, result: Any) -> int:
        if self.import_blockers(result):
            return 0
        ids = {c.id for c in self.config.connections}
        return sum(1 for i in result.report.imported if i.id not in ids)

    def import_blockers(self, result: Any) -> set[str]:
        """Políticas que faltan en un `policies.toml` existente para los ambientes nuevos."""
        if not policies_path(self.config_path).exists():
            return set()
        ids = {c.id for c in self.config.connections}
        known = {e.name for e in self.config.environments}
        need = {c.environment for c in result.connections if c.id not in ids}
        return {
            e.policy
            for e in result.environments
            if e.name in need and e.name not in known and e.policy not in self.policies
        }

    def import_dry_run(self, modal: ImportModal, path_text: str) -> None:
        """Ensayo en un worker: lee el `.idea` y muestra el resumen; no escribe nada."""
        folder = Path(path_text.strip()).expanduser() if path_text.strip() else None
        if folder is None or not folder.is_dir():
            modal.show(["La ruta no es una carpeta: escribe la carpeta .idea de DataGrip."])
            self.notify("Ruta de DataGrip inválida", severity="warning")  # type: ignore[attr-defined]
            return
        modal.set_busy(True)
        modal.show(["Leyendo…"])

        def ok(result: Any) -> None:
            if not modal.is_attached:
                return
            modal.result = result
            ids = {c.id for c in self.config.connections}
            modal.show(import_summary(result, ids, self.import_blockers(result)))
            modal.set_busy(False)
            n = len(result.report.imported)
            self.notify(f"Ensayo de DataGrip: {n} conexiones, nada se escribió")  # type: ignore[attr-defined]

        def err(exc: BaseException) -> None:
            text = self._import_error(exc)
            if modal.is_attached:
                modal.show([f"No se pudo leer: {text}"])
                modal.set_busy(False)
            self.notify(f"Importar de DataGrip: {text}", severity="error", timeout=10)  # type: ignore[attr-defined]

        self._bg(lambda: import_datagrip(folder), ok, err, name="import-dry")  # type: ignore[attr-defined]

    @staticmethod
    def _import_error(exc: BaseException) -> str:
        if isinstance(exc, (ImporterError, ConfigError)):
            return str(exc)
        return describe_error(exc)

    def import_confirm_apply(self, modal: ImportModal) -> None:
        total = self.import_new_count(modal.result)
        text = (
            f"Se agregarán {total} conexión(es) nueva(s) a connections.toml con copia .bak. "
            "Las que ya existen no se tocan y las contraseñas no se importan."
        )
        self.push_screen(  # type: ignore[attr-defined]
            ChoiceModal("Aplicar importación", text, "Aplicar", "Cancelar"),
            lambda yes: self._import_apply(modal) if yes else None,
        )

    def _import_apply(self, modal: ImportModal) -> None:
        if self._cfg_busy:
            self.notify("Hay un guardado en curso, espera un momento", severity="warning")  # type: ignore[attr-defined]
            return
        result, directory = modal.result, self.config_path
        self._cfg_busy = True
        modal.set_busy(True)

        def ok(report: Any) -> None:
            self._cfg_busy = False
            self.load_config()  # type: ignore[attr-defined]
            self._refresh_manager()
            bak = f"; copias: {', '.join(report.backups)}" if report.backups else ""
            self.notify(  # type: ignore[attr-defined]
                f"Importación aplicada: {len(report.added)} nueva(s), "
                f"{len(report.duplicates)} ya existían{bak}"
            )
            for warning in report.warnings:
                self.notify(warning, severity="warning", timeout=10)  # type: ignore[attr-defined]
            if modal.is_attached:
                modal.dismiss(None)

        def err(exc: BaseException) -> None:
            self._cfg_busy = False
            text = self._import_error(exc)
            if modal.is_attached:
                modal.show([f"No se aplicó nada: {text}"])
                modal.set_busy(False)
            self.notify(f"Importar de DataGrip: {text}", severity="error", timeout=10)  # type: ignore[attr-defined]

        self._bg(  # type: ignore[attr-defined]
            lambda: apply_import(result, directory, merge=True), ok, err, name="import-apply"
        )

    # ---------------------------------------------------------- llavero

    def _store_fn(self) -> Callable[[str, str], Any] | None:
        return self._store_password or _session_store_password()

    def _forget_fn(self) -> Callable[[Connection], Any] | None:
        fn = self._forget  # type: ignore[attr-defined]
        if fn is not None:
            return fn  # type: ignore[no-any-return]
        try:
            from tdb_session import forget_password  # noqa: PLC0415
        except ImportError:
            return None
        return forget_password

    # ----------------------------------------------------------- escritura

    def run_config_write(
        self,
        label: str,
        *,
        conn_change: Callable[[Config], Config] | None = None,
        pol_change: Callable[[dict[str, Policy]], dict[str, Policy]] | None = None,
        io: Callable[[Config | None], list[str]] | None = None,
        before: Callable[[], None] | None = None,
        then: Callable[[Config | None], None] | None = None,
        finished: Finished | None = None,
    ) -> None:
        """Escribe políticas y luego conexiones en un worker, con `.bak` y comprobando la huella."""
        done = finished or (lambda *_a, **_k: None)
        if self._cfg_busy:
            self.notify("Hay un guardado en curso, espera un momento", severity="warning")  # type: ignore[attr-defined]
            done(False, "hay un guardado en curso")
            return
        self._cfg_busy = True
        cpath, ppath = connections_path(self.config_path), policies_path(self.config_path)
        fp_conn, fp_pol = self._fp

        def job() -> tuple[Config | None, list[str]]:
            cfg = None
            if pol_change is not None:
                update_policies(ppath, pol_change, backup=True, expected=fp_pol)
            if conn_change is not None:
                cfg = update(cpath, conn_change, backup=True, expected=fp_conn)
            return cfg, (io(cfg) if io is not None else [])

        def ok(result: tuple[Config | None, list[str]]) -> None:
            cfg, warnings = result
            self._cfg_busy = False
            if (
                before is not None
            ):  # con la configuración vieja aún cargada (la sesión se busca por id)
                before()
            self.load_config()  # type: ignore[attr-defined]
            if then is not None:
                then(cfg)
            self.notify(f"{label}: guardado")  # type: ignore[attr-defined]
            for text in warnings:
                self.notify(text, severity="warning", timeout=10)  # type: ignore[attr-defined]
            self._refresh_manager()
            done(True, "")

        def err(exc: BaseException) -> None:
            self._cfg_busy = False
            message = self._write_failed(label, exc)
            done(False, message)

        self._bg(job, ok, err, name="config-write")  # type: ignore[attr-defined]

    def _write_failed(self, label: str, exc: BaseException) -> str:
        if isinstance(exc, ConfigChanged):
            self.notify(  # type: ignore[attr-defined]
                f"{label}: la configuración cambió fuera de la tui, no se escribió nada",
                severity="warning",
                timeout=10,
            )
            self.push_screen(  # type: ignore[attr-defined]
                ChoiceModal(
                    "La configuración cambió",
                    "connections.toml o policies.toml cambió fuera de la tui (otra instancia o "
                    "edición a mano). Nada se pisó.\n\nRecargar ahora; tus datos del formulario "
                    "se conservan y puedes pulsar Guardar otra vez.",
                    "Recargar",
                    "Ahora no",
                ),
                lambda yes: self._reload_after_change() if yes else None,
            )
            return "la configuración cambió fuera de la tui"
        text = str(exc) if isinstance(exc, ConfigError) else describe_error(exc)
        self.notify(f"{label}: {text}", severity="error", timeout=10)  # type: ignore[attr-defined]
        return text

    def _reload_after_change(self) -> None:
        self.load_config(announce=True)  # type: ignore[attr-defined]
        self._refresh_manager()

    # ------------------------------------------------------ guardar conexión

    def _running_on(self, conn_id: str) -> bool:
        run = self.run_state  # type: ignore[attr-defined]
        exp = self.export_state  # type: ignore[attr-defined]
        return (run is not None and run.conn_id == conn_id) or (
            exp is not None and exp.conn_id == conn_id
        )

    def save_connection(self, req: SaveRequest, finished: Finished) -> None:
        conn, orig = req.connection, req.original
        session = self.sessions.get(conn.id)  # type: ignore[attr-defined]
        if orig is not None and session is not None and needs_reconnect(orig, conn):
            if session.in_transaction or self._running_on(conn.id):
                reason = (
                    "tiene una transacción abierta: haz commit o rollback"
                    if session.in_transaction
                    else "tiene una ejecución en curso: espera o cancélala"
                )
                self.notify(  # type: ignore[attr-defined]
                    f"No se puede editar {conn.name} con la sesión abierta: {reason}",
                    severity="error",
                    timeout=10,
                )
                finished(False, reason)
                return
            self.push_screen(  # type: ignore[attr-defined]
                ChoiceModal(
                    "Reconectar",
                    f"{conn.name} tiene una sesión abierta y cambiaste host, puerto, túnel, TLS, "
                    "usuario o ambiente. Al guardar se cierra la sesión y se vuelve a conectar "
                    "con los datos nuevos. " + self.pending_warning(conn.id),  # type: ignore[attr-defined]
                    "Guardar y reconectar",
                    "Cancelar",
                ),
                lambda yes: (
                    self._write_connection(req, finished, reconnect=True)
                    if yes
                    else finished(False, "cancelado")
                ),
            )
            return
        self._write_connection(req, finished, reconnect=False)

    def _write_connection(self, req: SaveRequest, finished: Finished, *, reconnect: bool) -> None:
        conn = req.connection
        store = self._store_fn()
        forget = self._forget_fn()

        def change(cfg: Config) -> Config:
            return add_connection(cfg, conn) if req.is_new else update_connection(cfg, conn)

        def io(_cfg: Config | None) -> list[str]:
            warnings: list[str] = []
            for ref, value, what in (
                (conn.secret_ref.ref if conn.secret_ref else None, req.password, "contraseña"),
                (self._proxy_ref(conn), req.proxy_password, "contraseña del proxy"),
            ):
                if value is None or ref is None:
                    continue
                if store is None:
                    if what != "contraseña":
                        warnings.append(
                            f"La {what} de {conn.name} no se guardó: no hay vía de escritura "
                            "del llavero en esta versión."
                        )
                    continue
                try:
                    store(ref, value)
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"La {what} de {conn.name} no se guardó ({type(exc).__name__})")
            for ref in (req.forget_secret, req.forget_proxy):
                if ref is not None and forget is not None:
                    with contextlib.suppress(Exception):
                        forget(replace(conn, secret_ref=SecretRef(ref)))
            return warnings

        def then(_cfg: Config | None) -> None:
            if conn.secret_ref is None or (req.password is not None and store is not None):
                self._pending_pw.pop(conn.id, None)
            elif req.password is not None:
                self._pending_pw[conn.id] = req.password
                self.notify(  # type: ignore[attr-defined]
                    f"La contraseña de {conn.name} se guardará en el llavero al conectar bien",
                    severity="warning",
                )
            if reconnect:
                self._reconnect_edited(conn.id)

        label = "Conexión creada" if req.is_new else f"Conexión {conn.name} actualizada"
        self.run_config_write(
            label,
            conn_change=change,
            io=io,
            then=then,
            finished=lambda ok, msg="": (
                self._refresh_manager(conn.id) if ok else None,
                finished(ok, msg),
            ),
        )

    @staticmethod
    def _proxy_ref(conn: Connection) -> str | None:
        proxy = conn.tunnel.proxy
        return proxy.secret_ref.ref if proxy and proxy.secret_ref else None

    def _reconnect_edited(self, conn_id: str) -> None:
        if conn_id in self.sessions:  # type: ignore[attr-defined]
            self._disconnect_now(conn_id)  # type: ignore[attr-defined]
        self.connect(conn_id)  # type: ignore[attr-defined]

    # ----------------------------------------------------------------- probar

    def probe_connection(
        self,
        conn: Connection,
        password: str | None,
        proxy_password: str | None,
        read_only: bool,
        done: Callable[[Any, BaseException | None], None],
    ) -> None:
        tester = self._tester
        if tester is None:
            try:
                from tdb_session import test_connection as tester  # noqa: PLC0415
            except ImportError:
                done(None, RuntimeError("tdb_session.test_connection no está disponible"))
                return
        secrets = (password, proxy_password)
        self.notify(f"Probando {conn.name}…")  # type: ignore[attr-defined]

        def ok(result: Any) -> None:
            if result.ok:
                lat = f"{result.latency_ms:.0f} ms" if result.latency_ms is not None else "-"
                self.notify(  # type: ignore[attr-defined]
                    scrub(
                        f"Prueba de {conn.name} correcta: {result.version or '-'}, {lat}, "
                        f"TLS {result.tls or '—'}",
                        *secrets,
                    )
                )
            else:
                self.notify(  # type: ignore[attr-defined]
                    scrub(
                        f"Prueba de {conn.name} falló: {result.error or 'sin detalle'}", *secrets
                    ),
                    severity="error",
                    timeout=10,
                )
            done(result, None)

        def err(exc: BaseException) -> None:
            self.notify(  # type: ignore[attr-defined]
                scrub(f"Prueba de {conn.name} falló: {describe_error(exc)}", *secrets),
                severity="error",
                timeout=10,
            )
            done(None, exc)

        self._bg(  # type: ignore[attr-defined]
            lambda: tester(
                conn, password=password, proxy_password=proxy_password, read_only=read_only
            ),
            ok,
            err,
            name="test-connection",
        )

    # --------------------------------------------------------------- duplicar

    def duplicate_connection_prompt(self, conn: Connection) -> None:
        if not self._config_ready():
            return
        self.push_screen(  # type: ignore[attr-defined]
            PromptModal(
                "Duplicar conexión",
                "Nombre de la copia",
                f"{conn.name} (copia)",
                hint="No se copia la contraseña: la copia la pide al conectar.",
                ok="Duplicar",
            ),
            lambda name: self._duplicate(conn, name) if name else None,
        )

    def _duplicate(self, conn: Connection, name: str) -> None:
        holder: dict[str, str] = {}

        def change(cfg: Config) -> Config:
            new = duplicate_connection(cfg, conn.id, name)
            idx = next(i for i, c in enumerate(cfg.connections) if c.id == conn.id) + 1
            copy = new.connections[idx]
            holder["id"] = copy.id
            if conn.secret_ref is not None:
                ref = secret_ref_for(copy.id, refs_in_use(new, copy.id))
                new = update_connection(new, with_ref(copy, ref))
            return new

        self.run_config_write(
            f"Conexión duplicada como {name}",
            conn_change=change,
            finished=lambda ok, msg="": self._refresh_manager(holder.get("id")) if ok else None,
        )

    # ----------------------------------------------------- mover y renombrar

    def move_connection_prompt(self, conn: Connection) -> None:
        if not self._config_ready():
            return
        self.push_screen(  # type: ignore[attr-defined]
            PromptModal(
                "Mover conexión",
                f"Carpeta de {conn.name}",
                conn.folder,
                suggestions=folder_choices(self.config),
                hint="Vacío = sin carpeta. Usa «/» para subcarpetas.",
                ok="Mover",
                allow_empty=True,
            ),
            lambda folder: (
                self._move(conn, folder) if folder is not None and folder != conn.folder else None
            ),
        )

    def _move(self, conn: Connection, folder: str) -> None:
        self.run_config_write(
            f"Conexión {conn.name} movida",
            conn_change=lambda cfg: move_connection(cfg, conn.id, folder),
            finished=lambda ok, msg="": self._refresh_manager(conn.id) if ok else None,
        )

    def rename_folder_prompt(self, path: str) -> None:
        if not self._config_ready():
            return
        self.push_screen(  # type: ignore[attr-defined]
            PromptModal(
                "Renombrar carpeta",
                f"Nuevo nombre de {path} (incluye subcarpetas)",
                path,
                suggestions=folder_choices(self.config),
                ok="Renombrar",
            ),
            lambda new: self._rename(path, new) if new and new != path else None,
        )

    def _rename(self, old: str, new: str) -> None:
        self.run_config_write(
            f"Carpeta {old} renombrada a {new}",
            conn_change=lambda cfg: rename_folder(cfg, old, new),
        )

    # --------------------------------------------------------------- eliminar

    def _consoles_of(self, conn_id: str) -> list[SqlEditor]:
        return [
            ed
            for ed in self.screen_stack[0].query(SqlEditor)  # type: ignore[attr-defined]
            if ed.conn_id == conn_id
        ]

    def delete_connection_prompt(self, conn: Connection) -> None:
        if not self._config_ready():
            return
        if self._running_on(conn.id):
            self.notify(  # type: ignore[attr-defined]
                "Hay una ejecución o exportación en curso en esa conexión: cancélala primero",
                severity="warning",
            )
            return
        session = self.sessions.get(conn.id)  # type: ignore[attr-defined]
        lines = [f"Se elimina {conn.name} ({conn.id}) de connections.toml."]
        if session is not None:
            lines.append("Tiene una sesión abierta: se cierra.")
            if session.in_transaction:
                lines.append("Su transacción abierta se descarta.")
        if lost := self.pending_warning(conn.id):  # type: ignore[attr-defined]
            lines.append(lost)
        consoles = len(self._consoles_of(conn.id))
        if consoles:
            lines.append(f"{consoles} consola(s) abierta(s) de esta conexión se cierran.")
        refs = conn_refs(conn)
        used = refs_in_use(self.config, conn.id)
        mine = [r for r in (refs.secret, refs.proxy) if r and r not in used]
        if refs.secret:
            lines.append(f"Tiene contraseña guardada en el llavero ({refs.secret}).")
        if refs.proxy and refs.proxy in used:
            lines.append("La contraseña del proxy se conserva: otra conexión la usa.")
        env = next((e for e in self.config.environments if e.name == conn.environment), None)
        policy = self.policies.get(env.policy) if env else None
        self.push_screen(  # type: ignore[attr-defined]
            DeleteModal(conn, lines, need_name=is_production(env, policy), can_forget=bool(mine)),
            lambda choice: self._delete(conn, choice, mine) if choice is not None else None,
        )

    def _delete(self, conn: Connection, choice: DeleteChoice, forgettable: list[str]) -> None:
        forget = self._forget_fn()

        def io(_cfg: Config | None) -> list[str]:
            if choice.forget_password and forget is not None:
                for ref in forgettable:
                    with contextlib.suppress(Exception):
                        forget(replace(conn, secret_ref=SecretRef(ref)))
            return []

        def before() -> None:
            self._pending_pw.pop(conn.id, None)
            if conn.id in self.sessions:  # type: ignore[attr-defined]
                self._disconnect_now(conn.id)  # type: ignore[attr-defined]

        def then(_cfg: Config | None) -> None:
            if self._consoles_of(conn.id):
                self.run_worker(self._close_consoles(conn.id), exit_on_error=False)  # type: ignore[attr-defined]

        self.run_config_write(
            f"Conexión {conn.name} eliminada",
            conn_change=lambda cfg: remove_connection(cfg, conn.id),
            io=io,
            before=before,
            then=then,
        )

    async def _close_consoles(self, conn_id: str) -> None:
        for ed in self._consoles_of(conn_id):
            pane = next((a for a in ed.ancestors if isinstance(a, TabPane)), None)
            if pane is not None and pane.id:
                await self.close_editor_pane(pane.id)  # type: ignore[attr-defined]
        for ed in self._consoles_of(conn_id):  # la pestaña vacía que nace al cerrar la última
            ed.conn_id = None
            ed.set_engine(None)
        self.refresh_status()  # type: ignore[attr-defined]

    # --------------------------------------------------------------- ambientes

    def save_environment(self, req: EnvRequest, finished: Finished) -> None:
        env = Environment(req.name, req.color, req.policy)
        current = next((e for e in self.config.environments if e.name == req.name), None)
        pol_change = (
            (lambda pols: apply_policy_template(pols, req.policy, req.template))
            if req.template
            else None
        )
        conn_change = None
        if req.is_new:
            conn_change = lambda cfg: add_environment(cfg, env)  # noqa: E731
        elif current != env:
            conn_change = lambda cfg: update_environment(cfg, env)  # noqa: E731
        if pol_change is None and conn_change is None:
            self.notify("Sin cambios en el ambiente", severity="warning")  # type: ignore[attr-defined]
            finished(True, "")
            return
        affected = {e.name for e in self.config.environments if e.policy == req.policy}
        affected.add(req.name)

        def then(_cfg: Config | None) -> None:
            open_ = [
                c.name
                for c in self.config.connections  # ya recargada: mismos ids
                if c.id in self.sessions and c.environment in affected  # type: ignore[attr-defined]
            ]
            if open_:
                self.notify(  # type: ignore[attr-defined]
                    f"{len(open_)} sesión(es) abierta(s) ({', '.join(open_[:3])}) conservan la "
                    "política anterior hasta reconectar",
                    severity="warning",
                    timeout=10,
                )

        self.run_config_write(
            f"Ambiente {req.name}",
            conn_change=conn_change,
            pol_change=pol_change,
            then=then,
            finished=finished,
        )

    def delete_environment(self, name: str, finished: Finished) -> None:
        self.run_config_write(
            f"Ambiente {name} eliminado",
            conn_change=lambda cfg: remove_environment(cfg, name),
            finished=finished,
        )

    # ------------------------------------------------------------ menú del árbol

    def folder_path_of(self, node: Any) -> str:
        """Ruta completa de una carpeta del árbol (los nodos solo guardan su nombre)."""
        parts: list[str] = []
        while node is not None and node.data is not None and node.data.kind == "folder":
            parts.append(node.data.name)
            node = node.parent
        return "/".join(reversed(parts))

    def manager_choice(self, choice: str, data: Any, node: Any) -> bool:
        """Atiende los ítems del gestor en el menú del árbol; False si no son suyos."""
        conn = self.connection(data.conn_id) if data is not None else None  # type: ignore[attr-defined]
        if choice == "conn_new":
            folder = self.folder_path_of(node) if data is not None and data.kind == "folder" else ""
            self.new_connection(folder or (conn.folder if conn else ""))
        elif choice == "conn_edit" and conn is not None:
            self.edit_connection(conn)
        elif choice == "conn_dup" and conn is not None:
            self.duplicate_connection_prompt(conn)
        elif choice == "conn_delete" and conn is not None:
            self.delete_connection_prompt(conn)
        elif choice == "folder_rename":
            self.rename_folder_prompt(self.folder_path_of(node))
        elif choice == "conn_manager":
            self.action_connections()
        elif choice == "conn_envs":
            self.open_environments()
        elif choice == "conn_import":
            self.show_import_info()
        else:
            return False
        return True

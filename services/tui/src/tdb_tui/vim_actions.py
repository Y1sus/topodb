# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Mixin de la app para el modo vim: alternar y persistir, reparto de teclas y `:w`, `:q`, `:run`.
from __future__ import annotations

from tdb_session.api import Scope
from textual.widgets import TabPane

from tdb_tui.flow import Request
from tdb_tui.screens import ChoiceModal
from tdb_tui.theme import persist_editor_mode
from tdb_tui.widgets import SqlEditor


class VimActions:
    """Mezcla para `TdbApp`; va antes de `App` en las bases para interponerse en los atajos."""

    editor_mode: str = "normal"

    async def _check_bindings(self, key: str, priority: bool = False) -> bool:
        """El editor en modo vim se queda con las teclas que vim usa en su estado actual."""
        if priority and len(self.screen_stack) == 1:  # type: ignore[attr-defined]
            focused = self.focused  # type: ignore[attr-defined]
            if isinstance(focused, SqlEditor) and focused.vim is not None:
                if focused.vim.claims(key):
                    return False
        return await super()._check_bindings(key, priority)  # type: ignore[misc]

    def apply_editor_mode(self, mode: str) -> None:
        """Aplica el modo a todas las consolas sin tocar su texto ni sus marcas."""
        self.editor_mode = mode
        for editor in self._editors():  # type: ignore[attr-defined]
            editor.set_vim(mode == "vim")
        self.refresh_context_bar()  # type: ignore[attr-defined]

    def action_toggle_editor_mode(self) -> None:
        mode = "normal" if self.editor_mode == "vim" else "vim"
        self.apply_editor_mode(mode)
        error = persist_editor_mode(
            self.config_path,  # type: ignore[attr-defined]
            mode,
            self.available_themes,  # type: ignore[attr-defined]
        )
        if error:
            self.notify(f"Editor en modo {mode}. {error}", severity="warning", timeout=10)  # type: ignore[attr-defined]
        else:
            self.notify(f"Editor en modo {mode}, guardado en theme.toml")  # type: ignore[attr-defined]

    def vim_save(self, editor: SqlEditor) -> None:
        saved, message = self.save_console_state(editor)  # type: ignore[attr-defined]
        if saved:
            editor.mark_saved()
        self.notify(message, severity="information" if saved else "warning")  # type: ignore[attr-defined]

    def vim_quit(self, editor: SqlEditor, force: bool) -> None:
        pane = next((n for n in editor.ancestors if isinstance(n, TabPane)), None)
        if pane is None or not pane.id:
            return
        pane_id = pane.id

        async def close() -> None:
            await self.close_editor_pane(pane_id)  # type: ignore[attr-defined]
            self.focus_editor()  # type: ignore[attr-defined]

        def go() -> None:
            self.run_worker(close(), exit_on_error=False)  # type: ignore[attr-defined]

        if force or not editor.modified:
            go()
            return
        self.push_screen(  # type: ignore[attr-defined]
            ChoiceModal(
                "¿Cerrar la consola?",
                "Tiene cambios sin guardar ni ejecutar: se perderán. (:q! cierra sin preguntar)",
                "Cerrar",
                "Volver",
                danger=True,
            ),
            lambda yes: go() if yes else self.focus_editor(editor),  # type: ignore[attr-defined]
        )

    def vim_run(self, editor: SqlEditor, span: tuple[int, int] | None) -> None:
        """`:run` ejecuta como ctrl+enter; desde Visual (`:'<,'>run`) ejecuta la selección."""
        if span is None:
            self.action_execute()  # type: ignore[attr-defined]
            return
        script = editor.text

        def go() -> None:
            if self.active_editor() is not editor or editor.text != script:  # type: ignore[attr-defined]
                self.notify("Conectado: ejecuta de nuevo desde la consola", severity="warning")  # type: ignore[attr-defined]
                return
            request = Request(script, Scope.SELECTION, *span, span[1], self.on_failure)  # type: ignore[attr-defined]
            self._execute(False, request)  # type: ignore[attr-defined]

        conn_id = editor.conn_id
        if conn_id and conn_id not in self.sessions and self.connection(conn_id):  # type: ignore[attr-defined]
            self.after_connect(conn_id, go)  # type: ignore[attr-defined]
        else:
            go()

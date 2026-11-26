# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Base por consola: cada una recuerda la suya y se aplica antes de ejecutar.
"""MySQL, MariaDB y MongoDB cambian de base en la misma conexión: antes de ejecutar se pide
`use_database` si la sesión está en otra. PostgreSQL ve una base por conexión (cambiarla
reconecta y cierra pestañas), así que ahí solo se avisa y no se ejecuta.
"""

from __future__ import annotations

from typing import Any

from tdb_contracts import Engine


class ConsoleDatabase:
    """Métodos de `TdbApp` para la base de cada consola."""

    def console_database(self, ed: Any, conn_id: str | None = None) -> str | None:
        """La base de la consola; si no es de esa conexión o aún no tiene, la de la conexión."""
        conn_id = conn_id or (ed.conn_id if ed is not None else None)
        if ed is not None and ed.conn_id == conn_id and ed.database:
            return ed.database
        return self.database_of(conn_id)  # type: ignore[attr-defined]

    def pin_consoles(self, conn_id: str) -> None:
        """Al conectar, las consolas sin base quedan fijadas en la de la sesión."""
        current = self.database_of(conn_id)  # type: ignore[attr-defined]
        for ed in self._editors():  # type: ignore[attr-defined]
            if ed.conn_id == conn_id and ed.database is None:
                ed.database = current

    def set_console_database(self, conn_id: str, name: str) -> None:
        """El usuario eligió base: vale para la consola activa si es de esa conexión."""
        ed = self.active_editor()  # type: ignore[attr-defined]
        if ed is None or ed.conn_id != conn_id or ed.database == name:
            return
        ed.database = name
        if ed.marks.marks:  # lo ejecutado en la base anterior deja de ser cierto
            ed.marks.clear(terminal_only=True)
            ed.refresh()
        self.refresh_status()  # type: ignore[attr-defined]

    def pg_database_conflict(self, ed: Any, session: Any) -> bool:
        """PostgreSQL con la conexión en otra base que la consola: avisa y no deja ejecutar."""
        if session.connection.engine is not Engine.POSTGRESQL or not ed.database:
            return False
        if ed.conn_id in self.loads.busy():  # type: ignore[attr-defined]
            return False  # la base aún puede estar cambiando: lo comprueba el worker
        current = self.database_of(ed.conn_id)  # type: ignore[attr-defined]
        if current is None or current == ed.database:
            return False
        self.notify(  # type: ignore[attr-defined]
            conflict_text(ed.database, current), severity="warning", timeout=10
        )
        return True

    def database_to_apply(self, ed: Any) -> str | None:
        """La base en la que debe correr lo que ejecute esa consola."""
        if ed.database is None:
            ed.database = self.database_of(ed.conn_id)  # type: ignore[attr-defined]
        return ed.database


class DatabaseConflict(Exception):
    """PostgreSQL está en otra base que la pedida: no se ejecuta."""


def conflict_text(wanted: str, current: str) -> str:
    return (
        f"Esta consola usa la base «{wanted}» y la conexión está en «{current}»: "
        "cambia de base con f4 antes de ejecutar"
    )


def use_if_needed(session: Any, name: str | None) -> None:
    """En el worker, antes de planear: la sesión queda en `name` o no se ejecuta nada."""
    current = getattr(session, "database", None)
    if not name or name == current:
        return
    if session.connection.engine is Engine.POSTGRESQL:
        if current is None:
            return
        raise DatabaseConflict(conflict_text(name, current))
    session.use_database(name)

# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Errores propios del driver; ninguno incluye contraseñas ni el DSN completo.
from __future__ import annotations


class DriverError(Exception):
    """Base de todos los errores del servicio driver."""


class ConnectError(DriverError):
    def __init__(self, message: str, code: int | None = None, sqlstate: str | None = None) -> None:
        self.code = code
        self.sqlstate = sqlstate
        super().__init__(message)


class QueryError(DriverError):
    """Error del servidor al ejecutar una sentencia (con código y sqlstate si el motor los da)."""

    def __init__(self, message: str, code: int | None = None, sqlstate: str | None = None) -> None:
        self.code = code
        self.sqlstate = sqlstate
        super().__init__(message)


class StatementRejected(QueryError):
    """Sentencia no entendida o no permitida (multi-sentencia, JS, escritura): nunca se ejecuta."""


class InvalidDatabaseName(StatementRejected, ValueError):
    """Nombre de base rechazado sin tocar el servidor (vacío, control o demasiado largo)."""


class EditError(QueryError):
    """Un cambio de `apply_changes` falló o no afectó exactamente 1 fila; no se aplicó nada.

    `index` es la posición (desde 0) del cambio en el ChangeSet; el mensaje lleva la clave.
    """

    def __init__(
        self,
        message: str,
        *,
        index: int | None = None,
        code: int | None = None,
        sqlstate: str | None = None,
    ) -> None:
        self.index = index
        super().__init__(message, code=code, sqlstate=sqlstate)


class QueryCancelled(DriverError):
    def __init__(
        self,
        message: str = "consulta cancelada",
        code: int | None = None,
        sqlstate: str | None = None,
    ) -> None:
        self.code = code
        self.sqlstate = sqlstate
        super().__init__(message)


class ConnectionLost(DriverError):
    """La conexión se cayó (túnel, red, servidor). El driver queda inutilizable."""


class DriverClosed(DriverError):
    """El driver ya se cerró."""


class CursorClosed(DriverError):
    """El cursor ya se cerró."""


class CancelFailed(DriverError):
    """No se pudo enviar la cancelación al servidor."""
